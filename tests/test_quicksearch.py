"""The tray, global shortcut and toolbar share one authenticated window."""
import json
import sys
import urllib.error
from types import SimpleNamespace

import pytest

from deskmemory import appwindow, hotkey, quicksearch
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
    assert pause["key"] == "Alt+Shift+P"
    assert win.keys[1] == (hotkey.MOD_NOREPEAT | hotkey.MOD_ALT | hotkey.MOD_SHIFT, ord("P"))
    hotkey.register(win, json.dumps({"pause": hotkey.QUICK, "quick": hotkey.DEFAULT}), held)
    assert all(s["ok"] for s in (pause, quick))
    hotkey.register(win, '{"quick":"Alt+X"}', held)
    assert quick["ok"] is False and pause["ok"]
    hotkey.register(win, '{"quick":""}', held)
    assert quick["ok"] is None and list(win.keys) == [1]
    # Without a recorder, the standalone app should only register Mini.
    win.keys.clear()
    hotkey.register(win, "", {}, pause=False)
    assert list(win.keys) == [2]


def test_quick_position_and_no_self_capture():
    assert own_window("DeskMemory.exe", appwindow.TITLE)
    left = (-1920, -50, 0, 1030)
    assert quicksearch.bounds(left, 64, 1.5) == (-1470, 166, 1020, 96)
    assert quicksearch.bounds(left, 300, 1.5) == (-1470, 166, 1020, 450)
    assert quicksearch.bounds((0, 0, 600, 400), 490, 2) == (0, 0, 600, 400)
    assert quicksearch.bounds(left, 300, 1, (-800, 900)) == (-800, 730, 680, 300)


def test_compact_restores_same_form_and_minimum(monkeypatch):
    from collections import namedtuple
    Rect = namedtuple("Rectangle", "Left Top Width Height")
    Size = namedtuple("Size", "Width Height")
    area = SimpleNamespace(Left=-1600, Top=0, Right=0, Bottom=900, Width=1600, Height=900)
    screen = SimpleNamespace(WorkingArea=area)
    screens = SimpleNamespace(FromPoint=lambda p: screen, FromControl=lambda f: screen)
    forms = SimpleNamespace(Screen=screens, Cursor=SimpleNamespace(Position=(-100, 0)),
                            FormWindowState=SimpleNamespace(Normal=0))
    monkeypatch.setitem(sys.modules, "System.Drawing", SimpleNamespace(Rectangle=Rect, Size=Size))
    monkeypatch.setitem(sys.modules, "System.Windows.Forms", forms)
    original = Rect(120, 100, 1200, 820)
    minimum = Size(420, 520)
    form = SimpleNamespace(Bounds=original, MinimumSize=minimum, WindowState=2, TopMost=False,
                           Width=1200, Height=820, ClientSize=Size(1200, 820))
    bridge = appwindow.Bridge("about:blank")
    bridge._window = SimpleNamespace(native=form)
    bridge._on_ui_thread = lambda fn: fn() is None
    assert bridge.compact(66, 1, True)
    assert form.Bounds == Rect(-1140, 180, 680, 66)
    assert form.WindowState == 0 and form.MinimumSize.Height == 1 and form.TopMost
    form.Left, form.Top = -920, 130  # dragged while searching
    assert bridge.compact(400, 1)
    assert form.Bounds == Rect(-920, 130, 680, 400)
    assert bridge.compact(0, 1)
    assert form.Bounds == original and form.MinimumSize == minimum
    assert form.WindowState == 2 and not form.TopMost


def test_drag_mini_uses_pointer_and_keeps_maximized_main_window(monkeypatch):
    calls = []
    user32 = SimpleNamespace(ReleaseCapture=lambda: calls.append("release"),
                             SendMessageW=lambda *args: calls.append(args))
    monkeypatch.setattr(appwindow, "_user32", lambda: user32)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCursorPos=lambda: (-200, 90)))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace())
    bridge = appwindow.Bridge("about:blank")
    bridge._hwnd = 42
    bridge._on_ui_thread = lambda fn: fn() is None
    bridge._normal = (100, 50, 1300, 870)
    bridge._mini.saved = ("full", "minimum", "max", False)
    bridge.drag()
    assert calls == ["release", (42, appwindow.WM_NCLBUTTONDOWN, appwindow.HTCAPTION, (90 << 16) | 65336)]
    assert bridge._normal == (100, 50, 1300, 870)


def test_tray_modes_reach_an_already_open_or_loading_window(monkeypatch, tmp_path):
    sent, calls = [], []
    def wait(handles, all_, timeout):
        if not sent:
            raise StopIteration
        return handles.index(sent.pop(0))

    win = SimpleNamespace(CreateEvent=lambda *args: args[-1], SetEvent=sent.append,
                          WaitForMultipleObjects=wait, WAIT_OBJECT_0=0, INFINITE=-1)
    monkeypatch.setitem(sys.modules, "win32event", win)
    monkeypatch.setattr(quicksearch, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(quicksearch, "threading", SimpleNamespace(
        Thread=lambda target, **kw: SimpleNamespace(start=target)))
    tray = quicksearch.WindowModes(tmp_path)
    tray.request("mini")
    listener = quicksearch.WindowModes(tmp_path)
    assert not set(listener.events.values()) & set(quicksearch.WindowModes(tmp_path / "other").events.values())

    def loaded():
        calls.append("ready")
        tray.request("toggle")
        tray.request("full")

    window = SimpleNamespace(events=SimpleNamespace(loaded=SimpleNamespace(wait=loaded)), run_js=calls.append)
    with pytest.raises(StopIteration):
        listener.listen(window)
    assert calls == ["ready", 'window.deskMode("mini")', 'window.deskMode("toggle")', 'window.deskMode("full")']


def test_quick_settings_and_main_unlock(data):
    d, (_, _, c) = data
    ui = WebUI(Config(), port=18765).start()
    base = ui.url.split("/?")[0]
    headers = {"X-Token": ui.token}
    try:
        html = get(base + "/", headers)[1]
        for control in ("miniBtn", "miniGrip", "miniQuery", "miniSearch", "miniAsk"):
            assert f'id="{control}"'.encode() in html
        with pytest.raises(urllib.error.HTTPError) as err:
            get(base + "/quick", headers)
        assert err.value.code == 404
        state = {"quick_limit": 7, "quick_full": True, "quick_clear": False, "lang": "zh-Hant"}
        post(base + "/api/settings", state, headers)
        post(base + "/api/settings", {"quick_limit": 40, "quick_full": "no"}, headers)
        config = load_settings(d)
        assert config.quick_full and not config.quick_clear and config.quick_limit == 7
        ui.api.lock.setup("506192", "pin")
        main = ui.api.lock.set_mode("506192", True)["key"]
        with pytest.raises(urllib.error.HTTPError) as err:
            get(base + "/api/search?q=Gmail", headers)
        assert err.value.code == 423
        hits = json.loads(get(base + "/api/search?q=Gmail", {**headers, "X-Unlock": main})[1])["hits"]
        assert hits and hits[0]["id"] == c
    finally:
        ui.stop()


def test_shortcut_restores_minimized_window_before_focusing(monkeypatch):
    calls = []
    user32 = SimpleNamespace(IsIconic=lambda h: True, ShowWindow=lambda *args: calls.append(args),
                             SetForegroundWindow=calls.append)
    monkeypatch.setattr(appwindow, "find_window", lambda pid: 99)
    monkeypatch.setattr(appwindow, "_user32", lambda: user32)
    assert appwindow.bring_to_front(42)
    assert calls == [(99, 9), 99]
