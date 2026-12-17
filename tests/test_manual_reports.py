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
