"""Windows panel and tray run in distinct processes. Simulate their native boundary."""
import ctypes
import os
import sys
import threading
import weakref
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import appwindow, clip_window, clipboard


class Event:
    def __init__(self, manual, ready):
        self.manual = manual
        self.ready = ready

    def wait(self, timeout):
        assert timeout == 0
        if not self.ready:
            return 258
        self.ready = self.manual
        return 0


class Closed:
    def __iadd__(self, callback):
        self.callback = callback
        return self


@pytest.fixture
def desktop(monkeypatch):
    monkeypatch.setattr(clipboard, "sys", NS(platform="win32"))
    # Win32 named events disappear when the last handle is closed.
    events = weakref.WeakValueDictionary()
    native = NS(CreateEvent=lambda _, m, r, n: events.setdefault(n, Event(m, r)),
                OpenEvent=lambda _, inherit, n: events[n], WaitForSingleObject=Event.wait,
                WAIT_OBJECT_0=0)
    monkeypatch.setitem(sys.modules, "win32event", native)
    # Two editor windows in the same external process and the panel in our own.
    pid = os.getpid() + 1
    desk = NS(fg=20, pids={10: os.getpid(), 20: pid, 30: pid, 40: pid + 1},
              locked=False, seq=7, modifiers=0, minimized=False, sent=[], copied=[])
    gui = NS(GetForegroundWindow=lambda: desk.fg, IsWindowVisible=lambda h: True,
             IsIconic=lambda h: desk.minimized, GetClassName=lambda h: "Progman" if h == 40 else "Editor")
    monkeypatch.setitem(sys.modules, "win32gui", gui)
    monkeypatch.setitem(sys.modules, "win32process", NS(GetWindowThreadProcessId=lambda h: (0, desk.pids[h])))

    def send(count, batch, size):
        assert size == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
        assert count == len(batch) == 4 and all(x.kind == 1 for x in batch)
        desk.sent.extend((x.data.key.vk, x.data.key.flags) for x in batch)
        return count

    user = NS(SetWinEventHook=Mock(return_value=55), UnhookWinEvent=Mock(),
              SetForegroundWindow=Mock(side_effect=lambda h: setattr(desk, "fg", h) or True),
              GetClipboardSequenceNumber=lambda: desk.seq, GetAsyncKeyState=lambda k: desk.modifiers,
              SendInput=send)
    monkeypatch.setattr(ctypes, "WinDLL", lambda n: user, raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, raising=False)
    monkeypatch.setattr(ctypes, "windll", NS(user32=user), raising=False)
    monkeypatch.setattr(appwindow, "_user32", lambda: user)
    tray = clipboard.Clipboard.__new__(clipboard.Clipboard)
    tray._signal = clip_window.PanelSignal()
    tray._signal.visible.ready = True
    tray.mu, tray.history, tray.key, tray.seq = threading.RLock(), None, "key", 7
    tray.window = NS(proc=NS(pid=os.getpid(), poll=lambda: None))
    tray.api = NS(lock=NS(valid=lambda k: not desk.locked))
    tray.copy = lambda i: desk.copied.append(i) or True
    tray.target = (20, pid)  # The tray hasn't polled since the latest mouse click.
    panel = clip_window.PanelController(None, clip_window.PanelSignal(tray._signal.name), lambda: 10)
    panel.epoch = 1
    form = NS(FormClosed=Closed(), Show=lambda: None, Activate=lambda: setattr(desk, "fg", 10))
    monkeypatch.setattr(appwindow, "_queue_panel_action", lambda w, f: f(form) or True)
    monkeypatch.setattr(clip_window, "position_hidden", lambda h: None)
    assert panel.ready(1)
    hook = user.SetWinEventHook.call_args.args[3]
    desk.activate = lambda h: hook(55, 3, h, 0, 0, 0, 0)
    desk.paste = lambda stamp, row=5: tray.command({"action": "paste", "id": row, "handoff": stamp}, tray.key)
    desk.user, desk.panel, desk.tray, desk.form = user, panel, tray, form
    return desk


def test_open_and_repeat_mouse_paste_on_visible_panel(desktop):
    d = desktop
    assert d.paste(d.panel.allow_paste(5, 1)) == {"ok": True, "pasted": True}
    assert d.fg == 20
    d.activate(30)  # User clicked another editor and immediately clicked the same row.
    d.fg = 10
    stamp = d.panel.allow_paste(5, 1)
    assert d.paste(stamp)["pasted"]
    assert d.fg == 30 and d.tray.opened()
    assert not d.paste(stamp)["pasted"]  # one use
    assert d.sent == [(17, 0), (86, 0), (86, 2), (17, 2)] * 2
    d.form.FormClosed.callback()
    d.user.UnhookWinEvent.assert_called_once_with(55)


@pytest.mark.parametrize("reason", ["desktop", "stale", "hidden", "owner", "minimized", "focus", "denied"])
def test_invalid_target_cannot_redirect_focus(desktop, reason):
    d = desktop
    if reason == "desktop":
        d.activate(40)
    elif reason == "hidden":
        d.tray._signal.visible.ready = False
    elif reason == "owner":
        d.pids[20] += 1
    elif reason == "minimized":
        d.minimized = True
    elif reason == "focus":
        d.fg = 30
    elif reason == "denied":
        d.user.SetForegroundWindow.side_effect = lambda h: False
    assert not d.panel.allow_paste(5, 0 if reason == "stale" else 1)
    assert d.user.SetForegroundWindow.call_count == int(reason == "denied")


@pytest.mark.parametrize("reason", ["window", "owner", "sequence", "modifier", "row", "missing", "expired"])
def test_focus_or_request_change_falls_back_to_copy(desktop, reason, monkeypatch):
    d = desktop
    stamp = d.panel.allow_paste(5, 1)
    if reason == "window":
        d.fg = 30  # Same PID as original window
    elif reason == "owner":
        d.pids[20] += 1
    elif reason == "sequence":
        d.seq += 1
    elif reason == "modifier":
        d.modifiers = 0x8000
    elif reason == "missing":
        stamp = None
    elif reason == "expired":
        monkeypatch.setattr(clip_window.time, "monotonic_ns", lambda: int(stamp) + 2_000_000_000)
    row = 6 if reason == "row" else 5
    assert d.paste(stamp, row) == {"ok": True, "pasted": False}
    assert d.copied == [row] and not d.sent
    d.user.SetForegroundWindow.assert_called_once_with(20)


def test_lock_between_click_and_copy_prevents_transfer(desktop):
    d = desktop
    stamp = d.panel.allow_paste(5, 1)
    d.locked = True
    assert not d.paste(stamp)["ok"]
    assert not d.sent and not d.copied


def test_windows_blocked_input_preserves_copy_without_retry(desktop):
    d = desktop
    d.user.SendInput = Mock(return_value=0)
    assert d.paste(d.panel.allow_paste(5, 1)) == {"ok": True, "pasted": False}
    assert d.copied == [5]
    d.user.SendInput.assert_called_once()


@pytest.mark.parametrize("count,released", [(1, [17]), (2, [86, 17]), (3, [17])])
def test_partial_send_only_releases_pressed_keys(count, released):
    user = NS(SendInput=Mock(side_effect=[count, len(released)]))
    assert not clip_window.send_paste(user)
    n, raw, _ = user.SendInput.call_args.args
    batch = ctypes.cast(raw, ctypes.POINTER(clip_window._Input))[:n]
    assert [(k.data.key.vk, k.data.key.flags) for k in batch] == [(key, 2) for key in released]


@pytest.mark.skipif(os.name != "nt", reason="native Win32 event handles")
def test_real_private_event_is_one_use():
    tray = clip_window.PanelSignal()
    panel = clip_window.PanelSignal(tray.name)
    stamp = panel.offer_paste(10, 200, 30)
    assert not tray.take_paste(stamp, 10, 201, 30)
    assert tray.take_paste(stamp, 10, 200, 30)
    assert not tray.take_paste(stamp, 10, 200, 30)


@pytest.mark.parametrize("next_window", [20, 30])
def test_asynchronous_focus_never_chases_a_new_window(desktop, monkeypatch, next_window):
    d = desktop
    d.user.SetForegroundWindow.side_effect = lambda h: True
    monkeypatch.setattr(clip_window.time, "sleep", lambda delay: setattr(d, "fg", next_window))
    assert bool(d.panel.allow_paste(5, 1)) == (next_window == 20)
    d.user.SetForegroundWindow.assert_called_once_with(20)
