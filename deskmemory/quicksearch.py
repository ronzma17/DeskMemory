"""A separate, reusable search bar. Closing the main window doesn't close this one."""
from __future__ import annotations

import os
import threading
import time

from .appwindow import AppWindow, find_window, page_color, set_pos

TITLE = "DeskMemory - Quick Search"


class Handoff:
    """One short-lived command, never a search term on disk or in a launch URL."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}
        self._expires = 0.0

    def put(self, body):
        action = body.get("action")
        q = body.get("q", "")
        if action not in ("search", "ask", "shot", "note") or not isinstance(q, str) or len(q) > 1024:
            raise ValueError("invalid quick search")
        item = {"action": action, "q": q.strip()}
        if action == "shot":
            item["id"] = int(body.get("id") or 0)
            if item["id"] <= 0:
                raise ValueError("missing screenshot")
        if action == "note":
            item["key"] = str(body.get("key", ""))[:2048]
        with self._lock:
            self._pending = item
            self._expires = time.monotonic() + 60

    def take(self):
        with self._lock:
            item, self._pending = self._pending, {}
            return item if time.monotonic() < self._expires else {}


def bounds(area, height, scale):
    """Pin the top edge as results arrive. Work areas may be left of the primary."""
    left, top, right, bottom = area
    width = min(round(680 * scale), right - left)
    y = top + (bottom - top) // 5
    h = min(round(max(64, min(height, 600)) * scale), bottom - y)
    return left + (right - left - width) // 2, y, width, h


def _event(pid):
    import win32event
    return win32event.CreateEvent(None, False, False, f"Local\\DeskMemoryQuick-{pid}")


class QuickWindow(AppWindow):
    """The tray owns the child. Only a toggle signal crosses the Windows event."""

    def toggle(self, url):
        import ctypes
        import win32event
        if not self.proc or self.proc.poll() is not None:
            self.show(url.replace("/?t=", "/quick?t="))
            self._toggle = _event(self.proc.pid)
        ctypes.windll.user32.AllowSetForegroundWindow(self.proc.pid)
        win32event.SetEvent(self._toggle)


class Bridge:
    def __init__(self):
        self._visible = False
        self._previous = 0
        self._area = None
        self._lock = threading.RLock()

    def fit(self, height, scale):
        if self._area and self._visible:
            set_pos(self._hwnd, *bounds(self._area, int(height), float(scale)), 0x14)  # no focus/z change

    def allow_main(self):
        """Let the tray bring the main window forward while the bar has focus."""
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(os.getppid())

    def hide(self, restore=False):
        import win32gui
        with self._lock:
            if not self._visible:
                return
            self._visible = False
            self._window.hide()
            if restore and self._previous and win32gui.IsWindow(self._previous):
                try:
                    win32gui.SetForegroundWindow(self._previous)
                except Exception:
                    pass    # another app took focus already

    def _toggle(self):
        import win32api
        import win32gui
        with self._lock:
            if self._visible:
                self._window.run_js("dismiss(true); true")
                return
            self._previous = win32gui.GetForegroundWindow()
            monitor = win32api.MonitorFromPoint(win32gui.GetCursorPos(), 2)
            self._area = win32api.GetMonitorInfo(monitor)["Work"]
            self._visible = True
            self.fit(64, 1)
            self.fit(64, self._window.run_js("window.devicePixelRatio") or 1)
            self._window.show()
            try:
                win32gui.SetForegroundWindow(self._hwnd)
            except Exception:
                pass
            self._window.run_js("activateBar(); true")

    def _listen(self):
        import win32api
        import win32con
        import win32event
        self._hwnd = find_window(os.getpid(), TITLE)
        event = _event(os.getpid())
        parent = win32api.OpenProcess(win32con.SYNCHRONIZE, False, os.getppid())
        # A single wait, with no idle polling. Don't outlive the tray if it crashes.
        while win32event.WaitForMultipleObjects([event, parent], False, win32event.INFINITE) == 0:
            try:
                self._toggle()
            except Exception as e:
                print(f"[quick] {e}")
                self.hide()
        self._window.destroy()


def run(url, data_dir):
    """Own WebView2 process, like the main app, with no main-window mutex."""
    import webview
    from .display import make_dpi_aware
    make_dpi_aware()
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    bridge = Bridge()
    bridge._window = webview.create_window(
        TITLE, url, width=680, height=64, min_size=(180, 50), frameless=True,
        easy_drag=False, shadow=True, hidden=True, on_top=True,
        background_color=page_color(data_dir), js_api=bridge)

    # Only listen once. Reloading an already open page mustn't add another waiter.
    def listen():
        bridge._window.events.loaded.wait()
        bridge._listen()
    threading.Thread(target=listen, daemon=True, name="quick-toggle").start()
    webview.start(gui="edgechromium", private_mode=True)
    return 0
