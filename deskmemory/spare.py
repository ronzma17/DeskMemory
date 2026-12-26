"""The next window, made ahead of time (12-26): a click on the icon shows it in a moment instead of two or three seconds.

Almost all of that time went into starting: a program, pywebview, the browser engine. So once a window was closed, the
tray starts the program of the next one, and that one waits out of sight with an empty page: the server holds the page's
script back (web.page_html), so nothing runs, nothing is asked and nothing of the user's is in it. When it opens, the
page starts like any other, with the language, the theme, the account and the PIN lock of that moment. Each program still
shows one window and ends with it.

A window that doesn't show within a few seconds ends itself, and the tray opens one the ordinary way.

On the Mac the clipboard's panel and the screenshot's program wait the same way, at the other end of a Line.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid

SPARE_ENV = "DESKMEMORY_SPARE_ID"        # how the tray tells the window's program that it has to wait
MODES = ("full", "mini", "phone")
LATEST = 4.0                             # seconds from the click until it has to be on the screen
GETTING_READY = 30                       # ...and until a new one has its page. Then it isn't coming


class Signal:
    """Windows: private events for this one window, like the clipboard's (clip_window.PanelSignal). No links or keys here."""

    def __init__(self, name: str) -> None:
        import win32event
        self.events = {what: win32event.CreateEvent(None, True, False, f"{name}.{what}") for what in (*MODES, "ready", "shown")}

    @classmethod
    def start(cls, run) -> tuple[Signal, subprocess.Popen]:
        """The tray's end, and the program that has the other one. `run(name, **more)` starts it; `more` is for Popen."""
        name = "Local\\DeskMemory.Window." + uuid.uuid4().hex
        # Windows shows a busy mouse pointer while a program starts. Nobody clicked for this one: STARTF_FORCEOFFFEEDBACK
        return cls(name), run(name, startupinfo=subprocess.STARTUPINFO(dwFlags=0x80))

    def tell(self, what: str) -> None:
        import win32event
        win32event.SetEvent(self.events[what])

    def told(self, what: str, seconds: float = 0) -> bool:
        import win32event
        return win32event.WaitForSingleObject(self.events[what], round(seconds * 1000)) == win32event.WAIT_OBJECT_0

    def click(self) -> str:
        """The window's end: wait until it has to open. How, or "" when the tray is gone."""
        import win32api
        import win32event
        tray = win32api.OpenProcess(0x00100000, False, os.getppid())            # SYNCHRONIZE
        got = win32event.WaitForMultipleObjects([tray, *(self.events[mode] for mode in MODES)], False, win32event.INFINITE)
        return ("", *MODES)[got - win32event.WAIT_OBJECT_0]


class Line:
    """Mac: a private pair of sockets, one end for each of the two programs. When one has ended, the other one hears it."""

    def __init__(self, end: socket.socket | str) -> None:
        self.end = end if isinstance(end, socket.socket) else socket.socket(fileno=int(end))
        self.rest, self.heard = b"", set()

    @classmethod
    def start(cls, run) -> tuple[Line, subprocess.Popen]:
        """The tray's end, and the program that has the other one. `run(name, **more)` starts it; `more` is for Popen."""
        ours, theirs = socket.socketpair()
        with theirs:
            return cls(ours), run(str(theirs.fileno()), pass_fds=[theirs.fileno()])

    def tell(self, what: str) -> None:
        try:
            self.end.sendall(what.encode() + b"\n")
        except OSError:
            pass                         # it has ended. Who waits for its answer hears that

    def hear(self, seconds: float | None = None) -> str | None:
        """What the other one says next. "": it has ended. None: nothing in that time."""
        while b"\n" not in self.rest:
            self.end.settimeout(seconds)
            try:
                more = self.end.recv(256)
            except (TimeoutError, BlockingIOError):
                return None
            except OSError:
                return ""
            if not more:
                return ""
            self.rest += more
        what, _, self.rest = self.rest.partition(b"\n")
        return what.decode()

    def told(self, what: str, seconds: float = 0) -> bool:
        until = time.monotonic() + seconds
        while what not in self.heard:
            said = self.hear(max(0, until - time.monotonic()))
            if not said:
                return False
            self.heard.add(said)
        return True

    def click(self) -> str:
        """The window's end: wait until it has to open. How, or "" when the tray is gone."""
        while (said := self.hear()) and said not in MODES:
            pass
        return said


class Spare:
    """The tray's end. `run(name)` starts the window's program."""

    def __init__(self, run) -> None:
        self.signal, self.proc = (Signal if sys.platform == "win32" else Line).start(run)

    def waits(self) -> bool:
        return self.proc.poll() is None

    def open(self, mode: str) -> subprocess.Popen:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(self.proc.pid)     # the click was the tray's: pass on its right to the front
        self.signal.tell(mode if mode in MODES else "mini")
        return self.proc

    def came(self) -> bool:
        """Wait until it is on the screen. False: its program ended before, or it takes too long. A click can also come
        while it is still getting ready, and on a slow computer that alone may take a while."""
        told, latest = self.signal.told, time.monotonic() + GETTING_READY
        ready, until = told("ready"), time.monotonic() + LATEST * 1.25
        while self.waits() and not told("shown", .1):
            if not ready:
                ready, until = told("ready"), min(time.monotonic(), latest) + LATEST * 1.25
            if time.monotonic() > until:
                break
        return told("shown")


class Waiting:
    """The other end, in the window's own program. Whatever goes wrong here ends it: the tray has another way."""

    def __init__(self, name: str, bridge, url: str, data_dir) -> None:
        from . import appwindow
        self.signal = (Signal if sys.platform == "win32" else Line)(name)
        self.bridge, self.url, self.data_dir = bridge, url, data_dir
        self.resting = True
        self.made_for = appwindow.start_size(data_dir), appwindow.screens_line(), appwindow.page_color(data_dir)

    def attach(self) -> None:
        self.stay_behind()
        self.bridge._window.events.before_show += self.hide
        threading.Thread(target=self.run, name="spare", daemon=True).start()

    def run(self) -> None:
        from .appwindow import end_now
        try:
            if not self.bridge._window.events.loaded.wait(GETTING_READY):
                raise TimeoutError("the page did not load")
            self.rest()
            self.signal.tell("ready")
            mode = self.signal.click()
            if mode:
                self.open(mode)
                return
        except Exception as e:
            print(f"[window] made ahead of time: {type(e).__name__}: {e}")
        end_now()

    def open(self, mode: str) -> None:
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
        self.wake(now if now != color else "")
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
        self.show()
        limit.cancel()
        self.signal.tell("shown")
        WindowModes(self.data_dir).listen(window)
        if sys.platform == "win32":
            appwindow.watch_for_hangs(self.data_dir)

    def become_the_bar(self) -> None:
        """Quick search: show the window when it has become the small bar, never the whole window first. The sign-in page
        and the PIN lock need the whole window; the bar follows after them."""
        window, until = self.bridge._window, time.monotonic() + 1.5
        window.run_js('deskMode("mini")')
        while self.bridge._mini.saved is None and time.monotonic() < until:
            if window.run_js("String(document.body.matches('.auth,.locked,.prewel,.welrun'))") == "true":
                return
            time.sleep(.01)

    # ---- what Windows needs ------------------------------------------------------------------
    def stay_behind(self) -> None:
        """Temporary, on this branch only: which way keeps the keyboard with the program in front?"""
        import ctypes
        from ctypes import wintypes
        import win32gui
        from webview.platforms.winforms import BrowserView
        way = os.environ.get("DM_CI_WAY", "style")
        build = BrowserView.BrowserForm.__init__
        u, began = ctypes.WinDLL("user32"), time.perf_counter()
        note = self.note = lambda what, form: print(f"[ci] {way} {what}: {(time.perf_counter() - began) * 1000:.0f} ms, in front: "
                                                    f"{win32gui.GetForegroundWindow() == form.Handle.ToInt64()}", flush=True)
        long = ctypes.c_ssize_t
        u.SetWindowLongPtrW.argtypes, u.SetWindowLongPtrW.restype = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p], ctypes.c_void_p
        u.CallWindowProcW.argtypes, u.CallWindowProcW.restype = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], long

        class WINDOWPOS(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int), ("y", ctypes.c_int),
                        ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]

        @ctypes.WINFUNCTYPE(long, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        def proc(hwnd, msg, w, l):
            if msg == 0x46 and self.resting:                   # WM_WINDOWPOSCHANGING, SWP_NOACTIVATE
                ctypes.cast(l, ctypes.POINTER(WINDOWPOS)).contents.flags |= 0x10
            return u.CallWindowProcW(self.old, hwnd, msg, w, l)
        self.proc = proc

        def made(form, _) -> None:
            hwnd = form.Handle.ToInt64()
            if way in ("style", "both"):
                win32gui.SetWindowLong(hwnd, -20, win32gui.GetWindowLong(hwnd, -20) | 0x08000000)
            if way in ("pos", "both"):
                self.old = u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(proc, ctypes.c_void_p))
            note("made", form)

        def quietly(form, *args) -> None:
            if way != "none":
                form.HandleCreated += made
            build(form, *args)
            note("built", form)
        BrowserView.BrowserForm.__init__ = quietly

    def hide(self) -> None:
        """pywebview shows a hidden window once, see-through. Not in the taskbar, and without taking the keyboard."""
        import win32gui
        form = self.bridge._window.native
        form.Shown += lambda *_: self.note("shown once", form)
        form.Opacity = 0                  # pywebview does that next, and writes the styles anew: ours have to come after it
        hwnd = form.Handle.ToInt64()
        # with WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, without WS_EX_APPWINDOW
        win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x08000080) & ~0x40000)

    def rest(self) -> None:
        from .appwindow import end_now

        def go(form) -> None:
            memory(form, "Low")
            # the browser engine broke down (a new graphics driver, no memory left): this window is no use any more
            form.browser.webview.CoreWebView2.ProcessFailed += lambda *_: self.resting and end_now()
        self.on_form(go)

    def wake(self, color: str) -> None:
        def go(form) -> None:
            if color:
                from System.Drawing import ColorTranslator
                form.BackColor = form.browser.webview.DefaultBackgroundColor = ColorTranslator.FromHtml(color)
            memory(form, "Normal")
        self.on_form(go)

    def show(self) -> None:
        import win32gui
        hwnd, tries = self.bridge._window.native.Handle.ToInt64(), 0

        def go(form) -> None:
            win32gui.SetWindowLong(hwnd, -20, (win32gui.GetWindowLong(hwnd, -20) | 0x40000) & ~0x08000080)
            form.Show()
            form.Activate()
            form.browser.webview.Focus()
        while not win32gui.IsWindowVisible(hwnd):               # open() ends a window that never shows
            if tries % 50 == 0:
                self.on_form(go)
            tries += 1
            time.sleep(.01)

    def on_form(self, work) -> None:
        """work(form) on the window's own thread. Later: nobody waits for it here."""
        def go() -> None:
            try:
                work(self.bridge._window.native)
            except Exception as e:
                print(f"[window] made ahead of time: {type(e).__name__}: {e}")
        self.bridge._on_ui_thread(go)


def memory(form, level: str) -> None:
    from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level
    form.browser.webview.CoreWebView2.MemoryUsageTargetLevel = getattr(Level, level)


class WaitingOnMac(Waiting):
    """pywebview doesn't show a hidden window here, but its program would come to the front: see mac_native.wait_quietly.
    The page tells its colours itself (Bridge.title_colour), and WebKit saves memory for hidden pages without being asked."""

    def stay_behind(self) -> None:
        pass

    def hide(self) -> None:
        pass

    def rest(self) -> None:
        pass

    def wake(self, color: str) -> None:
        pass

    def show(self) -> None:
        from .mac_native import _on_main, come_forward, ns_window
        shown = threading.Event()

        def go() -> None:
            come_forward(ns_window(self.bridge._window))
            shown.set()
        _on_main(go)
        shown.wait()                                            # open() ends a window that never shows
