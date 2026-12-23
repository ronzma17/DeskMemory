"""Real loopback clipboard requests on a disposable, unlocked profile."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from deskmemory import clipboard, privacy, web
from deskmemory.config import Config


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    monkeypatch.setattr(clipboard.Clipboard, "run", lambda self: None)
    monkeypatch.setattr(web.diagnostics, "start", lambda *args: None)
    ui = web.WebUI(Config(), port=18220).start()
    ui.api.clips = clipboard.Clipboard(ui.api, ui.url)
    ui.api.clips.history.set_history(True, False)
    try:
        yield ui
    finally:
        ui.stop()


def test_sleeping_list_wakes_and_rechecks_unlock(desktop, monkeypatch):
    panel = desktop.api.clips
    h = panel.history
    entered = threading.Event()
    wait = h.wait_for_change

    def watch(version, stop):
        entered.set()
        wait(version, stop, timeout=5)

    def post(version):
        body = json.dumps(dict(action="list", watch=True, version=version)).encode()
        req = Request(desktop.url.replace("/?", "/api/clipboard?"), data=body,
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=6) as r:
            return json.load(r)

    monkeypatch.setattr(h, "wait_for_change", watch)
    monkeypatch.setattr(desktop.api.lock, "_read", lambda: {})
    with ThreadPoolExecutor(1) as workers:
        pending = workers.submit(post, h.version)
        assert entered.wait(2)
        h.add("editor", "text", "first entry")
        r = pending.result(timeout=2)
        assert r["watch"] and r["rows"][0]["value"] == "first entry"
        h.add("editor", "text", "no lost wakeup")
        assert post(r["version"])["rows"][0]["value"] == "no lost wakeup"
        entered.clear()
        pending = workers.submit(post, h.version)
        assert entered.wait(2)
        monkeypatch.setattr(desktop.api.lock, "_read", lambda: {"lock": True})
        h.add("editor", "text", "must stay private")
        with pytest.raises(HTTPError) as e:
            pending.result(timeout=2)
        assert e.value.code == 423
        assert b"must stay private" not in e.value.read()


def test_shortcut_edits_merge_disable_reset_and_restart(desktop):
    api = desktop.api
    def save(action, value):
        return api.set_settings({"shortcut": {"action": action, "value": value}})["shortcuts"]

    save("quick", "Ctrl+Alt+Q")
    save("paste2", "Ctrl+Alt+8")
    assert save("paste1", "") == {"quick": "Ctrl+Alt+Q", "paste1": "", "paste2": "Ctrl+Alt+8"}
    for bad in ["Ctrl+V", "Ctrl+Alt+8", "Ctrl+Alt+Q", "X", "Ctrl+1"]:
        with pytest.raises(ValueError, match="shortcut_conflict"):
            save("paste1", bad)
    assert "paste1" not in save("paste1", None)
    assert api.clips.clip_keys["paste1"] == "Alt+Shift+1"
    api.clips.close()
    api.clips = clipboard.Clipboard(api, desktop.url)
    assert api.clips.clip_keys["paste2"] == "Ctrl+Alt+8"
    assert api.clips.history.prefs["ai"] == "0"
    api.set_settings({"shortcuts": {}})
    assert api.clips.clip_keys["paste2"] == "Alt+Shift+2"
    assert json.loads(privacy.load_settings(api.data_dir).shortcuts) == {}
