"""Tray bindings, search-window lifecycle and the authenticated main-window handoff."""
import json
import urllib.error

import pytest

from deskmemory import hotkey, quicksearch
from deskmemory.config import Config
from deskmemory.privacy import load_settings
from deskmemory.selfscreen import own_window
from deskmemory.web import WebUI
from test_web import data, get, post  # noqa: F401


def test_bindings_can_swap_disable_and_report_conflict(monkeypatch):
    class Windows:
        keys = {}

        def RegisterHotKey(self, hwnd, i, mod, vk):
            if (mod, vk) in self.keys.values() or vk == ord("X"):
                return False
            self.keys[i] = (mod, vk)
            return True

        def UnregisterHotKey(self, hwnd, i):
            self.keys.pop(i)

    win, held = Windows(), {}
    pause, quick = {}, {}
    monkeypatch.setattr(hotkey, "BINDINGS", {1: ("pause", pause), 2: ("quick", quick)})
    hotkey.register(win, "", held)
    assert win.keys[2] == (hotkey.MOD_NOREPEAT | hotkey.MOD_ALT | hotkey.MOD_SHIFT, ord("M"))
    assert pause["key"] == "Ctrl+Alt+P"
    hotkey.register(win, json.dumps({"pause": hotkey.QUICK, "quick": hotkey.DEFAULT}), held)
    assert all(s["ok"] for s in (pause, quick))
    hotkey.register(win, '{"quick":"Alt+X"}', held)
    assert quick["ok"] is False and pause["ok"]
    hotkey.register(win, '{"quick":""}', held)
    assert quick["ok"] is None and list(win.keys) == [1]


def test_quick_position_and_no_self_capture():
    assert own_window("DeskMemory.exe", quicksearch.TITLE)
    left = (-1920, -50, 0, 1030)
    assert quicksearch.bounds(left, 64, 1.5) == (-1470, 166, 1020, 96)
    assert quicksearch.bounds(left, 300, 1.5) == (-1470, 166, 1020, 450)
    assert quicksearch.bounds((0, 0, 600, 400), 490, 2) == (0, 80, 600, 320)


def test_handoff_expires_and_rejects_unknown_commands(monkeypatch):
    h = quicksearch.Handoff()
    with pytest.raises(ValueError):
        h.put({"action": "execute"})
    h.put({"action": "search", "q": " abc "})
    assert h.take() == {"action": "search", "q": "abc"}
    assert not h.take()
    h.put({"action": "ask", "q": "old question"})
    monkeypatch.setattr(quicksearch.time, "monotonic", lambda: float("inf"))
    assert not h.take()


def test_quick_settings_search_and_handoff(data):
    d, (a, b, c) = data
    opened = []

    class Tray:
        def open_main(self):
            opened.append(True)

    ui = WebUI(Config(), port=18765, recorder=Tray()).start()
    base = ui.url.split("/?")[0]
    headers = {"X-Token": ui.token}
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            get(base + "/quick")
        assert err.value.code == 403
        html = get(base + "/quick", headers)[1]
        assert b"activateBar" in html and b"<!--brain-->" not in html
        state = {"quick_limit": 7, "quick_full": True, "quick_clear": False, "lang": "zh-Hant"}
        post(base + "/api/settings", state, headers)
        post(base + "/api/settings", {"quick_limit": 40, "quick_full": "no"}, headers)
        assert load_settings(d).quick_full
        config = json.loads(get(base + "/api/quick/config", headers)[1])
        assert config["limit"] == 7 and not config["clear"] and config["lang"] == "zh-Hant"
        hits = json.loads(get(base + "/api/search?q=Gmail", headers)[1])["hits"]
        assert hits and hits[0]["id"] == c
        cmd = {"action": "shot", "q": "Gmail", "id": c}
        post(base + "/api/quick/open", cmd, headers)
        assert opened == [True]
        assert post(base + "/api/quick/take", {}, headers)[1] == cmd
        assert post(base + "/api/quick/take", {}, headers)[1] == {}
        ui.api.lock.setup("506192", "pin")
        main = ui.api.lock.set_mode("506192", True)["key"]
        for path in ("take", "open"):
            with pytest.raises(urllib.error.HTTPError) as err:
                post(base + "/api/quick/" + path, cmd, headers)
            assert err.value.code == 423
        assert opened == [True]
        key = ui.api.lock.unlock("506192")["key"]
        post(base + "/api/quick/close", {}, {**headers, "X-Unlock": key})
        assert not ui.api.lock.valid(key) and ui.api.lock.valid(main)
    finally:
        ui.stop()


def test_warm_toggle_and_focus_restore(monkeypatch):
    import sys
    from types import SimpleNamespace

    calls = []
    fake = SimpleNamespace(
        GetForegroundWindow=lambda: 77, GetCursorPos=lambda: (-30, 80),
        MonitorFromPoint=lambda pos, _: pos, GetMonitorInfo=lambda pos: {"Work": (-1280, 0, 0, 800)},
        IsWindow=lambda h: h == 77, SetForegroundWindow=lambda h: calls.append(h))
    for mod in ("win32api", "win32gui"):
        monkeypatch.setitem(sys.modules, mod, fake)
    monkeypatch.setattr(quicksearch, "set_pos", lambda hwnd, *args: calls.append(args))
    bridge = quicksearch.Bridge()
    bridge._hwnd = 42
    bridge._window = SimpleNamespace(
        show=lambda: calls.append("show"), hide=lambda: calls.append("hide"),
        run_js=lambda js: 1.25 if js == "window.devicePixelRatio" else calls.append(js))
    bridge._toggle()
    assert calls[-4:] == [(-1065, 160, 850, 80, 20), "show", 42, "activateBar(); true"]
    bridge._toggle()
    assert calls[-1] == "dismiss(true); true"
    bridge.hide(True)
    assert calls[-2:] == ["hide", 77]
    bridge._toggle()
    bridge.hide(False)
    assert calls[-1] == "hide"   # a click outside mustn't take focus back
