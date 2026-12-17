"""Offline privacy regression checks with entirely synthetic log content."""
import json
import os
import sys
import time

import pytest

from deskmemory import crash, sessionlog


SECRET = "acct@example.invalid /Users/local/notes C:\\Users\\alias\\draft 驗證碼 482-123 ?t=abc"


@pytest.mark.parametrize("name", sessionlog.FILES)
def test_no_console_logs_keep_events_not_stdout(tmp_path, monkeypatch, name):
    for old in sessionlog.FILES:
        for suffix in ("", ".1"):
            (tmp_path / (old + suffix)).write_text(SECRET, encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", None)
        patch.setattr(sys, "stderr", None)
        sessionlog.install(tmp_path, name)
        assert sys.stdout is sys.stderr
        print(f"#11 09:22:10 Browser | {SECRET} | 45 chars, OCR 66 ms")
        print("Data folder:", SECRET)
        print("[page] problem in ", SECRET)
        print("[skip] capture failed:", SECRET, file=sys.stderr)
        print("[window] 09:22 FROZEN", SECRET)
        print(f'[test] PIN code for {SECRET}: 123456')
        print('{"password":"never-store"}')
        sessionlog.dump_stacks()
        sys.stdout.flush()
    text = (tmp_path / name).read_text()
    assert "capture failed" in text and "window frozen" in text and "stack sessionlog:" in text
    assert not any(x in text for x in ("example.invalid", "alias", "482-123", "?t=abc", "never-store",
                                       "09:22:10 Browser", "123456", "/Users/", str(tmp_path)))
    assert list(tmp_path.iterdir()) == [tmp_path / name]


def test_size_rotation_age_and_retained_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(sessionlog, "MAX_BYTES", 175)
    out = sessionlog.SessionLog(tmp_path / "deskmemory.log")
    for _ in range(20):
        out.write("[tray] stopped: " + SECRET)
    assert out.previous.is_file()
    assert all(f.stat().st_size <= 175 for f in tmp_path.iterdir())
    assert len(list(tmp_path.iterdir())) == 2
    later = int(time.time()) + sessionlog.MAX_AGE + 10
    # New mtime from a recent append must not extend a file's first entry.
    os.utime(out.path, (later, later))
    monkeypatch.setattr(sessionlog.time, "time", lambda: later)
    out.write("[settings] reloaded")
    assert not out.previous.exists()
    assert "recorder stopped" not in out.path.read_text()
    assert "settings reloaded" in out.path.read_text()


def test_no_console_log_failure_does_not_end_session(tmp_path):
    path = tmp_path / "window.log"
    path.mkdir()  # not writable as a log file
    output = sessionlog.SessionLog(path)
    text = "[window] " + SECRET
    assert output.write(text) == len(text)
    output.flush()
    assert path.is_dir()


def test_console_is_untouched_and_no_new_log_is_created(tmp_path):
    current = sys.stdout
    sessionlog.install(tmp_path, "deskmemory.log")
    assert sys.stdout is current
    assert not list(tmp_path.iterdir())


def test_crash_report_never_quotes_exception_or_unknown_fields(tmp_path):
    data = tmp_path / crash.DIR
    data.mkdir()
    legacy = data / "20260101-000000-web.json"
    legacy.write_text(json.dumps({"type": "OSError", "message": "WinError 32 " + SECRET,
                                  "frames": [SECRET, "deskmemory/store.py:7 read"],
                                  "extra": SECRET, "where": SECRET, "fatal": True}))
    generated = crash.record(tmp_path, ValueError(SECRET), "web")
    reports = crash.pending(tmp_path)
    assert len(reports) == 2
    assert SECRET not in generated.read_text() and "Details withheld" in generated.read_text()
    old = json.loads(legacy.read_text())
    assert old["message"] == "winerror 32" and old["frames"] == ["deskmemory/store.py:7 read"]
    assert "extra" not in old and old["where"] == "app"
    sent = []
    result = crash.send(tmp_path, [r["id"] for r in reports],
                        lambda path, body: sent.append(body) or {"ok": True})
    assert result == {"sent": 2}
    assert "example.invalid" not in json.dumps(sent)


def test_large_and_expired_reports_are_pruned(tmp_path):
    d = tmp_path / crash.DIR
    d.mkdir()
    old = d / "20260101-000000-tray.json"
    old.write_text("{}")
    expired = time.time() - sessionlog.MAX_AGE - 1
    os.utime(old, (expired, expired))
    (d / "large.json").write_bytes(b"x" * (crash.MAX_REPORT_BYTES + 1))
    assert not crash.pending(tmp_path)
    assert not list(d.iterdir())
