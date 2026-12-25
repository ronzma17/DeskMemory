"""A payment is noted in the account's record while another request is changing something else in it: both stay."""
import base64
import re
import time
from types import SimpleNamespace

import pytest

from server.tests.test_relay import auth, relay  # noqa: F401
from server import auth as a

USER, OLD, NEW = "ann@example.com", "Correct-horse-1", "Battery-staple-2"
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def world(relay, monkeypatch):  # noqa: F811
    r, client, _ = relay
    monkeypatch.setattr(r, "vault", SimpleNamespace(get=lambda k: None, put=lambda k, v: None, delete=lambda k: None))
    r.account(USER)
    r._update_account(USER, lambda acct: acct.update(
        devices={"pc1": {"name": "Home", "added": 1}}, auth={"pw": a.hash_password(OLD), "since": 0}))
    r.get_auth().send.sent.clear()
    return SimpleNamespace(r=r, client=client, headers=auth(r, USER),
                           post=lambda path, **body: client.post(path, headers=auth(r, USER), json=body))


def pays(r):
    r._update_account(USER, lambda acct: acct.update(plan="pro", why="paid", until=time.time() + 32 * 86400,
                                                     stripe_customer="cus_made_up", stripe_sub="sub_made_up"))


def code(world):
    assert world.post("/v1/pin/code").status_code == 200
    return re.search(r"\b\d{6}\b", world.r.get_auth().send.sent[-1][2]).group(0)


def two_steps(world, **more):
    world.r._update_account(USER, lambda acct: acct["auth"].update(totp=SECRET, **more))
    return a.totp_at(SECRET, int(time.time() // a.TOTP_STEP))


# each: what comes before, the request, and what it has to leave in the account
REQUESTS = {
    "a computer's name": (None, lambda w, _: w.post("/v1/devices/rename", device="pc1", name="Study"),
                          lambda acct: acct["devices"] == {"pc1": {"name": "Study", "added": 1}}),
    "a computer's key": (None, lambda w, _: w.client.put("/v1/key", headers=w.headers, json={
        "key": base64.b64encode(b"k" * 32).decode(), "device": "pc2", "name": "Work"}),
        lambda acct: acct["devices"]["pc2"]["name"] == "Work" and "pc1" in acct["devices"]),
    "backup off": (None, lambda w, _: w.client.delete("/v1/key?device=pc1", headers=w.headers),
                   lambda acct: acct["devices"] == {}),
    "an emailed code": (code, lambda w, got: w.post("/v1/pin/check", code=got),
                        lambda acct: acct["code_ok_at"] > time.time() - 60),
    "a wrong password": (None, lambda w, _: w.post("/v1/auth/login", email=USER, password="Wrong-horse-1"),
                         lambda acct: len(acct["auth"]["fails"]) == 1),
    "the right one after it": (lambda w: w.post("/v1/auth/login", email=USER, password="Wrong-horse-1"),
                               lambda w, _: w.post("/v1/auth/login", email=USER, password=OLD),
                               lambda acct: acct["auth"]["fails"] == []),
    "a code from the app": (two_steps, lambda w, got: w.post("/v1/auth/login", email=USER, password=OLD, totp=got),
                            lambda acct: acct["auth"]["totp_last"] > 0),
    "a new password": (None, lambda w, _: w.post("/v1/auth/change-password", old=OLD, new=NEW),
                       lambda acct: a.password_ok(NEW, acct["auth"]["pw"])),
    "two steps": (None, lambda w, _: w.post("/v1/auth/2fa-setup"), lambda acct: acct["auth"]["totp_pending"]),
    "no more two steps": (two_steps, lambda w, got: w.post("/v1/auth/2fa-disable", totp=got),
                          lambda acct: "totp" not in acct["auth"] and acct["auth"]["pw"]),
}


@pytest.mark.parametrize("name", REQUESTS)
def test_a_payment_that_arrives_meanwhile_is_kept(world, monkeypatch, name):
    before, request, left = REQUESTS[name]
    r = world.r
    given = before(world) if before else None
    start = {k: r.usage.get_account(k) for k in (USER, "code:pin:" + USER)}
    whole, moment = r.Usage.get_account, 0
    while True:                      # once with the payment after the first look at the account, then after the second...
        moment += 1
        looks, paid = 0, False

        def look(self, key):
            nonlocal looks, paid
            acct = whole(self, key)
            if key == USER:
                looks += 1
                if looks == moment and not self.db.in_transaction:      # else it has to wait for the lock
                    paid = True
                    pays(r)
            return acct

        for key, record in start.items():
            if record:
                r.usage.set_account(key, record)
        with monkeypatch.context() as patch:
            patch.setattr(r.Usage, "get_account", look)
            patch.setattr(r, "_auth", None)               # it keeps the function it was made with
            answer = request(world, given)
        assert answer.status_code == (401 if name == "a wrong password" else 200), answer.text
        if looks < moment:
            break
        acct = r.usage.get_account(USER)
        assert left(acct), f"after look {moment}"
        assert not paid or acct.get("stripe_sub") == "sub_made_up" and acct["plan"] == "pro", f"lost after look {moment}"
    assert moment > 1


def test_nothing_of_a_deleted_account_comes_back(world):
    r = world.r
    r.usage.delete_account(USER)
    r.get_auth()._wrong_try(USER, time.time())
    r._forget_stripe(USER)
    assert r.usage.get_account(USER) is None


def test_ids_that_stripe_does_not_know(world):
    r = world.r
    pays(r)
    r.usage.set_account("stripe:cus_made_up", {"user": USER})
    r._forget_stripe(USER)
    acct = r.usage.get_account(USER)
    assert not {"plan", "why", "until", "stripe_sub", "stripe_customer"} & set(acct) and acct["devices"]
    assert r.usage.get_account("stripe:cus_made_up") is None
