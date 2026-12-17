import io
import json
import sqlite3

import pytest

from deskmemory import __version__, crash, diagnostics as diag


def test_consent_required_and_no_backfill(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(diag, "_post", sent.append)
    assert diag.choice(tmp_path) is None
    assert not diag.record(tmp_path, "capture")
    assert not (tmp_path / diag.FILE).exists()
    for value in ["true", 1, None]:
        with pytest.raises(ValueError):
            diag.configure(tmp_path, value)
    diag.configure(tmp_path, False)
    assert diag.choice(tmp_path) is False
    assert not diag.record(tmp_path, "web")
    diag.configure(tmp_path, True)
    diag.flush(tmp_path)
    assert not sent
    diag.record(tmp_path, "database")
    diag.configure(tmp_path, False)
    diag.configure(tmp_path, True)
    diag.flush(tmp_path)
    assert not sent


def test_only_counters_leave_device(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    secret = "private@example.org /Users/name/Documents/bills ?t=secret"
    assert not diag.record(tmp_path, secret)
    assert not diag.record(tmp_path, "script", code=secret)
    for _ in range(2):
        assert diag.record(tmp_path, "web", ValueError(secret))
    calls = []

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == diag.DEFAULT_RELAY + "/v1/diagnostics"
            assert not request.has_header("Authorization")
            calls.append(json.loads(request.data))
            return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(diag.urllib.request, "build_opener", lambda *_: Opener())
    diag.flush(tmp_path)
    diag.flush(tmp_path)
    assert calls == [dict(module="web", site="", code="invalid", version=__version__, count=2,
                          os=calls[0]["os"])]
    assert secret.encode() not in (tmp_path / diag.FILE).read_bytes()


def test_fatal_retry_and_concurrent_count(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    crash.record(tmp_path, RuntimeError("personal"), "tray", fatal=True)
    assert not crash.to_ask(tmp_path)
    seen = []

    def post(event):
        seen.append(event)
        if len(seen) == 1:
            raise TimeoutError
        if len(seen) == 2:
            diag.record(tmp_path, "app", code="fatal")
        return True

    monkeypatch.setattr(diag, "_post", post)
    with pytest.raises(TimeoutError):
        diag.flush(tmp_path)
    for _ in range(3):
        diag.flush(tmp_path)
    assert len(seen) == 3 and all(e["code"] == "fatal" and e["count"] == 1 for e in seen)


def test_expiry_tampering_and_withdrawal(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    for module in ["backup", "app", "ocr", "login"]:
        diag.record(tmp_path, module)
    with sqlite3.connect(tmp_path / diag.FILE) as db:
        db.execute("UPDATE queue SET created=0 WHERE module='backup'")
        db.execute("UPDATE queue SET code='secret' WHERE module='app'")
    sent = []

    def revoke(e):
        sent.append(e)
        diag.configure(tmp_path, False)
        return True

    monkeypatch.setattr(diag, "_post", revoke)
    diag.flush(tmp_path)
    assert [e["module"] for e in sent] == ["ocr"]
    assert not diag.choice(tmp_path)


def test_source_location_without_user_path(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    sent = []
    monkeypatch.setattr(diag, "_post", lambda event: sent.append(event) or True)
    from deskmemory import backup
    try:
        backup.normalize_code(None)
    except Exception as exc:
        diag.record(tmp_path, "backup", exc)
    diag.flush(tmp_path)
    assert sent[0]["site"].startswith("backup.py:")
    assert sent[0]["site"].split(":")[1].isdecimal()
