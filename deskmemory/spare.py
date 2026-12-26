"""The next window, made ahead of time (Windows, 12-26): a click on the icon shows it in a moment instead of two seconds.

Almost all of that time went into starting: a program, pywebview, the browser engine. So once a window was closed, the
tray starts the program of the next one, and that one waits out of sight with an empty page: the server holds the page's
script back (web.page_html), so nothing runs, nothing is asked and nothing of the user's is in it. When it opens, the
page starts like any other, with the language, the theme, the account and the PIN lock of that moment. Each program still
shows one window and ends with it.

A window that doesn't show within a few seconds ends itself, and the tray opens one the ordinary way.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid

SPARE_ENV = "DESKMEMORY_SPARE_ID"        # how the tray tells the window's program that it has to wait
MODES = ("full", "mini", "phone")
LATEST = 4.0                             # seconds from the click until it has to be on the screen
GETTING_READY = 30                       # ...and until a new one has its page. Then it isn't coming


class Signal:
    """Private Win32 events for this one window, like the clipboard's (clip_window.PanelSignal). No links or keys here."""

    def __init__(self, name: str = "") -> None:
        import win32event
        self.name = name or "Local\\DeskMemory.Window." + uuid.uuid4().hex
        self.modes = [win32event.CreateEvent(None, True, False, f"{self.name}.{mode}") for mode in MODES]
        self.ready, self.shown = (win32event.CreateEvent(None, True, False, f"{self.name}.{x}") for x in ("ready", "shown"))


class Spare:
    """The tray's end. `start(name)` starts the window's program."""

    def __init__(self, start) -> None:
        self.signal = Signal()
        self.proc: subprocess.Popen = start(self.signal.name)

    def waits(self) -> bool:
        return self.proc.poll() is None

    def open(self, mode: str) -> subprocess.Popen:
        import ctypes

        import win32event
        ctypes.windll.user32.AllowSetForegroundWindow(self.proc.pid)     # the click was the tray's: pass on its right to the front
        win32event.SetEvent(self.signal.modes[MODES.index(mode if mode in MODES else "mini")])
        return self.proc

    def came(self) -> bool:
        """Wait until it is on the screen. False: its program ended before, or it takes too long. A click can also come
        while it is still getting ready, and on a slow computer that alone may take a while."""
        import win32event

        def on(event, ms=0) -> bool:
            return win32event.WaitForSingleObject(event, ms) == win32event.WAIT_OBJECT_0
        ready, until = on(self.signal.ready), time.monotonic() + LATEST * 1.25
        while self.waits() and not on(self.signal.shown, 100):
            if not ready:
                ready, until = on(self.signal.ready), time.monotonic() + LATEST * 1.25
            if time.monotonic() > until:
                break
        return on(self.signal.shown)


class Waiting:
    """The other end, in the window's own program. Whatever goes wrong here ends it: the tray has another way."""

    def __init__(self, name: str, bridge, url: str, data_dir) -> None:
        from . import appwindow
        self.signal, self.bridge, self.url, self.data_dir = Signal(name), bridge, url, data_dir
        self.resting = True
        self.made_for = appwindow.start_size(data_dir), appwindow.screens_line(), appwindow.page_color(data_dir)

    def attach(self) -> None:
        self.bridge._window.events.before_show += self.hide
        threading.Thread(target=self.run, name="spare", daemon=True).start()

    def hide(self) -> None:
        """pywebview shows a hidden window once, see-through. Not in the taskbar, and without taking the keyboard."""
        import win32gui
        form = self.bridge._window.native
        form.Opacity = 0                  # pywebview does that next, and writes the styles anew: ours have to come after it
        hwnd = form.Handle.ToInt64()
        # with WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, without WS_EX_APPWINDOW
        win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x08000080) & ~0x40000)

    def run(self) -> None:
        import win32api
        import win32event

        from .appwindow import end_now
        try:
            tray = win32api.OpenProcess(0x00100000, False, os.getppid())        # SYNCHRONIZE
            if not self.bridge._window.events.loaded.wait(GETTING_READY):
                raise TimeoutError("the page did not load")
            self.on_form(self.rest)
            win32event.SetEvent(self.signal.ready)
            got = win32event.WaitForMultipleObjects([tray, *self.signal.modes], False, win32event.INFINITE)
            if got != win32event.WAIT_OBJECT_0:                                  # else the tray is gone
                self.open(MODES[got - win32event.WAIT_OBJECT_0 - 1])
                return
        except Exception as e:
            print(f"[window] made ahead of time: {type(e).__name__}: {e}")
        end_now()

    def on_form(self, work) -> None:
        """work(form) on the window's own thread. Later: nobody waits for it here."""
        def go() -> None:
            try:
                work(self.bridge._window.native)
            except Exception as e:
                print(f"[window] made ahead of time: {type(e).__name__}: {e}")
        self.bridge._on_ui_thread(go)

    def rest(self, form) -> None:
        from .appwindow import end_now
        self.memory(form, "Low")
        # the browser engine broke down (a new graphics driver, no memory left): this window is no use any more
        form.browser.webview.CoreWebView2.ProcessFailed += lambda *_: self.resting and end_now()

    @staticmethod
    def memory(form, level: str) -> None:
        from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level
        form.browser.webview.CoreWebView2.MemoryUsageTargetLevel = getattr(Level, level)

    def open(self, mode: str) -> None:
        import win32event
        import win32gui

        from . import appwindow
        from .privacy import load_settings
        from .quicksearch import WindowModes
        self.resting = False
        limit = threading.Timer(LATEST, appwindow.end_now)      # a page that hangs can't answer
        limit.daemon = True
        limit.start()
        window, (size, screens, color) = self.bridge._window, self.made_for
        if appwindow.screens_line() != screens:                 # another screen or scaling since: made for the wrong one
            raise RuntimeError("the screens changed")
        if not appwindow.only_window(self.data_dir):
            raise RuntimeError("another window is open")
        print(f"[window] {time.strftime('%Y-%m-%d %H:%M:%S')} starting. It was ready. Screens: {screens}")
        now = appwindow.page_color(self.data_dir)
        self.on_form(lambda form: self.awake(form, now if now != color else ""))
        try:
            settings = load_settings(self.data_dir)
            looks = settings.theme, settings.font_size
        except Exception:
            looks = "system", "m"
        page = self.url + ("&page=phone" if mode == "phone" else "")
        if window.run_js("deskGo(%s)" % ", ".join(map(json.dumps, (page, *looks)))) != "ok":
            raise RuntimeError("the page is not there")
        if appwindow.start_size(self.data_dir) != size:         # signed in or out since
            place = self.bridge._placer(*appwindow.start_size(self.data_dir))
            place(*place.start[2:])
        if mode == "mini":
            self.become_the_bar()
        hwnd, tries = window.native.Handle.ToInt64(), 0
        while not win32gui.IsWindowVisible(hwnd):               # `limit` ends a window that never shows
            if tries % 50 == 0:
                self.on_form(self.reveal)
            tries += 1
            time.sleep(.01)
        limit.cancel()
        win32event.SetEvent(self.signal.shown)
        WindowModes(self.data_dir).listen(window)
        appwindow.watch_for_hangs(self.data_dir)

    def awake(self, form, color: str) -> None:
        if color:
            from System.Drawing import ColorTranslator
            form.BackColor = form.browser.webview.DefaultBackgroundColor = ColorTranslator.FromHtml(color)
        self.memory(form, "Normal")

    def become_the_bar(self) -> None:
        """Quick search: show the window when it has become the small bar, never the whole window first. The sign-in page
        and the PIN lock need the whole window; the bar follows after them."""
        window, until = self.bridge._window, time.monotonic() + 1.5
        window.run_js('deskMode("mini")')
        while self.bridge._mini.saved is None and time.monotonic() < until:
            if window.run_js("String(document.body.matches('.auth,.locked,.prewel,.welrun'))") == "true":
                return
            time.sleep(.01)

    @staticmethod
    def reveal(form) -> None:
        import win32gui
        hwnd = form.Handle.ToInt64()
        win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x40000) & ~0x08000080)
        form.Show()
        form.Activate()
        form.browser.webview.Focus()
