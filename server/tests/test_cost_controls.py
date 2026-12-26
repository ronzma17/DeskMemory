"""Spending limits and operator notifications, with no network or real accounts."""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server import relay as r


USER = "cost-test@example.invalid"
OWNER = "operator@example.invalid"


def store_pair(kind, tmp_path, monkeypatch):
    if kind == "sqlite":
        return [r.Usage(str(tmp_path / "usage.db")) for _ in range(2)]
    docs = {}

    class Ref:
        def __init__(self, key):
            self.key = key

        def get(self, transaction=None):
            return SimpleNamespace(exists=self.key in docs, to_dict=lambda: docs.get(self.key))

    def put(ref, value):
        docs[ref.key] = value

    cloud = ModuleType("google.cloud")
    cloud.firestore = SimpleNamespace(transactional=lambda f: f)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    db = SimpleNamespace(collection=lambda _: SimpleNamespace(document=Ref),
                         transaction=lambda: SimpleNamespace(set=put))
    return [r.FirestoreUsage(db), r.FirestoreUsage(db)]


@pytest.fixture
def member(tmp_path, monkeypatch):
    for key in ("RELAY_PLANS", "RELAY_PRICES", "RELAY_ADMINS", "RELAY_COMPED", "K_SERVICE",
                "RELAY_DIARY_PRO_USD", "RELAY_DIARY_MAX_USD", "RELAY_MAIL_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RELAY_SECRET", "synthetic-test-secret-for-costs")
    monkeypatch.setenv("RELAY_COST_ALERT_TO", OWNER)
    db = r.Usage(str(tmp_path / "test.db"))
    monkeypatch.setattr(r, "usage", db)
    monkeypatch.setattr(r, "user_of", lambda _: USER)
    now = time.time()
    db.set_account(USER, {"plan": "pro", "why": "paid", "billing_cycle": "month",
                          "invoice_start": now-90, "invoice_end": now+86400, "until": now+86400,
                          "paid_invoice": "in_fake", "cost_receipt": {"paid_cents": 899, "revenue_cents": 899}})
    calls, emails = [], []

    def provider(model, payload):
        calls.append((model, payload))
        return 200, {"candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                     "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100}}

    monkeypatch.setattr(r, "forward", provider)
    send = SimpleNamespace(email=lambda *a, **kw: emails.append((a, kw)))
    monkeypatch.setattr(r, "get_auth", lambda: SimpleNamespace(send=send))
    with TestClient(r.app) as c:
        yield db, c, calls, emails
    db.db.close()


def organize(client, task="day", **kwargs):
    return client.post("/v1/step", json={"purpose": "diary", "diary_task": task,
                                        "contents": [], **kwargs})


def test_daily_caps_and_ordinary_chat_remain_separate(member, monkeypatch):
    db, client, calls, _ = member
    answered = {"candidates": [{"content": {"parts": [{"text": "ok"}]}}],
                "usageMetadata": {"promptTokenCount": 6000, "candidatesTokenCount": 100}}
    monkeypatch.setattr(r, "forward", lambda model, payload: calls.append((model, payload)) or (200, answered))
    assert r._diary_cap({"name": "max"}) == 250000
    assert r._diary_cap({"name": "pro"}) == 150000
    day = r.diary_day()
    db.charge(USER, 148500, "cost-" + day)                 # room for one more
    response = organize(client, model=r.HAIKU, generationConfig={"maxOutputTokens": 128})
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["points"] == 0 and answer["diary_used"] == 1 and answer["diary_budget_reached"]
    assert db.used(USER, "cost-" + day) == 149150
    denied = organize(client, "week")
    assert denied.status_code == 429 and denied.json()["detail"] == r.DIARY_BUDGET_ERROR
    assert len(calls) == 1 and db.used(USER, day) == 1
    assert client.get("/v1/me").json()["diary_budget_reached"]
    assert client.post("/v1/step", json={"contents": []}).json()["points"] > 0
    assert not db.get_account(r._hashed("inflight", USER))


def test_budget_resets_locally_and_unusable_output_still_costs(member, monkeypatch):
    db, c, _, _ = member
    stamp = int(time.time() // 86400) * 86400 + 7 * 3600 + 3599
    monkeypatch.setattr(r.time, "time", lambda: stamp)
    db.set_account(USER, {"plan": "pro", "why": "paid", "until": stamp + 86400})
    c.headers.update({"X-TZ-Offset": "-28800"})
    def truncated(*_):
        return 200, {"candidates": [{"finishReason": "MAX_TOKENS"}],
                     "usageMetadata": {"promptTokenCount": 6000}}
    monkeypatch.setattr(r, "forward", truncated)
    day = r.diary_day(-28800)
    db.charge(USER, 148500, "cost-" + day)
    assert organize(c, model=r.HAIKU, generationConfig={"maxOutputTokens": 128}).status_code == 502
    assert db.used(USER, "cost-" + day) == 149100
    assert db.used(USER, day) == db.used(USER, "refresh-day") == 0
    assert c.get("/v1/me").json()["diary_budget_reached"]
    stamp += 2
    assert not c.get("/v1/me").json()["diary_budget_reached"]


def test_oversize_rejected_before_io_and_lower_cost_alternative(member, monkeypatch):
    db, c, calls, _ = member
    monkeypatch.setenv("RELAY_DIARY_PRO_USD", "0.030")
    rows = [{"role": "user", "parts": [{"text": "work " * 3000}]}]
    denied = organize(c, model=r.CARBON, contents=rows)
    assert denied.status_code == 413 and not calls
    assert db.used(USER, r.diary_day()) == 0
    assert organize(c, model=r.FLASH_LITE, contents=rows).status_code == 200
    assert len(calls) == 1 and calls[0][1]["generationConfig"]["maxOutputTokens"] <= 8192


@pytest.mark.parametrize("kind", ["sqlite", "firestore"])
def test_worker_reservations_and_delivery_lease(kind, tmp_path, monkeypatch):
    a, b = store_pair(kind, tmp_path, monkeypatch)
    try:
        def hold(store, ticket):
            return store.lease(USER, ticket, ("m", 9000, 0),
                               diary=(30, "diary-today", ticket, (30000, [r.CARBON], 1000, 8192)))
        accepted = hold(a, "one")
        assert 1024 <= accepted < 8192
        with pytest.raises(r.HTTPException) as error:
            hold(b, "two")
        assert error.value.status_code == 429
        a.lease(USER, "one")
        assert hold(b, "two") == accepted
        assert r._alert_delivery(a, USER, "first")
        assert not r._alert_delivery(b, USER, "first")
        now = time.time()
        monkeypatch.setattr(r.time, "time", lambda: now + 301)
        assert r._alert_delivery(b, USER, "first")
        r._alert_delivery(b, USER, "first", complete=True)
        assert not r._alert_delivery(a, USER, "first")
        assert r._alert_delivery(a, USER, "second")
    finally:
        if kind == "sqlite":
            a.db.close()
            b.db.close()


def test_discounted_loss_threshold_private_and_once_per_window(member):
    db, c, _, emails = member
    plan = r.plan_of(USER, r.account(USER))
    assert plan["cost_budget"] == 8366360
    window = plan["credit_period"]
    db.charge(USER, 8366260, "member-cost-" + window)
    assert organize(c, model=r.HAIKU).is_success
    assert db.used(USER, "member-cost-" + window) == 8366410
    assert c.post("/v1/step", json={"contents": []}).is_success
    assert len(emails) == 1
    (recipient, subject, text), settings = emails[0]
    assert recipient == OWNER and settings == {"private": True, "category": "billing"}
    assert USER not in subject + text and "in_fake" not in text and "订阅收据" in text
    assert "$8.3664" in text and r._sign("dashboard-user:" + USER)[:12] in subject
    assert "cost_budget" not in c.get("/v1/me").json()
    assert db.used(USER, "loss-alert-" + window) == -1
    db.delete_user(USER)
    assert not db.used(USER, "member-cost-" + window)


def test_failed_notification_keeps_answer_and_retries_without_spam(member, monkeypatch):
    db, c, _, emails = member
    plan = r.plan_of(USER, r.account(USER))
    db.charge(USER, plan["cost_budget"], "member-cost-" + plan["credit_period"])
    original = r.get_auth().send.email
    def fail(*a, **kw):
        raise TimeoutError()
    monkeypatch.setattr(r.get_auth().send, "email", fail)
    assert c.post("/v1/step", json={"contents": []}).is_success
    monkeypatch.setattr(r.get_auth().send, "email", original)
    assert c.post("/v1/step", json={"contents": []}).is_success and not emails
    now = time.time()
    monkeypatch.setattr(r.time, "time", lambda: now + 301)
    assert c.post("/v1/step", json={"contents": []}).is_success and len(emails) == 1


def test_simultaneous_spend_never_mails_twice(tmp_path):
    stores = [r.Usage(str(tmp_path / "usage.db")) for _ in range(2)]
    try:
        with ThreadPoolExecutor(2) as executor:
            assert sum(executor.map(lambda u: r._alert_delivery(u, USER, "term"), stores)) == 1
        r._record_member_cost(stores[0], USER, {"cost_budget": 1}, "term", .5, 50, 50)
        assert not stores[1].used(USER, "member-cost-term")
    finally:
        for store in stores:
            store.db.close()
