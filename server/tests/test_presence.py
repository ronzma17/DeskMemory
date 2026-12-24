"""When an account was online: what a computer's reports leave on the server, and what the admin page gets."""
from types import SimpleNamespace

import pytest

from server.tests.test_dashboard import client, sign_in  # noqa: F401
from server.tests.test_relay import fake_firestore_client
from server import relay as r
from server.dashboard import data

USER = "person@example.com"
START, HOUR, DAY = 1_797_800_000, 3600, 86400


def stretches(*reports):
    state = {}
    for report in reports:
        r._note_presence(state, report)
    return state["presence"]


def test_a_silence_of_more_than_five_minutes_ends_a_stretch():
    assert stretches(START, START + 300, START + 600.9, START + 901, START + 1000) == [
        START, START + 600, START + 901, START + 1000]
    # Another instance of the server can be a moment behind.
    assert stretches(START, START + 60, START + 59.5) == [START, START + 60]


def test_a_sleeping_computer_that_wakes_up_for_seconds_was_not_online():
    night, morning = START + 5 * HOUR, START + 9 * HOUR
    times = stretches(START, START + 90, night, night + 30, night + HOUR, morning, morning + 60)
    assert times == [START, START + 90, morning, morning + 60]
    # Someone who tries DeskMemory for a moment and leaves does show up.
    assert stretches(START, START + 20) == [START, START + 20]
    assert stretches(START, START + 20, night, night + 90) == [START, START + 20, night, night + 90]


def test_only_the_thirty_days_before_the_last_report_are_kept():
    always = stretches(*range(START, START + 40 * DAY, 300))
    assert always == [always[1] - 30 * DAY, START + 40 * DAY - 300]
    daily = stretches(*(START + n * DAY + second for n in range(40) for second in (0, 90)))
    assert daily == [START + n * DAY + second for n in range(10, 40) for second in (0, 90)]


def test_a_connection_that_keeps_breaking_cannot_fill_the_record():
    times = stretches(*(START + n * 600 + second for n in range(400) for second in (0, 90)))
    assert len(times) == 600 and times[-1] == START + 399 * 600 + 90


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(time=START)
    monkeypatch.setattr(r.time, "time", lambda: now.time)
    return now


@pytest.fixture
def pc(clock, client):
    return Computer(client, clock)


class Computer:
    def __init__(self, client, clock, device="pc1"):
        self.client, self.clock, self.device = client, clock, device
        self.sign_in = {"Authorization": "Bearer " + r.mint(USER)}

    def report(self, action, **body):
        return self.client.post("/v1/device/" + action, headers=self.sign_in,
                                json={"device": self.device, "name": "PRIVATE-PC", **body})

    def runs(self, seconds):
        """What the desktop does while DeskMemory runs: a claim, then a beat every 30 seconds."""
        assert self.report("claim").json()["ok"]
        for _ in range(seconds // 30):
            self.clock.time += 30
            assert self.report("beat").json()["active"]


def record():
    return r.usage.get_account(r._device_key(USER)) or {}


@pytest.mark.parametrize("firestore", [False, True])
def test_the_account_is_online_not_the_computer(pc, clock, monkeypatch, firestore):
    if firestore:
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    assert not pc.report("beat").json()["active"]
    assert "presence" not in record()
    pc.runs(600)
    clock.time += 20
    other = Computer(pc.client, clock, "pc2")
    assert other.report("claim").status_code == 409             # in use on the first one: nothing to note
    assert record()["presence"] == [START, START + 600]
    assert other.report("claim", force=True).json()["ok"]       # moves over, and stays online
    clock.time += 30
    assert pc.report("beat").status_code == 401
    assert record()["presence"] == [START, START + 620]
    assert other.report("release").json()["ok"]                 # signed out
    assert record()["presence"] == [START, START + 650] and record()["active"] is None


def person(client):
    """The account as the admin page gets it. Looking changes nothing."""
    sign_in(client)
    changes = r.usage.db.total_changes
    page = client.get("/admin/summary")
    assert r.usage.db.total_changes == changes and "PRIVATE-PC" not in page.text and USER not in page.text
    found, = [u for u in page.json()["users"] if u["email"] == "pe***@example.com"]
    return found["online"], found["seen"], found["times"]


def test_what_the_admin_page_gets(pc, clock, client):
    r.usage.set_account(USER, {"created": START, "plan": "free"})
    assert person(client) == (False, None, [])
    pc.runs(600)
    evening = [START, START + 600]
    assert person(client) == (True, START + 600, evening)
    clock.time += 119
    assert person(client)[0]
    clock.time += 1                                             # nothing heard for two minutes
    assert person(client) == (False, START + 600, evening)
    clock.time = night = START + 5 * HOUR                       # the computer wakes up for a moment
    pc.runs(30)
    assert person(client) == (True, night + 30, [*evening, night, night + 30])
    clock.time += 120
    assert person(client) == (False, START + 600, evening)
    clock.time += 31 * DAY
    assert person(client) == (False, START + 600, [])


def test_accounts_from_before_the_times_were_noted(clock, client):
    r.usage.set_account(USER, {"created": START, "plan": "free"})
    r.usage.set_account(r._device_key(USER), {"active": {"name": "PRIVATE-PC", "seen": START - DAY + .5}})
    assert person(client) == (False, START - DAY, [])
    # The query itself leaves the computer out.
    assert not [f for f in data.FIELDS if f.split(".")[0] == "active" and f != "active.seen"]


def test_deleting_the_account_removes_the_times(pc, clock, client, monkeypatch):
    monkeypatch.setattr(r, "vault", SimpleNamespace(delete=lambda key: None))
    r.usage.set_account(USER, {"created": START, "plan": "free", "code_ok_at": START})
    pc.runs(60)
    assert record()["presence"]
    assert client.post("/v1/account/delete", headers=pc.sign_in, json={"confirm": USER}).json()["deleted"]
    clock.time += 30
    assert pc.report("beat").status_code == 401 and not record()
