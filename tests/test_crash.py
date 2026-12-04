import json
import sys
import threading
from pathlib import Path

from deskmemory import crash


def boom(text):
    raise KeyError(text)


def test_report_is_small_redacted_and_relative(tmp_path):
    try:
        boom(f"card 4111 1111 1111 1111 in {Path.home()}/secret.txt")
    except KeyError as e:
        p = crash.record(tmp_path, e, "web")
    rep = json.loads(p.read_text())
    assert rep["type"] == "KeyError" and rep["where"] == "web" and rep["version"]
    assert "4111 1111 1111 1111" not in rep["message"] and str(Path.home()) not in rep["message"]
    assert any(f.startswith("tests/") is False and "test_crash.py" in f for f in rep["frames"])
    assert not any(str(Path.home()) in f for f in rep["frames"])


def test_pending_remove_and_keep_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(crash, "KEEP", 3)
    for k in range(5):
        p = tmp_path / crash.DIR / f"2026120{k}-000000-x.json"
        p.parent.mkdir(exist_ok=True)
        p.write_text(json.dumps({"type": "E"}))
    try:
        boom("x")
    except KeyError as e:
        crash.record(tmp_path, e, "web")
    ids = [r["id"] for r in crash.pending(tmp_path)]
    assert len(ids) == 3
    crash.remove(tmp_path, [ids[0], "../../etc/passwd"])
    assert len(crash.pending(tmp_path)) == 2


def test_thread_crash_is_caught(tmp_path, monkeypatch):
    # install() passes the crash on to the hook that was there before (pytest's, which
    # warns about it). Put quiet hooks there first; monkeypatch puts the real ones back.
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    crash.install(tmp_path, "tray")
    t = threading.Thread(target=boom, args=("thread",))
    t.start()
    t.join()
    assert crash.pending(tmp_path)[0]["where"] == "tray-thread"


def test_web_bug_saves_a_report_and_send_flow(tmp_path, monkeypatch):
    from deskmemory.web import Api
    from deskmemory.store import Store
    api = Api(Store(tmp_path / "t.db", bytes(range(32))), tmp_path)
    try:
        boom("x")
    except KeyError as e:
        crash.record(tmp_path, e, "web")
    sent = []
    monkeypatch.setattr(api, "_relay_post", lambda path, body: sent.append((path, body)) or {"ok": True})
    rid = api.crashes()["reports"][0]["id"]
    assert api.send_crashes({"ids": [rid]}) == {"sent": 1}
    assert sent[0][0] == "/v1/report" and sent[0][1]["kind"] == "crash" and "id" not in sent[0][1]
    assert api.crashes()["reports"] == []
    assert api.feedback({"rating": 4, "text": " good "}) == {"ok": True}
    assert sent[1][1]["rating"] == 4 and sent[1][1]["text"] == "good"
