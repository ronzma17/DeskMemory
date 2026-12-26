"""Welcome gifts: who counts as one network, and the owner's mail about a day with many of them."""
import json
from types import SimpleNamespace

import pytest

from server.tests.test_mails_of_the_day import OWNER, world  # noqa: F401
from server.tests.test_dashboard import client  # noqa: F401
from server.tests.test_presence import clock  # noqa: F401
from server.tests.test_relay import auth
from server import relay as r

pytestmark = pytest.mark.parametrize("world", ["sqlite"], indirect=True)


@pytest.fixture
def gifts(world, monkeypatch):  # noqa: F811
    for name in ("RELAY_PLANS", "RELAY_WELCOME_PER_IP_DAY", "RELAY_FREE_DAILY_USD", "RELAY_GIFT_ALERT", "RELAY_POINT_USD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RELAY_WELCOME_DAYS", "30")
    people = iter(range(10_000))

    def claim(ip=None):
        n = next(people)
        answer = world.client.post("/v1/welcome/claim", json={"pc": f"{n:064x}", "manual": True, "used_seconds": 600},
                                   headers={**auth(r, f"person{n}@example.com"), "x-forwarded-for": ip or f"198.51.{n // 250}.{n % 250}"})
        assert answer.status_code == 200
        return answer.json()
    return SimpleNamespace(claim=claim, told=world.told, clock=world.clock, client=world.client)


def test_an_ipv6_home_is_one_network(gifts):
    got = [gifts.claim(f"2001:db8:1:22{n:02x}::{n + 1:x}")["claimed"] for n in range(40)]
    assert got == [True] * 3 + [False] * 37
    assert gifts.claim("2001:db8:1:22aa::1")["why"] == "busy"             # it can ask again tomorrow
    assert gifts.claim("2001:db8:1:2300::1")["claimed"]
    gifts.clock.time += 86400
    assert gifts.claim("2001:db8:1:22aa::1")["claimed"]
    for n in range(4):                                                    # an IPv4 address as before
        assert gifts.claim("203.0.113.7")["claimed"] is (n < 3)


def test_and_for_the_lessons(gifts):
    def learn(n, ip):
        return gifts.client.post("/v1/lesson", json={"tool": "luck", "pc": f"{n + 500:064x}"}, headers={
            **auth(r, f"learner{n}@example.com"), "x-forwarded-for": ip}).json()
    for n in range(8):                                                    # they already have a plan: nothing else is waiting
        r._set_pro(f"learner{n}@example.com", plan="pro", until=gifts.clock.time + 86400, ever_subscribed=True)
    assert [learn(n, f"2001:db8:1:22{n:02x}::1")["claimed"] for n in range(6)] == [True] * 3 + [False] * 3
    assert learn(6, "2001:db8:1:2300::1")["claimed"]


def test_reports_without_a_sign_in(gifts, monkeypatch):
    monkeypatch.setenv("K_SERVICE", "made-up")
    says = [gifts.client.post("/v1/report", json={"kind": "crash", "message": "made up"},
                              headers={"x-forwarded-for": f"2001:db8:1:2200::{n + 1:x}"}).status_code for n in range(r.REPORTS_DAILY + 2)]
    assert says == [200] * r.REPORTS_DAILY + [429] * 2
    senders = {user for user, in r.get_usage().db.execute("SELECT user FROM reports")}
    assert senders == {"anonymous:2001:db8:1:2200::"}                     # no "/": it is part of a Firestore name


def test_the_owner_hears_about_a_day_with_many(gifts, monkeypatch):
    for _ in range(29):
        assert gifts.claim()["claimed"]
    assert gifts.told() == []
    assert gifts.claim()["claimed"]
    mail, = gifts.told()
    assert "已有 30 个账号领取新人礼包。每个礼包 1,000 点，全部用完约 $1 的 AI 费用，合计约 $30。" in mail
    assert "总上限  没有设（RELAY_FREE_DAILY_USD）" in mail and "一天最多领  3 个（RELAY_WELCOME_PER_IP_DAY）" in mail
    for _ in range(5):
        assert gifts.claim()["claimed"]
    assert len(gifts.told()) == 1                                         # once a day
    gifts.clock.time += 86400
    monkeypatch.setenv("RELAY_GIFT_ALERT", "2")
    monkeypatch.setenv("RELAY_FREE_DAILY_USD", "10")
    monkeypatch.setenv("RELAY_WELCOME_PER_IP_DAY", "0")
    assert gifts.claim("203.0.113.7")["claimed"] and len(gifts.told()) == 1
    assert gifts.claim("203.0.113.7")["claimed"] and len(gifts.told()) == 2
    assert "总上限  $10（" in gifts.told()[1] and "一天最多领  没有设（" in gifts.told()[1]
    gifts.clock.time += 86400
    monkeypatch.setenv("RELAY_GIFT_ALERT", "0")
    for _ in range(40):
        assert gifts.claim()["claimed"]
    assert len(gifts.told()) == 2


def test_only_claims_that_went_through_are_counted(gifts, monkeypatch):
    monkeypatch.setenv("RELAY_GIFT_ALERT", "4")
    for _ in range(10):
        gifts.claim("203.0.113.7")
    assert gifts.told() == [] and r.get_usage().used("_service", "gifts-" + r.period_key("day")) == 3


@pytest.mark.parametrize("trouble", ["count", "mail"])
def test_a_claim_never_fails_over_it(gifts, monkeypatch, capsys, trouble):
    monkeypatch.setenv("RELAY_GIFT_ALERT", "1")
    monkeypatch.setattr(*(r.get_usage(), "charge") if trouble == "count" else (r.get_auth().send, "email"), lambda *a, **k: 1 / 0)
    got = gifts.claim()
    assert got["claimed"] and got["points"] == 1000 and gifts.told() == []
    assert ("not counted" if trouble == "count" else "not sent") in capsys.readouterr().out


def test_the_mail_goes_to_the_owner_and_says_which_service(gifts, monkeypatch):
    monkeypatch.setenv("RELAY_GIFT_ALERT", "1")
    monkeypatch.setenv("K_SERVICE", "screenmemory-relay-beta")
    monkeypatch.setenv("RELAY_MAIL_KEY", "made-up")
    mails = []
    monkeypatch.setattr(r.urllib.request, "urlopen", lambda req, timeout: mails.append(json.loads(req.data)) or SimpleNamespace(read=bytes))
    assert gifts.claim()["claimed"]
    mail, = mails
    assert mail["to"] == [OWNER] and mail["subject"] == "[Beta] [DeskMemory] 今天已有 1 个账号领取新人礼包"
