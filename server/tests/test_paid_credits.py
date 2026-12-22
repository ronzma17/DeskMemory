"""Existing pack owners keep their balance without inheriting a subscription."""

import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient
from server import relay as r

USER = "pack-owner@example.com"


@pytest.fixture
def app(monkeypatch):
    for key in ("PLANS", "PRICES", "COMPED", "MANUAL_MODELS", "FREE_DAILY_USD", "POINT_USD"):
        monkeypatch.delenv("RELAY_" + key, raising=False)
    monkeypatch.setenv("RELAY_SECRET", "test-only-fake-secret")
    monkeypatch.setenv("RELAY_WELCOME_DAYS", "30")
    monkeypatch.setattr(r, "usage", r.Usage(":memory:"))
    monkeypatch.setattr(r, "vault", r.LocalVault(":memory:"))
    monkeypatch.setattr(r, "forward", lambda *_: (200, {**r._plain_response("ok"),
                                                        "usageMetadata": {"promptTokenCount": 80_000}}))
    acct = {"welcome_pending": True}
    assert r._grant_gift(USER, acct, False, False, 0, time.time())["claimed"]
    r.usage.set_account(USER, acct)
    try:
        with TestClient(r.app) as client:
            client.headers["Authorization"] = "Bearer " + r.mint(USER)
            yield client
    finally:
        r.vault.db.close()
        r.usage.db.close()


def test_exhausted_gift_can_spend_existing_pack_even_if_free_budget_is_exhausted(app, monkeypatch):
    r.usage.charge(USER, 1_000, "gift")
    r.add_credits(USER, 3_000)
    monkeypatch.setenv("RELAY_FREE_DAILY_USD", "0.001")
    day = "usd-" + r.period_key("day")
    r.usage.charge("_free_usd", 1_000, day)
    res = app.post("/v1/step", json={"contents": []})
    assert res.status_code == 200
    answer = res.json()
    assert answer["points"] == answer["credits_spent"] == 8
    assert answer["plan"] == "welcome" and answer["points_used"] == 1_000
    assert answer["credits"] == 2_992
    assert r.usage.used("_free_usd", day) == 1_000


def test_gift_then_lessons_then_pack_and_diary_stays_separate(app):
    r.usage.charge(USER, 998, "gift")
    r.usage.award_lesson(USER, ["one", "two", "three"], "network", "day", 3)
    r.add_credits(USER, 50)
    res = app.post("/v1/step", json={"contents": []})
    assert res.status_code == 200
    answer = res.json()
    assert answer["points_used"] == 1_000 and answer["lesson_left"] == 0
    assert answer["points"] == 8 and answer["credits_spent"] == 3
    assert answer["credits"] == 47
    assert r.usage.used("_free_usd", "usd-" + r.period_key("day")) == 5_000
    diary = app.post("/v1/step", json={"contents": [], "purpose": "diary", "diary_task": "day"})
    assert diary.status_code == 200
    assert diary.json()["credits_spent"] == 0
    assert r.credits_left(USER) == 47


@pytest.mark.parametrize("expired_plan", ["welcome", "pro", "max"])
def test_expiry_allows_paid_questions_without_restoring_other_entitlements(app, expired_plan):
    r.usage.set_account(USER, {"plan": expired_plan, "until": 2, "gift_until": 2, "welcomed_at": 1})
    month = r.period_key("month")
    r.usage.charge(USER, 903, month)
    r.usage.charge(USER, 130, "gift")
    r.add_credits(USER, 2)
    me = app.get("/v1/me").json()
    assert me["plan"] == "free" and me["why"] == me["per"] == "credits"
    assert me["points_limit"] == me["points_used"] == me["diary_limit"] == 0
    assert me["resets_at"] is None and me["diary_resets_at"] is None
    assert me["ai"] and me["models"] == [r.HAIKU]
    assert app.post("/v1/step", json={"model": "claude-opus-5-5"}).status_code == 402
    assert app.post("/v1/step", json={"purpose": "diary"}).status_code == 402
    assert r.credits_left(USER) == 2
    held = app.post("/v1/step", json={"contents": []})
    assert held.status_code == 429 and held.json()["required_points"] == 8
    assert "response" not in held.json() and r.credits_left(USER) == 2
    r.add_credits(USER, 6)
    answer = app.post("/v1/step", json={"resume_id": held.json()["resume_id"]}).json()
    assert answer["points"] == answer["credits_spent"] == 8
    assert answer["credits"] == 0
    assert r.usage.used(USER, month) == 903 and r.usage.used(USER, "gift") == 130
    assert not app.get("/v1/me").json()["ai"]
    assert app.post("/v1/step", json={}).status_code == 402
    r.add_credits(USER, 3_000)
    assert r.credits_left(USER) == 3_000


def test_provider_failure_does_not_charge_or_hold_the_last_paid_answer(app, monkeypatch):
    r.usage.charge(USER, 1_000, "gift")
    r.add_credits(USER, 5)
    monkeypatch.setattr(r, "forward", lambda *_: (503, {}))
    assert app.post("/v1/step", json={"contents": []}).status_code == 503
    assert r.credits_left(USER) == 5
    r.usage.lease(USER, "first", ("gift", 1_000, 9))
    with pytest.raises(r.HTTPException) as busy:
        r.usage.lease(USER, "second", ("gift", 1_000, 9))
    assert busy.value.status_code == 503
    r.usage.lease(USER, "first")
    assert r.usage.settle_answer(USER, "gift", 1_000, 9) == 5
    assert r.usage.settle_answer(USER, "gift", 1_000, 9) == 0


def test_plan_transition_keeps_gift_and_monthly_allowances_independent(app):
    r.add_credits(USER, 50)
    r.usage.charge(USER, 999, "gift")
    acct = dict(r.usage.get_account(USER), plan="pro", why="paid", until=time.time() + 3_600)
    r.usage.set_account(USER, acct)
    paid = app.post("/v1/step", json={"model": r.HAIKU}).json()
    assert paid["plan"] == "pro" and paid["points_used"] == 8
    assert paid["credits_spent"] == 0 and paid["credits"] == 50
    assert r.usage.used(USER, "gift") == 999
    r.usage.set_account(USER, dict(acct, until=1))
    gift = app.post("/v1/step", json={"model": r.HAIKU}).json()
    assert gift["plan"] == "welcome" and gift["points_used"] == 1_000
    assert gift["credits_spent"] == 7 and gift["credits"] == 43
    assert r.usage.used(USER, r.period_key("month")) == 8
