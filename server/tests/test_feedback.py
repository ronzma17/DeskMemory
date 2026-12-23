"""Feedback quotas are server-owned and separate from AI usage."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from types import SimpleNamespace

import pytest

from server.tests.test_relay import auth, fake_firestore_client, relay  # noqa: F401


STATUS = "/v1/feedback/usage"
REPORT = "/v1/report"
USER = "a@example.com"
START = 20_800 * 86400


@pytest.fixture(params=["sqlite", "firestore"])
def feedback(relay, request, monkeypatch):
    r, client, _ = relay
    if request.param == "firestore":
        monkeypatch.setattr(r, "usage", r.FirestoreUsage(fake_firestore_client(monkeypatch)()))
    monkeypatch.delenv("RELAY_MAIL_KEY", raising=False)
    clock = SimpleNamespace(now=START + 1.75)
    monkeypatch.setattr(r, "time", SimpleNamespace(time=lambda: clock.now))
    return r, client, clock


def test_feedback_limits_cover_all_categories_and_leave_points_alone(feedback, monkeypatch):
    r, client, clock = feedback
    headers = auth(r)
    notices = []
    monkeypatch.setenv("RELAY_REPORT_TO", "admin@example.invalid")
    monkeypatch.setenv("RELAY_MAIL_KEY", "mock")
    monkeypatch.setattr(r, "_report_notice", lambda *args: notices.append(args[1]))

    def status():
        result = client.get(STATUS, headers=headers)
        assert result.headers["Cache-Control"] == "no-store"
        return result.json()

    def send(**body):
        return client.post(REPORT, headers=headers, json={"kind": "feedback", **body})

    assert send(contact="invalid").status_code == 400
    assert status() == status() == dict(used=0, limit=3, remaining=3, retry_after=0, reset_at=START + 86400)
    assert send(topic="bug", text="help").json() == {"ok": True}
    assert status() == dict(used=1, limit=3, remaining=2, retry_after=60, reset_at=START + 86400)
    clock.now += 59.5
    denied = send(topic="rating", rating=5, contact="changed@example.org")
    assert denied.status_code == 429 and denied.headers["Retry-After"] == "1"
    assert denied.json() == {"detail": "feedback_cooldown", "retry_after": 1}
    clock.now += 0.5
    assert send(topic="rating", rating=5).is_success
    clock.now += 60
    assert send(topic="something-else", category="crashes", rating=100).is_success
    denied = send(topic="billing", user="other@example.org")
    assert denied.status_code == 429 and denied.headers["Retry-After"] == "86279"
    assert denied.json() == {"detail": "feedback_limit", "retry_after": 86279}
    assert status() == dict(used=3, limit=3, remaining=0, retry_after=86279, reset_at=START + 86400)
    assert notices == ["support", "reviews", "feedback"]
    assert client.get(STATUS, headers=auth(r, "other@example.org")).json()["used"] == 0
    assert client.get(STATUS, headers=auth(r)).json()["used"] == 3
    assert r.usage.used(USER, r.period_key("day")) == r.usage.used(USER, "credits-used") == 0
    assert r.usage.used(USER, "reports-" + r.period_key("day")) == 3
    assert client.post(REPORT, headers=headers, json={"kind": "crash"}).is_success


def test_anonymous_cooldown_spans_utc_reset_and_uses_source(feedback, monkeypatch):
    r, client, clock = feedback
    monkeypatch.setenv("K_SERVICE", "test")
    headers = {"X-Forwarded-For": "192.0.2.1, 192.0.2.10"}
    body = dict(kind="feedback", contact="user@example.org")
    clock.now = START + 86400 - 10
    assert client.post(REPORT, headers=headers, json=body).is_success
    headers["X-Forwarded-For"] = "192.0.2.2, 192.0.2.10"
    assert client.get(STATUS, headers=headers).json()["used"] == 1
    assert client.get(STATUS, headers={"X-Forwarded-For": "192.0.2.11"}).json()["used"] == 0
    clock.now += 10
    assert client.get(STATUS, headers=headers).json() == dict(
        used=0, limit=3, remaining=3, retry_after=50, reset_at=START + 2 * 86400)
    blocked = client.post(REPORT, headers=headers, json=dict(body, contact="different@example.org"))
    assert blocked.status_code == 429 and blocked.json()["retry_after"] == 50
    clock.now += 50
    assert client.post(REPORT, headers=headers, json=body).is_success


def test_crashes_still_share_the_total_report_cap(feedback):
    r, client, _ = feedback
    headers = auth(r)
    r.usage.charge(USER, 18, "reports-" + r.period_key("day"))
    for limit in (2, 1, 0):
        status = client.get(STATUS, headers=headers).json()
        assert status["used"] == 0 and status["remaining"] == status["limit"] == limit
        crash = client.post(REPORT, headers=headers, json={"kind": "crash"})
        assert crash.status_code == (200 if limit else 429)
    feedback = client.post(REPORT, headers=headers, json={"kind": "feedback"})
    assert feedback.status_code == 429 and feedback.json()["detail"] == "feedback_limit"


def test_sqlite_failed_save_and_simultaneous_submissions(relay, tmp_path):
    r, _, _ = relay
    first, second = r.usage, r.Usage(str(tmp_path / "u.db"))
    try:
        first.db.execute("CREATE TRIGGER fail BEFORE INSERT ON reports BEGIN SELECT RAISE(ABORT,'fail'); END")
        with pytest.raises(sqlite3.IntegrityError):
            first.add_report("feedback", USER, {})
        assert second.feedback_usage(USER)["retry_after"] == 0
        first.db.execute("DROP TRIGGER fail")

        def send(store):
            try:
                store.add_report("feedback", USER, {})
                return "accepted"
            except r._FeedbackBlocked as exc:
                return exc.detail

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(send, [first, second])) == ["accepted", "feedback_cooldown"]
        assert len(first.reports("feedback")) == second.feedback_usage(USER)["used"] == 1
    finally:
        second.db.close()
