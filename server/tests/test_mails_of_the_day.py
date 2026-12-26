"""How many mails go out: codes for one network, all mails of a day, and what the owner hears about it."""
import io
import json
from types import SimpleNamespace

import pytest

from server.tests.test_dashboard import client  # noqa: F401
from server.tests.test_presence import clock  # noqa: F401
from server.tests.test_relay import auth, fake_firestore_client
from server import relay as r

HOME, OWNER = "203.0.113.7", "owner@example.com"
NO_MORE = {"en": "We can't send more codes today. Try again tomorrow, or sign in with Google.",
           "zh-Hans": "今天无法再发送验证码。请明天再试，或用 Google 登录。",
           "zh-Hant": "今天無法再寄送驗證碼。請明天再試，或用 Google 登入。"}


@pytest.fixture(params=["sqlite", "firestore"])
def world(request, client, clock, monkeypatch):  # noqa: F811
    if request.param == "firestore":
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    for name in ("RELAY_ALLOWED_EMAILS", "RELAY_MAIL_DAILY", "K_SERVICE", "RELAY_MAIL_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RELAY_COST_ALERT_TO", OWNER)
    clock.time = clock.time // 86400 * 86400 + 3600                       # one in the morning, UTC
    people = iter(range(10_000))

    def ask(ip=HOME, email=None, purpose="reset", lang="en"):
        answer = client.post("/v1/auth/email-code", headers={"x-forwarded-for": ip}, json={
            "email": email or f"person{next(people)}@example.com", "purpose": purpose, "lang": lang})
        assert answer.status_code == (200 if answer.json().get("sent") else 429), answer.text
        return answer.json()

    outbox = r.get_auth().send.sent
    return SimpleNamespace(client=client, clock=clock, ask=ask, outbox=outbox, codes=lambda: [m for m in outbox if m[1] != OWNER],
                           told=lambda: [m[2] for m in outbox if m[1] == OWNER])


def test_one_network_gets_twenty_codes_in_a_day(world):
    for n in range(20):
        assert world.ask(purpose="signup" if n % 2 else "reset")["sent"]
        world.clock.time += 60
    for lang, says in NO_MORE.items():
        assert world.ask(lang=lang) == {"detail": says, "need": "wait"}
    assert len(world.codes()) == 20
    assert world.ask(ip="203.0.113.8")["sent"]                           # the neighbours have their own
    world.clock.time += 86400 - 20 * 60                                  # the first ones are a day old, one by one
    assert world.ask()["sent"] and "detail" in world.ask()
    world.clock.time += 60
    assert world.ask()["sent"] and "detail" in world.ask()


@pytest.mark.parametrize("first, second, together", [
    ("2001:db8:1:2200::1", "2001:db8:1:22ff:a:b:c:d", True),             # one home
    ("2001:db8:1:2200::1", "2001:db8:1:2300::1", False),
    ("203.0.113.7", "::ffff:203.0.113.7", True),
    ("made up", "203.0.113.7", False)])
def test_what_counts_as_one_network(world, first, second, together):
    for _ in range(20):
        assert world.ask(ip=first)["sent"]
    assert world.ask(ip=second).get("sent", False) is not together


def test_what_the_caller_adds_in_front_of_the_address_is_ignored(world):
    for n in range(20):
        assert world.ask(ip=f"198.51.100.{n}, {HOME}")["sent"]
    assert "detail" in world.ask(ip=f"198.51.100.99, {HOME}")


def test_a_refused_code_was_never_asked_for(world):
    for _ in range(20):
        world.ask()
    assert world.ask(email="ann@example.com")["need"] == "wait"
    assert world.ask(ip="203.0.113.8", email="ann@example.com")["sent"]  # no minute to wait: none went out
    # and a refusal for the address itself doesn't use up the network's
    for _ in range(30):
        assert world.ask(ip="203.0.113.8", email="ann@example.com")["need"] == "cooldown"
    assert world.ask(ip="203.0.113.8")["sent"]


def test_codes_stop_when_the_mails_of_the_day_are_out(world, monkeypatch):
    monkeypatch.setenv("RELAY_MAIL_DAILY", "10")
    for n in range(7):
        assert world.ask(ip=f"203.0.113.{n}")["sent"]
    assert world.told() == []
    assert world.ask(ip="203.0.113.20")["sent"]                           # the eighth: the owner's mail is the ninth
    assert len(world.told()) == 1 and "已经发出 8 封邮件" in world.told()[0] and "发到 10 封时" in world.told()[0]
    assert world.ask(ip="203.0.113.21")["sent"]
    assert len(world.told()) == 2 and "到了每天的上限" in world.told()[1] and "免费版" not in world.told()[1]
    for lang, says in NO_MORE.items():
        assert world.ask(ip="203.0.113.22", lang=lang) == {"detail": says, "need": "wait"}
    # somebody signed in still gets theirs, and the owner isn't told again that day
    assert world.client.post("/v1/pin/code", headers=auth(r, "ann@example.com"), json={}).json()["sent"]
    assert len(world.codes()) == 10 and len(world.told()) == 2
    world.clock.time += 23 * 3600                                         # midnight, UTC
    assert world.ask(ip="203.0.113.22")["sent"] and len(world.told()) == 2


def test_without_a_setting_or_with_none(world, monkeypatch):
    assert r._mails_most() == 1000
    for value, most in {"0": 0, "-3": 0, "90": 90, " 90 ": 90, "": 1000, "many": 1000}.items():
        monkeypatch.setenv("RELAY_MAIL_DAILY", value)
        assert r._mails_most() == most
    monkeypatch.setenv("RELAY_MAIL_DAILY", "0")
    for n in range(40):
        assert world.ask(ip=f"203.0.113.{n}")["sent"]
    assert world.told() == []


def test_the_mail_service_says_which_plan_it_is(world, monkeypatch):
    monkeypatch.setenv("RELAY_MAIL_KEY", "made-up")
    free, mails = {"x-resend-daily-quota": "12"}, []

    def urlopen(req, timeout):
        mails.append(json.loads(req.data))
        answer = io.BytesIO(b"{}")
        answer.headers = free
        return answer
    monkeypatch.setattr(r.urllib.request, "urlopen", urlopen)
    for n in range(71):
        assert world.ask(ip=f"203.0.113.{n}")["sent"]
    assert r._mails_most() == 90 and len(mails) == 71
    assert world.ask(ip="203.0.113.100")["sent"] and len(mails) == 73
    assert mails[-1]["to"] == [OWNER] and mails[-1]["subject"] == "[DeskMemory] 今天已发 72 封邮件，快到上限了"
    assert "现在用的是 Resend 免费版" in mails[-1]["text"] and mails[-1]["tags"] == [{"name": "category", "value": "service"}]
    for n in range(101, 118):
        assert world.ask(ip=f"203.0.113.{n}")["sent"]
    assert mails[-1]["subject"] == "[DeskMemory] 验证码停发了，今天已发 90 封邮件"
    assert world.ask(ip="203.0.113.200")["need"] == "wait"
    free = {}                                                             # upgraded since
    r.get_auth().send.email("someone@example.com", "Hello", "Hello")
    assert r._mails_most() == 1000 and world.ask(ip="203.0.113.200")["sent"]


@pytest.mark.parametrize("trouble", ["the owner's mail", "the count", "no address"])
def test_nothing_of_this_gets_in_the_way_of_a_code(world, monkeypatch, capsys, trouble):
    monkeypatch.setenv("RELAY_MAIL_DAILY", "4")
    if trouble == "the owner's mail":
        send = r.get_auth().send.email

        def email(to, *args, **more):
            if to == OWNER:
                raise OSError("private details")
            send(to, *args, **more)
        monkeypatch.setattr(r.get_auth().send, "email", email)
    elif trouble == "the count":
        monkeypatch.setattr(r.get_usage(), "charge", lambda *a: 1 / 0)
    else:
        monkeypatch.delenv("RELAY_COST_ALERT_TO")
        monkeypatch.setenv("RELAY_ADMINS", "")
        monkeypatch.delenv("RELAY_BILLING_TO", raising=False)
    for n in range(4):
        assert world.ask(ip=f"203.0.113.{n}")["sent"]
    assert len(world.codes()) == 4 and world.told() == []
    said = capsys.readouterr().out
    assert ("not counted" if trouble == "the count" else "not sent") in said and "private" not in said


def test_a_mail_to_the_owner_that_failed_is_tried_again(world, monkeypatch):
    monkeypatch.setenv("RELAY_MAIL_DAILY", "20")
    send, working = r.get_auth().send.email, []

    def email(to, *args, **more):
        if to == OWNER and not working:
            raise OSError()
        send(to, *args, **more)
    monkeypatch.setattr(r.get_auth().send, "email", email)
    for n in range(16):
        world.ask(ip=f"203.0.113.{n}")
    working.append(True)
    world.ask(ip="203.0.113.30")
    assert world.told() == []                                             # not at once
    world.clock.time += 301
    world.ask(ip="203.0.113.31")
    assert len(world.told()) == 1
