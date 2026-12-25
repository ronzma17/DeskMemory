"""How long a computer stays signed in: as long as it is used, and 90 days after that."""
from types import SimpleNamespace

import pytest

from server.tests.test_dashboard import client  # noqa: F401
from server.tests.test_presence import DAY, START, USER, Computer, clock, pc, record  # noqa: F401
from server.tests.test_relay import fake_firestore_client
from server import relay as r

LONG = r.TOKEN_DAYS * DAY


@pytest.fixture(params=["sqlite", "firestore"], autouse=True)
def records(request, client, monkeypatch):  # noqa: F811
    if request.param == "firestore":
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))


def signed_in(computer):
    answer = computer.client.get("/v1/auth/status", headers=computer.sign_in)
    assert answer.status_code in (200, 401)
    return answer.status_code == 200


def test_a_computer_in_use_stays_signed_in(pc, clock):
    assert pc.report("claim").json()["ok"]
    for _ in range(24):                                          # two years, with a month off each time
        clock.time += 30 * DAY
        assert signed_in(pc) and pc.report("beat").status_code == 200
        assert pc.report("claim").json()["ok"]
    clock.time += LONG - 1
    assert signed_in(pc)
    clock.time += 2                                              # nothing heard for 90 days
    assert not signed_in(pc)
    assert pc.report("beat").json()["detail"].startswith("sign in again")
    assert pc.report("claim").status_code == 401                 # and reporting doesn't bring it back
    assert Computer(pc.client, clock).report("claim").json()["ok"]


def test_a_sign_in_that_never_reports_ends_as_before(pc, clock):
    clock.time += LONG - 1
    assert signed_in(pc)
    clock.time += 2
    assert not signed_in(pc)


def test_waiting_while_the_account_is_in_use_elsewhere_counts(pc, clock):
    waiting = Computer(pc.client, clock, "pc2")
    for _ in range(200):
        assert pc.report("claim").json()["ok"]
        assert waiting.report("claim").status_code == 409
        assert waiting.report("beat").json()["active"] is False
        clock.time += 5 * 60
    clock.time += LONG - 5 * 60
    assert signed_in(pc) and signed_in(waiting)


def test_signing_out_ends_it_on_its_date(pc, clock):
    for _ in range(4):
        assert pc.report("claim").json()["ok"]
        clock.time += 29 * DAY
    assert signed_in(pc)
    assert pc.report("release").json()["ok"]
    assert record()["sessions"] == {} and not signed_in(pc)


def test_another_computer_takes_over(pc, clock):
    pc.runs(60)
    other = Computer(pc.client, clock, "pc2")
    assert other.report("claim", force=True).json()["ok"]
    assert len(record()["sessions"]) == 1
    assert pc.report("beat").json()["detail"] == "device_switched"
    for _ in range(4):
        clock.time += 29 * DAY
        assert other.report("claim").json()["ok"]
    assert signed_in(other) and not signed_in(pc)


def test_a_changed_password_and_a_deleted_account_end_it_at_once(pc, clock, monkeypatch):
    pc.runs(60)
    clock.time += 2
    r.usage.set_account(USER, {"created": clock.time, "auth": {"since": clock.time}})
    assert not signed_in(pc)
    again = Computer(pc.client, clock)
    assert again.report("claim", force=True).json()["ok"] and signed_in(again)
    clock.time += 1
    monkeypatch.setattr(r, "vault", SimpleNamespace(delete=lambda key: None))
    r.usage.set_account(USER, {"created": clock.time, "code_ok_at": clock.time})
    assert pc.client.post("/v1/account/delete", headers=again.sign_in, json={"confirm": USER}).json()["deleted"]
    assert not signed_in(again) and again.report("claim").status_code == 401 and not record()


def test_records_from_before_this(pc, clock):
    """The server only knew when the computer in use had last reported. Updating the server signs nobody out."""
    pc.runs(60)
    before = record()
    del before["sessions"]
    r.usage.set_account(r._device_key(USER), before)
    clock.time += LONG - 1
    assert signed_in(pc)
    other = Computer(pc.client, clock, "pc2")
    other.report("beat")                                         # another one of theirs reports first
    assert signed_in(pc) and set(record()["sessions"].values()) == {clock.time, START + 60}


def test_only_sign_ins_still_in_use_are_kept(pc, clock):
    for n in range(40):
        clock.time += 1
        assert Computer(pc.client, clock).report("beat").status_code == 200
    kept = record()["sessions"]
    assert len(kept) == r.SESSIONS_MOST and min(kept.values()) == clock.time - r.SESSIONS_MOST + 1
    clock.time += LONG + 1
    assert Computer(pc.client, clock).report("beat").status_code == 200
    assert len(record()["sessions"]) == 1
