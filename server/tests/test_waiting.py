"""While a request waits for the mail server or for Stripe, everybody else's requests go on."""
import asyncio
import io
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from server.tests.test_billing import pack
from server.tests.test_relay import _signed, auth, relay  # noqa: F401

USER = "ann@example.com"


def gone(*_):
    from server import relay as r
    raise r.StripeGone(409, "Stripe has no such customer or subscription")


def notice(r):
    paid = pack(mode="subscription", customer="cus_a", subscription="sub_a", amount_subtotal=1699, amount_total=1699)
    raw, headers = _signed(r, {"id": "evt_1", "type": "checkout.session.completed", "data": {"object": paid}})
    return dict(content=raw, headers=headers)


# (the address, what is sent, who keeps it waiting, the answer in the end)
REQUESTS = {
    "a code to create an account": ("/v1/auth/email-code", {"email": "new@example.com", "purpose": "signup"}, "resend", 200),
    "a code for a new password": ("/v1/auth/email-code", {"email": USER, "purpose": "reset"}, "resend", 200),
    "a code for the PIN": ("/v1/pin/code", {}, "resend", 200),
    "a promo code": ("/v1/promo/check", {"code": "HELLO"}, "stripe", 200),
    "another plan, when Stripe knows nothing of it": ("/v1/billing/switch", {"to": "max"}, "stripe", 409),
    "a payment, and the mail that thanks for it": ("/v1/stripe/webhook", notice, "resend", 200),
    "deleting the account of a member": ("/v1/account/delete", {"confirm": USER}, "stripe", 409),
}


@pytest.mark.parametrize("name", REQUESTS)
def test_the_others_are_served_meanwhile(relay, monkeypatch, name):  # noqa: F811
    r, _, _ = relay
    path, sent, slow, status = REQUESTS[name]
    for key, value in {"STRIPE_WEBHOOK_SECRET": "whsec_test", "STRIPE_SECRET_KEY": "sk_test_made_up",
                       "RELAY_MAIL_KEY": "made-up"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(r, "vault", SimpleNamespace(get=lambda k: None, delete=lambda k: None))
    r.account(USER)
    r._update_account(USER, lambda acct: acct.update(plan="pro", why="paid", until=time.time() + 86400,
                                                     stripe_customer="cus_a", stripe_sub="sub_a", code_ok_at=time.time()))
    if path.endswith("switch"):
        monkeypatch.setattr(r, "_billing_switch", gone)
    waiting, answer, in_time = threading.Event(), threading.Event(), []

    def urlopen(req, timeout):
        assert slow in req.full_url
        waiting.set()
        in_time.append(answer.wait(3))
        return io.BytesIO(b"{}")
    monkeypatch.setattr(r.urllib.request, "urlopen", urlopen)

    async def both():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=r.app), base_url="http://relay") as client:
            what = sent(r) if callable(sent) else dict(json=sent, headers=auth(r, USER))
            first = asyncio.create_task(client.post(path, **what))
            while not waiting.is_set():
                await asyncio.sleep(.01)
            other = await client.get("/v1/auth/status", headers=auth(r, "bob@example.com"))
            answer.set()
            return await first, other

    first, other = asyncio.run(both())
    assert in_time and all(in_time), "nobody else was served until it was done"
    assert other.json()["user"] == "bob@example.com"
    assert first.status_code == status, first.text


def test_however_many_wait_there_are_threads_for_the_others(relay, monkeypatch):  # noqa: F811
    r, _, _ = relay
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_made_up")
    monkeypatch.setattr(r, "_slow_threads", r.anyio.CapacityLimiter(3))
    waiting, answer, most = [], threading.Event(), []

    def urlopen(req, timeout):
        waiting.append(1)
        most.append(len(waiting))
        answer.wait(3)
        waiting.pop()
        return io.BytesIO(json.dumps({"data": []}).encode())
    monkeypatch.setattr(r.urllib.request, "urlopen", urlopen)

    async def many():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=r.app), base_url="http://relay") as client:
            asking = [asyncio.create_task(client.post("/v1/promo/check", json={"code": "HELLO"}, headers=auth(r, USER)))
                      for _ in range(60)]                        # more than there are common threads
            while len(waiting) < 3:
                await asyncio.sleep(.01)
            other = await asyncio.wait_for(client.get("/v1/auth/status", headers=auth(r, USER)), 2)
            answer.set()
            return other, await asyncio.gather(*asking)

    other, asked = asyncio.run(many())
    assert other.status_code == 200 and max(most) == 3
    assert [x.json() for x in asked] == [{"ok": False, "why": "invalid"}] * 60
