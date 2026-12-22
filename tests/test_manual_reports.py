"""Manual feedback, ratings and saved crash reports with a local fake relay."""
import io
import json
import urllib.request
from unittest.mock import Mock

import pytest

from deskmemory import ask, crash, web
from deskmemory.store import Store


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(ask, "load_ai_key", lambda *args: None)
    monkeypatch.setattr(urllib.request, "urlopen", Mock(side_effect=AssertionError("unexpected request")))
    store = Store(tmp_path / "local.db", key=bytes(range(32)))
    try:
        yield web.Api(store, tmp_path)
    finally:
        store.close()


@pytest.mark.parametrize("reply", [None, [], {}, {"ok": False}, {"ok": 1}, {"ok": "true"}])
def test_no_success_without_explicit_receipt(api, monkeypatch, reply):
    monkeypatch.setattr(api, "_relay_post", Mock(return_value=reply))
    assert api.feedback({"text": "suggestion"}) == {"error": "report_unconfirmed"}
    assert api.rating_answer({"action": "rated", "rating": 5}) == {"error": "report_unconfirmed"}
    assert api.store.get_meta("rate_done") is None
    assert api.report_error({"detail": "failed"}) == {"sent": False}


def test_reply_error_is_preserved_and_rating_can_be_retried(api, monkeypatch):
    refused = {"error": "invalid_reply_email", "status": 400}
    monkeypatch.setattr(api, "_relay_post", Mock(return_value=refused))
    rating = {"action": "rated", "rating": 5}
    assert api.feedback({"text": "suggestion"}) == refused
    assert api.rating_answer(rating) == refused
    assert api.store.get_meta("rate_done") is None
    api._relay_post.return_value = {"ok": True}
    assert api.rating_answer(dict(rating, contact="qa@example.invalid")) == {"ok": True}
    assert api.store.get_meta("rate_done") == "rated"


def test_crash_retry_only_sends_unconfirmed_reports(api, monkeypatch):
    for exc in (ValueError(), RuntimeError()):
        crash.record(api.data_dir, exc, "web", fatal=True)
    reports = api.crashes()["reports"]
    assert len(reports) == 2
    request = {"ids": [r["id"] for r in reports]}
    send = Mock(side_effect=[{"ok": True}, {"ok": False}, {"ok": True}])
    monkeypatch.setattr(api, "_relay_post", send)
    assert api.send_crashes(request) == {"sent": 1, "error": "report_unconfirmed"}
    assert crash.pending(api.data_dir) == reports[1:]
    assert api.send_crashes(request) == {"sent": 1}
    assert send.call_args_list[1] == send.call_args_list[2]
    assert not crash.pending(api.data_dir)


@pytest.mark.parametrize("character", ["中", "🌏"])
def test_full_length_feedback_fits_report_byte_limit(api, monkeypatch, character):
    text = character * 4000

    def accept(request, **kwargs):
        assert request.full_url.endswith("/v1/report")
        assert len(request.data) <= 20_000
        assert json.loads(request.data)["text"] == text
        return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(urllib.request, "urlopen", accept)
    assert api.feedback({"text": text, "contact": "qa@example.invalid"}) == {"ok": True}


def test_feedback_counts_only_receipts_across_help_rating_and_restart(api, monkeypatch):
    # An older relay has no usage endpoint. Never label a local estimate as an account total.
    now = 20000 * 86400 + 100
    monkeypatch.setattr(web.time, "time", lambda: now)
    receipts = []

    def relay(path, body):
        if path == "/v1/feedback/usage":
            assert body is None
            return {"status": 404, "error": "not found"}
        assert path == "/v1/report"
        if body["text"] == "fail":
            return {"status": 400, "error": "invalid_reply_email"}
        receipts.append(body["topic"])
        return {"ok": True}

    monkeypatch.setattr(web.Api, "_relay_post", staticmethod(relay))
    assert api.feedback({"text": "fail"})["status"] == 400
    usage = api.feedback_usage()
    assert usage["local"] and usage["used"] == 0 and usage["remaining"] == 3
    assert api.feedback({"topic": "bug", "text": "first"}) == {"ok": True}
    reopened = web.Api(api.store, api.data_dir)
    rating = {"action": "rated", "rating": 4}
    assert reopened.rating_answer(rating) == dict(error="feedback_cooldown", status=429, retry_after=60)
    assert reopened.feedback_usage()["remaining"] == 2
    now += 60
    assert reopened.rating_answer(rating) == {"ok": True}
    now = usage["reset_at"] - 15
    assert reopened.feedback({"topic": "idea", "text": "third"}) == {"ok": True}
    assert reopened.feedback_usage()["remaining"] == 0
    assert reopened.feedback({"text": "fourth"})["error"] == "feedback_limit"
    assert receipts == ["bug", "rating", "idea"]
    now += 15
    assert reopened.feedback_usage()["remaining"] == 3
    assert reopened.feedback_usage()["retry_after"] == 45


def test_feedback_remote_totals_are_authoritative_and_only_counts_are_exposed(api, monkeypatch):
    counts = dict(used=2, remaining=1, limit=3, retry_after=0, reset_at=20000 * 86400)
    relay = Mock(return_value={**counts, "unrelated": "must not reach the UI"})
    monkeypatch.setattr(api, "_relay_post", relay)
    assert api.feedback_usage() == counts
    relay.assert_called_once_with("/v1/feedback/usage", None)
    relay.return_value = dict(counts, remaining=-1)
    assert api.feedback_usage()["local"]
