"""DeskMemory's own window, instead of a tab in the web browser.

The page is the same one the browser showed (web/index.html, served on 127.0.0.1);
only the frame around it changes: pywebview puts it in a normal Windows window drawn
by WebView2, the Edge engine that ships with Windows 10/11.

Why the window runs in a SEPARATE process:
  pystray (the tray icon) and pywebview (the window) both insist on owning the main
  thread of their process. Two processes = no fight. Bonus: closing the window ends
  that process and gives its memory back, while the tray keeps recording. The tray
  then gets the next window ready (spare.py), so opening it takes a moment.

If pywebview or WebView2 is missing, we fall back to the web browser, like before.

No Windows title bar (12-08): like Claude or VS Code, the page draws its own top bar
(drag to move, double-click to maximize, its own minimize / maximize / close buttons)
so the window looks like one piece. Windows still does the real work: the page only
asks (Bridge.drag / Bridge.resize), and Windows supplies the native pointer and window coordinates.
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path

from . import busy

TITLE = "DeskMemory"            # selfscreen.py skips windows with this title
URL_ENV = "DESKMEMORY_UI_URL"   # how the tray hands the link to the window process
SIZE = (1200, 820)
LOGIN_SIZE = (460, 720 if sys.platform == "darwin" else 780)       # the sign-in window: just the card, nothing around it
MIN_SIZE = (420, 520)
RESIZE_STEPS = 12
CLOSING_LATEST = 1.0            # seconds a closed window's program may take to save what was typed


def child_command() -> list[str]:
    """How to start the window process: the packaged .exe, or pythonw -m deskmemory."""
    if getattr(sys, "frozen", False):                  # inside the PyInstaller build
        return [sys.executable, "window"]
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")             # no black console window
    return [str(pythonw if pythonw.exists() else exe), "-m", "deskmemory", "window"]


class AppWindow:
    """Used by the tray: one window at most; clicking again brings it to the front."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.spare = self.opened = None                # the next window, waiting (spare.py). The last one that waited

    def show(self, url: str, *, mode: str = "full", panel_signal: str = "") -> bool:
        """Open the window, or bring it to the front. True: one that was ready is coming, and it knows the mode."""
        if self.proc and self.proc.poll() is None and not self._closing():
            return False                               # never a second window
        spare, self.spare = self.spare, None
        if spare and spare.waits():
            self.proc, self.opened = spare.open(mode), spare
            return True
        more = {}
        if panel_signal:
            from .clip_window import PANEL_ENV
            more[PANEL_ENV] = panel_signal
        self.proc = self.start(url, more)
        return False

    @staticmethod
    def start(url: str, more: dict, **options) -> subprocess.Popen:
        """A program for one window. `more`: what else it has to know. `options`: for Popen."""
        env = {**os.environ, URL_ENV: url, **more}     # not on the command line: other
        if getattr(sys, "frozen", False):              # programs can read those
            folder = Path(sys.executable).parent
        else:
            folder = Path(__file__).resolve().parent.parent   # the repo, for -m deskmemory
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with busy.quiet.lifted():
            return subprocess.Popen(child_command(), env=env, cwd=folder, creationflags=flags, **options)

    def prepare(self, url: str) -> None:
        """Get the next window ready. It waits out of sight until show()."""
        from .spare import SPARE_ENV, Spare
        if not (self.spare and self.spare.waits()):
            self.spare = Spare(lambda name, **options: self.start(url, {SPARE_ENV: name}, **options))

    def arrived(self, proc) -> bool:
        """False: that window was ready, but it didn't show. Its program is ended then: open one the ordinary way."""
        if not self.opened or self.opened.proc is not proc or self.opened.came():
            return True
        proc.kill()
        proc.wait()                                    # until then it may still count as the open window (only_window)
        return False

    def _closing(self) -> bool:
        """The program runs: bring its window to the front. There is none when it is still starting (a window takes
        ~1 s to appear), or was closed a moment ago: then wait for the end, and True."""
        import time
        until = time.monotonic() + (CLOSING_LATEST + .5 if sys.platform == "win32" else 0)
        while not bring_to_front(self.proc.pid):
            if time.monotonic() >= until:
                return False
            try:
                self.proc.wait(.03)
                return True
            except subprocess.TimeoutExpired:
                pass
        return False

    def close(self) -> None:
        for proc in (self.proc, self.spare and self.spare.proc):
            if proc and proc.poll() is None:
                proc.terminate()


def bring_to_front(pid: int) -> bool:
    """Find the window of that process and show it (restore it if minimized). False: nothing on the screen."""
    if sys.platform == "darwin":                       # 12-13
        from .mac_native import activate
        return activate(pid)
    hwnd = find_window(pid)
    # Standalone mode also calls this from its hotkey thread. Let go of the GIL
    # while the form processes restore/focus messages (see _user32 below).
    u = _user32() if hwnd else None
    if not hwnd or not u.IsWindowVisible(hwnd):
        return False
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    u.SetForegroundWindow(hwnd)
    return True


def front_stays(on: bool) -> None:
    """Windows lets a program that has just started take the keyboard from the one in front, even for a window that is
    still hidden (12-26). Between front_stays(True) and front_stays(False) no program can, so keep it short. A click or
    the Alt key ends it as well."""
    import ctypes
    if os.environ.get("DM_CI_NOLOCK"):                        # temporary, on this branch only
        return
    # Refused when this program couldn't come to the front anyway, for example while somebody is typing. Just as good
    ctypes.windll.user32.LockSetForegroundWindow(1 if on else 2)         # LSFW_LOCK, LSFW_UNLOCK


def icon_file(data_dir: Path, *, clipboard=False) -> str | None:
    """Keep the clipboard window distinct from the main application in the taskbar."""
    path = data_dir / ("clipboard-tile-v2.ico" if clipboard else "app-icon-tile.ico")
    if not path.exists():
        try:
            from .brainicon import save_clipboard_ico, save_desktop_ico
            data_dir.mkdir(parents=True, exist_ok=True)
            (save_clipboard_ico if clipboard else save_desktop_ico)(path)
        except Exception:
            return None
    return str(path)


_lock: list = []


def only_window(data_dir: Path) -> bool:
    """One DeskMemory window per data folder, however it was started (tray clicks,
    `deskmemory app` twice...). False = one is already open."""
    if sys.platform != "win32":
        return True
    import win32api
    import win32event
    import winerror

    from .instance import mutex_name
    name = mutex_name(data_dir, "Local\\DeskMemoryWindow")
    handle = win32event.CreateMutex(None, False, name)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:   # read it RIGHT away
        win32api.CloseHandle(handle)
        return False
    _lock.append(handle)            # held until this window's process exits
    return True


# Windows messages for "move / resize this window now, following the mouse"
WM_SYSCOMMAND = 0x0112
SC_SIZE, SC_DRAGMOVE = 0xF000, 0xF012          # SC_DRAGMOVE = SC_MOVE | HTCAPTION
# which edge is being dragged (WMSZ_*): the page sends these names
EDGES = {"l": 1, "r": 2, "t": 3, "tl": 4, "tr": 5, "b": 6, "bl": 7, "br": 8}
# the same as "the mouse went down on the title bar / on an edge" (WM_NCLBUTTONDOWN + HT*)
WM_NCLBUTTONDOWN, HTCAPTION = 0x00A1, 2

def _resize_rect(rect, edge, dx, dy, minimum):
    """Clamp the dragged edge, keeping the opposite edge fixed even on a left monitor."""
    left, top, right, bottom = rect
    mw, mh = minimum
    if "l" in edge:
        left = min(left + dx, right - mw)
    if "r" in edge:
        right = max(right + dx, left + mw)
    if "t" in edge:
        top = min(top + dy, bottom - mh)
    if "b" in edge:
        bottom = max(bottom + dy, top + mh)
    return left, top, right - left, bottom - top



# ---- talking to our own window from another thread (12-08 freeze fix) ----------------------
# The page's calls (drag, maximize, frame...) run on pywebview's helper threads, not on the
# window's own thread. Changing a window from another thread makes Windows SEND the window
# a message and wait for the answer. pywin32 (win32gui.*) keeps Python's GIL while it waits;
# if the window's thread needs Python to answer (pywebview handles resizes in Python), the
# two wait for each other forever: the whole app froze, before the page could even draw the
# minimize / maximize / close buttons. ctypes lets go of the GIL during the call, so the
# window's thread can run its Python, answer, and we carry on.

def _user32():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.IsIconic.argtypes = [wintypes.HWND]
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    return u


def set_pos(hwnd: int, x: int, y: int, w: int, h: int, flags: int) -> None:
    """SetWindowPos without holding the GIL (see above)."""
    _user32().SetWindowPos(hwnd, None, int(x), int(y), int(w), int(h), flags)


def window_text(hwnd: int) -> str:
    """GetWindowText without holding the GIL: for one of OUR windows it asks that window."""
    import ctypes
    buf = ctypes.create_unicode_buffer(256)
    _user32().GetWindowTextW(hwnd, buf, 256)
    return buf.value


def find_window(pid: int, title: str = TITLE) -> int:
    """The top-level window of this process with our title (0 = not found)."""
    try:
        import win32gui
        import win32process
    except ImportError:
        return 0
    found: list[int] = []

    def check(hwnd, _) -> bool:
        if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid    # ours first: then the
                and window_text(hwnd) == title):                       # title, GIL-free
            found.append(hwnd)
        return True
    win32gui.EnumWindows(check, None)
    return found[0] if found else 0


def work_area(hwnd: int) -> tuple[int, int, int, int]:
    """The screen the window is on, without the taskbar (left, top, right, bottom)."""
    import win32api
    mon = win32api.MonitorFromWindow(hwnd, 2)          # 2 = the nearest screen
    return tuple(win32api.GetMonitorInfo(mon)["Work"])


class Bridge:
    """What the page may ask of its window (pywebview exposes the public methods to the
    page's JavaScript as window.pywebview.api.*). Names with _ are not exposed."""

    def __init__(self, url: str, frameless: bool = True):
        from .quicksearch import MiniLayout
        self._mini = MiniLayout()
        self._url, self._window, self._problems = url, None, None
        self._frameless, self._hwnd, self._normal = frameless, 0, None   # _normal: size before maximizing

    # ---- our own title bar (12-08) ---------------------------------------------------------
    def frame(self) -> dict:
        """The page asks once: draw your own top bar? (and is the window maximized?)"""
        if self._frameless:
            try:
                self._fix_style()
            except Exception:
                pass
        # always the truth: a window without a frame MUST get the page's buttons, or it
        # could not be closed (moving it needs pywin32; the buttons only need pywebview)
        return {"frameless": self._frameless, "max": self._normal is not None}

    def _hw(self) -> int:
        if not self._hwnd:
            self._hwnd = find_window(os.getpid())
        return self._hwnd

    def _fix_style(self) -> None:
        """A window without a frame still needs: click the taskbar button to minimize it,
        the minimize animation, and rounded corners on Windows 11.
        Done ON the window's own thread (BeginInvoke: we don't wait for it), so no thread
        ever waits for another here. This was the call that froze the app at start-up."""
        hwnd = self._hw()
        if not hwnd:
            return

        def go() -> None:
            try:
                import ctypes
                u = _user32()
                GWL_STYLE, WS_MINIMIZEBOX, WS_SYSMENU = -16, 0x00020000, 0x00080000
                u.SetWindowLongPtrW(hwnd, GWL_STYLE, u.GetWindowLongPtrW(hwnd, GWL_STYLE) | WS_MINIMIZEBOX | WS_SYSMENU)
                pref = ctypes.c_int(2)                 # DWMWCP_ROUND; ignored before Windows 11
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
            except Exception:
                pass
        if not self._on_ui_thread(go):
            go()                                       # no pywebview form: ctypes is GIL-free anyway

    def _on_ui_thread(self, fn) -> bool:
        """Run fn on the window's own thread, without waiting. False = couldn't."""
        form = getattr(self._window, "native", None)
        if form is None:
            return False
        try:
            from System import Func, Type          # pythonnet, which pywebview uses on Windows
            form.BeginInvoke(Func[Type](fn))       # Begin = don't wait
            return True
        except Exception:
            return False

    def drag(self) -> None:
        """Mouse pressed on the top bar: Windows moves the window until it is let go."""
        if sys.platform == "darwin":
            from .mac_native import _on_main, ns_window
            def move():
                import AppKit
                ns = ns_window(self._window)
                event = AppKit.NSApplication.sharedApplication().currentEvent()
                if (ns and event and event.window() == ns and AppKit.NSEvent.pressedMouseButtons() & 1
                        and event.type() in (AppKit.NSEventTypeLeftMouseDown, AppKit.NSEventTypeLeftMouseDragged)):
                    ns.performWindowDragWithEvent_(event)
            _on_main(move)
            return
        hwnd = self._hw()
        if not hwnd:
            return
        import win32api
        import win32gui
        if self._normal is not None and self._mini.saved is None:  # dragging a maximized window:
            x, y = win32api.GetCursorPos()             # shrink back under the mouse first
            l, t, r, _ = win32gui.GetWindowRect(hwnd)
            w, h = self._normal[2] - self._normal[0], self._normal[3] - self._normal[1]
            nx = int(x - w * (x - l) / max(1, r - l))
            set_pos(hwnd, nx, t, w, h, 0x0014)                    # NOZORDER | NOACTIVATE
            self._normal = None
            self._tell_page()
        if not self._press(hwnd, HTCAPTION):
            win32api.PostMessage(hwnd, WM_SYSCOMMAND, SC_DRAGMOVE, 0)

    def _press(self, hwnd: int, hit: int) -> bool:
        """On the window's own thread: let go of the mouse (the page holds it while the
        button is down) and tell Windows the button went down on the title bar / an edge.
        Windows then moves / resizes until the button comes up, like any window.
        (12-08 fix: from another thread the page kept the mouse, so nothing moved.)"""
        def go():
            import win32api
            user32 = _user32()
            # WM_NCLBUTTONDOWN takes the pointer in screen coordinates. Each
            # half is a signed 16-bit value, including on monitors left of us.
            x, y = win32api.GetCursorPos()
            point = (x & 0xffff) | ((y & 0xffff) << 16)
            user32.ReleaseCapture()
            user32.SendMessageW(hwnd, WM_NCLBUTTONDOWN, hit, point)
        return self._on_ui_thread(go)

    def resize(self, edge: str) -> None:
        """Mouse pressed on an edge or corner: Windows resizes until it is let go."""
        hwnd, code = self._hw(), EDGES.get(edge)
        if not hwnd or not code or self._normal is not None or self._mini.saved is not None:
            return
        import win32api
        if not self._frameless or self._window is None:
            win32api.PostMessage(hwnd, WM_SYSCOMMAND, SC_SIZE + code, 0)
            return
        self._resize_drag(hwnd, edge, MIN_SIZE)

    def _resize_drag(self, hwnd, edge, limits, *, remember=False):
        import win32api
        # A borderless WinForms window can ignore HTLEFT etc. Track the physical
        # pointer on this bridge worker, never the UI thread. Return the final logical size only after a drag.
        import time
        import win32gui
        from ctypes import c_void_p
        user = _user32()
        x, y = win32api.GetCursorPos()
        rect = win32gui.GetWindowRect(hwnd)
        dpi = user.GetDpiForWindow(c_void_p(hwnd)) or 96
        left, top, right, bottom = work_area(hwnd)
        minimum = (min(right - left, round(limits[0] * dpi / 96)),
                   min(bottom - top, round(limits[1] * dpi / 96)))
        button = 2 if user.GetSystemMetrics(23) else 1  # SM_SWAPBUTTON
        changed = False
        previous = (x, y)
        while (user.GetAsyncKeyState(button) & 0x8000 and win32gui.IsWindow(hwnd)
               and self._normal is None and self._mini.saved is None):
            pos = win32api.GetCursorPos()
            if pos != previous:
                bounds = _resize_rect(rect, edge, pos[0] - x, pos[1] - y, minimum)
                set_pos(hwnd, *bounds, 0x0014)  # NOZORDER | NOACTIVATE
                changed = True
                previous = pos
            time.sleep(0.012)
        if remember and changed and win32gui.IsWindow(hwnd) and not user.IsIconic(c_void_p(hwnd)):
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            return round((r - l) * 96 / dpi), round((b - t) * 96 / dpi)

    def minimize(self) -> None:
        if self._window is not None:
            self._window.minimize()

    def toggle_max(self) -> bool:
        """Fill the screen but not the taskbar (a frameless window's own maximize would
        cover the taskbar); again = back to the size it had."""
        hwnd = self._hw()
        if not hwnd:
            return False
        import win32gui
        if self._normal is None:
            self._normal = win32gui.GetWindowRect(hwnd)
            l, t, r, b = work_area(hwnd)
        else:
            l, t, r, b = self._normal
            self._normal = None
        set_pos(hwnd, l, t, r - l, b - t, 0x0004)                    # NOZORDER
        return self._normal is not None

    def close(self) -> None:
        """Same as the old X: the window goes away, the tray keeps recording."""
        if self._window is not None:
            self._window.destroy()

    def _tell_page(self) -> None:
        try:
            self._window.evaluate_js(f"window.onWinMax && onWinMax({str(self._normal is not None).lower()})")
        except Exception:
            pass

    def compact(self, height: int, scale: float, pointer: bool = False) -> bool:
        """12-11: resize THIS form. A zero height restores the full window."""
        if sys.platform == "darwin":                   # 12-13: points already, no scale
            return self._mac_compact(height)

        def apply():
            try:
                self._mini.apply(self._window.native, height, scale, pointer)
            except Exception as e:
                print(f"[window] mini layout: {e}", flush=True)
                if height and self._mini.saved is not None:
                    try:
                        self._mini.apply(ns_window(self._window), 0)
                    except Exception:
                        pass
                try:
                    self._mini.apply(self._window.native, 0, 1)
                finally:
                    # run_js must not block the WebView2 thread that executes the script.
                    import threading
                    threading.Thread(target=self._window.run_js, args=("window.miniFailed()",),
                                     daemon=True).start()
        return self._on_ui_thread(apply)

    def _mac_compact(self, height: int) -> bool:
        import threading

        from .mac_native import MacMini, _on_main, ns_window
        if not isinstance(self._mini, MacMini):
            self._mini = MacMini()

        def apply():
            try:
                self._mini.apply(ns_window(self._window), height)
            except Exception as e:
                print(f"[window] mini layout: {e}", flush=True)
                threading.Thread(target=self._window.run_js, args=("window.miniFailed()",),
                                 daemon=True).start()
        _on_main(apply)
        return True

    def title_colour(self, hex_bg: str) -> None:
        """12-13 (Mac): the page changed light / dark; the see-through title bar follows."""
        if sys.platform == "darwin" and self._window is not None and str(hex_bg).startswith("#"):
            from .mac_native import set_title_colour
            set_title_colour(self._window, str(hex_bg)[:7], self._mini)

    def set_mode(self, mode: str) -> None:
        """"login": a small window with only the sign-in card; "app": the full app."""
        w, h = LOGIN_SIZE if mode == "login" else SIZE
        self._normal = None                            # not maximized any more
        self._resize(w, h)

    # ---- choosing files for the privacy lists (12-09): a real Windows dialog, not a typed path ----
    def _dialog(self, kind, **kw):
        import webview
        fd = getattr(webview, "FileDialog", None)
        mode = getattr(fd, kind) if fd else getattr(webview, {"OPEN": "OPEN_DIALOG", "FOLDER": "FOLDER_DIALOG"}[kind])
        win = self._window or (webview.windows[0] if webview.windows else None)
        if win is None:
            return []
        r = win.create_file_dialog(mode, **kw)
        return list(r) if r else []

    def pick_programs(self) -> list:
        """Programs or their shortcuts (the Start menu is full of them: no need to know .exe)."""
        if sys.platform == "darwin":                   # 12-13: apps in /Applications
            return self._dialog("OPEN", allow_multiple=True, directory="/Applications",
                                file_types=("Applications (*.app)",))
        start = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs")
        return self._dialog("OPEN", allow_multiple=True, directory=start if os.path.isdir(start) else "",
                            file_types=("Programs and shortcuts (*.exe;*.lnk)", "All files (*.*)"))

    def pick_folder(self) -> list:
        return self._dialog("FOLDER")

    def pick_backup(self) -> list:
        """A DeskMemory backup file (12-09: Settings > Backup & restore)."""
        return self._dialog("OPEN", allow_multiple=False,
                            file_types=("DeskMemory backups (*.smbak)", "All files (*.*)"))

    def show_problems(self) -> None:
        """Admins only (the page checks): problems in a window of their own, not in the app."""
        import webview
        if self._problems is not None:
            try:
                self._problems.restore()
                self._problems.show()
                return
            except Exception:
                self._problems = None
        sep = "&" if "?" in self._url else "?"
        self._problems = webview.create_window(f"{TITLE} · problems", self._url + sep + "view=problems",
                                               width=640, height=720, text_select=True)
        self._problems.events.closed += lambda: setattr(self, "_problems", None)

    def _resize(self, w: int, h: int) -> None:
        """Grow / shrink the window smoothly (~0.2 s, easing out) and keep it centred.
        In one jump when Windows' animations are off."""
        import time

        from .brainicon import animations_on
        if self._window is None:
            return
        try:
            place = self._placer(w, h)
            w0, h0, w1, h1 = place.start
            if not animations_on() or (w0, h0) == (w1, h1):
                place(w1, h1)
                return
            # Budget includes SetWindowPos + WebView layout. Skip missed frames
            # instead of adding a full sleep after every expensive native resize.
            start = time.perf_counter()
            k = 1
            while k < RESIZE_STEPS:
                f = 1 - (1 - k / RESIZE_STEPS) ** 3
                place(round(w0 + (w1 - w0) * f), round(h0 + (h1 - h0) * f))
                delay = start + k / 60 - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                k = max(k + 1, round((time.perf_counter() - start) * 60) + 1)
            place(w1, h1)
        except Exception:
            pass

    def _placer(self, w: int, h: int):
        """How to put the window at size (cw, ch), centred.

        Windows: everything in REAL screen pixels, in one SetWindowPos call per frame.
        (12-08 fix: at 125% / 150% scaling pywebview's screen size and move() don't use
        the same units, so "the middle" came out near the bottom-right corner.)
        Sizes are asked for at 100% (1200 x 820), so multiply by the screen's scaling,
        and centre on the screen the window is on, above the taskbar.
        Elsewhere (and in tests): pywebview's resize + move."""
        hwnd = 0
        try:
            hwnd = self._hw()
        except Exception:
            pass
        if hwnd:
            import ctypes

            import win32gui
            scale = (ctypes.windll.user32.GetDpiForWindow(hwnd) or 96) / 96
            l, t, r, b = work_area(hwnd)
            x0, y0, x1, y1 = win32gui.GetWindowRect(hwnd)
            from .display import fit
            tw, th = fit((round(w * scale), round(h * scale)), (r - l, b - t), round(24 * scale))

            def place(cw: int, ch: int) -> None:
                set_pos(hwnd, l + (r - l - cw) // 2, t + (b - t - ch) // 2,
                                      cw, ch, 0x0014)            # NOZORDER | NOACTIVATE
            place.start = (x1 - x0, y1 - y0, tw, th)
            return place

        import webview
        win, sc = self._window, webview.screens[0]

        def place(cw: int, ch: int) -> None:
            win.resize(cw, ch)
            win.move(max(0, (sc.width - cw) // 2), max(0, (sc.height - ch) // 2))
        place.start = (int(win.width or w), int(win.height or h), w, h)
        return place


def start_size(data_dir: Path) -> tuple[int, int]:
    """Signed in (or chose to go without an account): the app. Else the sign-in window."""
    from .ask import RELAY_TOKEN_FILE
    from .privacy import load_settings
    try:
        skip = load_settings(data_dir).skip_login
    except Exception:
        skip = False
    return SIZE if skip or (Path(data_dir) / RELAY_TOKEN_FILE).exists() else LOGIN_SIZE


WINDOW_LOG = "window.log"
HANG_SEC = 6          # the window didn't answer Windows for this long = frozen


def log_window(data_dir: Path) -> None:
    from . import sessionlog
    sessionlog.install(data_dir, WINDOW_LOG)


def screens_line() -> str:
    """Every screen: real size, scaling, position. For the log, when a window misbehaves
    on one particular PC (3 screens, a 4K one at 150%, a sideways one...)."""
    try:
        if sys.platform == "darwin":
            from . import mac_native
            return " | ".join(
                f"{w}x{h} pt @{mac_native.display_scale(display):g}x at ({x},{y})"
                for display, (x, y, w, h) in mac_native.screen_map().items()
            )
        import ctypes

        import win32api
        out = []
        for mon, _, rect in win32api.EnumDisplayMonitors():
            x, y = ctypes.c_uint(), ctypes.c_uint()
            ctypes.windll.shcore.GetDpiForMonitor(int(mon), 0, ctypes.byref(x), ctypes.byref(y))
            l, t, r, b = rect
            out.append(f"{r - l}x{b - t}@{round(x.value / 96 * 100)}% at ({l},{t})")
        return " | ".join(out)
    except Exception as e:
        return f"? ({e})"


def our_form(pid: int) -> int:
    """The window's handle, found WITHOUT sending it a message (GetWindowText would wait
    for a frozen window and freeze us too): visible, ours, a WinForms window."""
    import win32gui
    import win32process
    found: list[int] = []

    def check(hwnd, _) -> bool:
        if (win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and win32gui.GetClassName(hwnd).startswith("WindowsForms")):
            found.append(hwnd)
        return True
    win32gui.EnumWindows(check, None)
    return found[0] if found else 0


def watch_for_hangs(data_dir: Path) -> None:
    """A guard thread (12-08: on one PC the window froze at every start-up, with no clue
    why). Every 2 s it asks the window "still there?" (WM_NULL, the message that does
    nothing). No answer for HANG_SEC = frozen: write what every thread was doing at that
    moment to window.log, once. That stack is the clue we were missing."""
    from . import sessionlog
    import time

    def run() -> None:
        try:
            import ctypes
            from ctypes import wintypes
            send = ctypes.windll.user32.SendMessageTimeoutW
            send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                             wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
            started, res = time.monotonic(), ctypes.c_size_t()
            while True:
                # Write only application code locations, never local paths or raw tracebacks.
                sessionlog.arm_traceback(20)
                time.sleep(2)
                hwnd = our_form(os.getpid())
                if not hwnd:
                    if time.monotonic() - started > 60:      # no window after a minute
                        print(f"[window] {time.strftime('%H:%M:%S')} still no window after 60 s")
                        sessionlog.dump_stacks()
                        sessionlog.cancel_traceback()
                        return
                    continue
                # SMTO_ABORTIFHUNG | SMTO_BLOCK: give up at once if Windows already calls it hung
                if not send(hwnd, 0, 0, 0, 0x0002 | 0x0001, HANG_SEC * 1000, ctypes.byref(res)):
                    print(f"[window] {time.strftime('%H:%M:%S')} FROZEN (no answer for {HANG_SEC} s)."
                          f" Screens: {screens_line()}. What each thread was doing:")
                    sessionlog.dump_stacks()
                    sessionlog.cancel_traceback()
                    return                                   # once per run is enough
        except Exception as e:
            print(f"[window] hang guard stopped: {e}")
    import threading
    threading.Thread(target=run, name="hang-guard", daemon=True).start()


LIGHT_BG, DARK_BG = "#F6F3EC", "#15141A"     # the page's own --bg, light and dark (index.html)
SHOW_LATEST = 4.0                             # seconds: show the window even if the page is slow


def windows_dark() -> bool:
    """Is Windows set to dark apps (Settings > Personalization > Colors)? The page follows it."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


def page_color(data_dir: Path | None = None) -> str:
    """The window's colour before the page paints: the page's own background, so the
    first frame already looks like the app (dark mode too, not a beige or white flash).
    Settings > General > Appearance wins; "system" follows Windows."""
    theme = "system"
    if data_dir is not None:
        try:
            from .privacy import load_settings
            theme = load_settings(data_dir).theme
        except Exception:
            pass
    if sys.platform == "darwin":
        from .mac_native import dark_mode
        system_dark = dark_mode()
    else:
        system_dark = windows_dark()
    dark = theme == "dark" or (theme not in ("light", "dark") and system_dark)
    return DARK_BG if dark else LIGHT_BG


def show_when_ready(window) -> None:
    """The white flash (12-08): for about a second after the window appears, WebView2 is
    still starting and paints white, however we colour things. So the window starts
    hidden and is shown when the page has loaded. Every way of opening the app goes
    through here (tray, desktop icon, Start menu, `deskmemory app`), so none flashes.
    If the page is slow (first start after boot), it is shown after SHOW_LATEST anyway:
    never an app that seems not to open."""
    import threading
    shown = threading.Event()

    def show(*_) -> None:
        if shown.is_set():
            return
        shown.set()
        try:
            window.show()
        except Exception as e:
            print(f"[window] could not show: {e}")
    window.events.loaded += show
    t = threading.Timer(SHOW_LATEST, show)
    t.daemon = True                           # a window closed within 4 s doesn't wait for it
    t.start()


def end_when_closed(window) -> None:
    """Windows, 12-25: closing the window takes it off the screen, and ends this program as soon as the page has saved
    what was being typed. pywebview's own way takes two more seconds: it waits for the browser engine, then .NET cleans
    up. For the tray the window was still open that long, and a click on the icon did nothing."""
    import threading
    import time

    def finish() -> None:
        limit = threading.Timer(CLOSING_LATEST, end_now)       # a page that hangs can't answer
        limit.daemon = True
        limit.start()
        try:
            while window.run_js("String(!window.deskSaved || deskSaved())") == "false":
                time.sleep(.01)
        except Exception as e:
            print(f"[window] closing: {type(e).__name__}")
        end_now()

    def closing(form, args) -> None:
        if str(args.CloseReason) == "WindowsShutDown":          # saying no to that would stop the shutdown
            return
        args.Cancel = True
        form.Hide()
        threading.Thread(target=finish, name="window-end", daemon=True).start()

    def attach() -> None:
        window.native.FormClosing += closing
    window.events.before_show += attach


def end_now() -> None:
    """End this program at once. After a window even os._exit takes .NET two seconds."""
    import ctypes
    try:
        sys.stdout.flush()
    except Exception:
        pass
    if sys.platform != "win32":
        os._exit(0)
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)       # -1: this process


def browser_folder(data_dir: Path) -> Path:
    """Where WebView2 keeps its working files: the same folder for every window of this DeskMemory. A new one each time
    was left in the temporary folder whenever a window or the clipboard was still there at Quit (12-25). Not inside the
    data folder: a restore renames that, and WebView2 would be in the way."""
    import tempfile

    from .instance import mutex_name
    return Path(tempfile.gettempdir()) / mutex_name(data_dir, "DeskMemory-webview")


def empty_browser_folder(data_dir: Path) -> None:
    """A clean start for WebView2 whenever DeskMemory starts: a damaged file can't keep the window from opening for good."""
    import shutil
    import threading
    folder = browser_folder(data_dir)
    old = folder.with_name(folder.name + "-old")
    try:
        folder.rename(old)                      # Windows refuses while a window still uses it: then it stays
    except OSError:
        pass
    threading.Thread(target=shutil.rmtree, args=(old, True), name="old-browser-folder", daemon=True).start()


def show_windows(data_dir: Path, icon: str | None) -> None:
    """Windows: run the windows made with webview.create_window, until the last one is closed."""
    import webview
    try:
        # pywebview waits for the browser engine to end and deletes its folder. Other windows are using ours.
        from webview.platforms.edgechromium import EdgeChrome
        EdgeChrome.clear_user_data = lambda self: self.webview.Dispose()
    except ImportError:
        pass
    if os.environ.get("DM_CI_PORT"):                          # temporary, on this branch only: a look inside the pages
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["DM_CI_PORT"])
    # private_mode: WebView2 keeps no cache on disk, so decrypted screenshots
    # never end up as plain files in its folder.
    webview.start(gui="edgechromium", private_mode=True, icon=icon, storage_path=str(browser_folder(data_dir)))


def _queue_panel_action(panel, action):
    """WinForms controls belong to the UI thread. Never block a bridge worker on Invoke."""
    form = getattr(panel, "native", None)
    if form is None or form.IsDisposed or not form.IsHandleCreated:
        return False
    try:
        from System import Action
        def apply():
            if not form.IsDisposed and not form.Disposing:
                action(form)
        form.BeginInvoke(Action(apply))
        return True
    except Exception:
        return False


def run_window(url: str, data_dir: Path) -> int:
    """Show the page in a window and block until it is closed (main thread only)."""
    if "/clipboard?" in url and sys.platform == "darwin":
        from .mac_clipboard import show_panel
        return show_panel(url, data_dir)
    if "/clipboard?" in url and sys.platform == "win32":
        import webview
        from . import clip_size, display
        from .clip_window import PANEL_ENV, PanelController, PanelSignal, position_hidden
        name = os.environ.pop(PANEL_ENV, "")
        signal = PanelSignal(name) if name else None
        if signal and not webview2_version():
            if signal.wanted():
                ask_for_webview2(data_dir)
            return 1
        from .clip_window import taskbar_button, CLIP_APP_ID
        set_app_id(CLIP_APP_ID)
        icon = icon_file(data_dir, clipboard=True)
        (width, height), minimum = clip_size.dimensions(data_dir, display.logical_work_area())
        drag = Bridge(url)

        class Panel:
            def drag(self):
                drag.drag()

            def resize(self, edge):
                if edge not in EDGES:
                    return
                hwnd = drag._hw()
                if hwnd:
                    size = drag._resize_drag(hwnd, edge, minimum, remember=True)
                    if size:
                        clip_size.remember(data_dir, size)

            def allow_paste(self, row=0, epoch=0):
                if signal:
                    try:
                        return controller.allow_paste(row, epoch)
                    except Exception:
                        return False  # The destination may have closed since the click.
                # Standalone panels have no private event channel to the launcher.
                import ctypes
                return bool(ctypes.windll.user32.AllowSetForegroundWindow(os.getppid()))

            def pin(self, on):
                return _queue_panel_action(panel, lambda form: setattr(form, "TopMost", bool(on)))

            def ready(self, epoch=0):
                if signal:
                    return controller.ready(epoch)
                elif not shown.is_set():
                    shown.set()
                    try:
                        position_hidden(drag._hw())
                    except Exception:
                        pass
                    _queue_panel_action(panel, lambda form: taskbar_button(form, icon))
                    panel.show()

            def close(self):
                if signal:
                    signal.request(False)
                    return True
                return _queue_panel_action(panel, lambda form: form.Close())

        import threading
        shown = threading.Event()
        panel = webview.create_window(TITLE, url, js_api=Panel(), width=width, height=height,
                                      min_size=minimum, resizable=True, frameless=True, easy_drag=False,
                                      hidden=True, background_color=page_color(data_dir))
        drag._window = panel  # Release mouse capture on this WinForms UI thread.
        if signal:
            controller = PanelController(panel, signal, drag._hw, icon)
            panel.events.before_show += controller.prepare_hidden
            controller.start()
        show_windows(data_dir, icon)
        return 0
    from .spare import SPARE_ENV, Waiting, WaitingOnMac
    waiting = os.environ.pop(SPARE_ENV, "")            # the next window: not to be seen yet
    if waiting and sys.platform == "darwin":
        from .mac_native import wait_quietly
        wait_quietly()
    no_browser = os.environ.get("DESKMEMORY_BETA_TRAY") == "1" or waiting
    if not waiting and not only_window(data_dir):
        return 0
    log_window(data_dir)
    import time
    print(f"[window] {time.strftime('%Y-%m-%d %H:%M:%S')} {'getting ready' if waiting else 'starting'}. Screens: {screens_line()}")
    try:
        import webview
    except ImportError:
        if no_browser:
            return 1
        print("pywebview is not installed: opening the web browser instead")
        webbrowser.open(url)
        return 0
    if sys.platform == "win32" and not webview2_version():
        # 12-14: without WebView2, pywebview would quietly use the old IE engine and the
        # page looks broken (seen in Windows Sandbox). The browser shows it properly.
        if no_browser:
            return 1
        print("[window] WebView2 is missing: opening the web browser instead")
        webbrowser.open(url)
        ask_for_webview2(data_dir)
        return 0
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # visited sites, Stripe...
    try:
        frameless = sys.platform == "win32" and os.environ.get("DESKMEMORY_FRAME") != "1"
        bridge = Bridge(url, frameless)
        from .display import fit, logical_work_area
        area = logical_work_area()
        w, h = fit(start_size(data_dir), area)     # 12-08: a 1080p laptop at 150% is only 672 tall
        set_app_id()
        bridge._window = webview.create_window(
            TITLE, url + ("&spare=1" if waiting else ""), width=w, height=h, resizable=True,
            min_size=fit(MIN_SIZE, area),
            text_select=True,          # people copy booking numbers
            frameless=frameless, easy_drag=False, shadow=True,   # our own top bar (12-08)
            background_color=page_color(data_dir), js_api=bridge,
            hidden=True)               # shown once the page is there: no white flash (see below)
        if waiting:
            (WaitingOnMac if sys.platform == "darwin" else Waiting)(waiting, bridge, url, data_dir).attach()
        else:
            from .quicksearch import WindowModes
            WindowModes(data_dir).listen(bridge._window)
            show_when_ready(bridge._window)
        if sys.platform == "darwin":
            from .mac_native import style_window
            bg = page_color(data_dir)
            bridge._window.events.shown += lambda *_: style_window(bridge._window, bg)
        if sys.platform == "win32":
            if not waiting:
                watch_for_hangs(data_dir)
            end_when_closed(bridge._window)
        # 12-13: on the Mac pywebview uses the system's WebKit (no gui argument)
        if sys.platform == "darwin":
            webview.start(private_mode=True)
        else:
            show_windows(data_dir, icon_file(data_dir))
        if sys.platform == "win32":
            # The window is closed: end this process now. A page call still waiting on a
            # helper thread must not keep an invisible DeskMemory process alive (12-08).
            end_now()
    except Exception as e:     # e.g. the WebView2 runtime is missing (rare on Windows 10/11)
        if no_browser:
            print("[window] Native window failed:", type(e).__name__)
            return 1
        print(f"window failed ({e}): opening the web browser instead")
        webbrowser.open(url)
    return 0


WEBVIEW2_KEY = r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_DOWNLOAD = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


def webview2_version() -> str:
    """The installed WebView2 runtime's version, "" if there is none (Microsoft's documented
    check: the "pv" value, for all users or for this user only). The installer adds it when
    missing (12-14); this catches the ZIP version and PCs where that didn't work."""
    try:
        import winreg
    except ImportError:
        return ""
    places = ((winreg.HKEY_LOCAL_MACHINE, WEBVIEW2_KEY, winreg.KEY_WOW64_32KEY),
              (winreg.HKEY_CURRENT_USER, WEBVIEW2_KEY, 0))
    for root, key, view in places:
        try:
            with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as k:
                v = str(winreg.QueryValueEx(k, "pv")[0] or "")
        except OSError:
            continue
        if v and v != "0.0.0.0":
            return v
    return ""


WEBVIEW2_TEXT = {
    "en": ("DeskMemory needs Microsoft Edge WebView2 to show its window, so it opened in your "
           "browser for now.\n\nDownload WebView2 from Microsoft now? Then restart DeskMemory."),
    "zh-Hans": "DeskMemory 需要 Microsoft Edge WebView2 才能显示窗口，现在先在浏览器中打开。\n\n"
               "要现在从微软下载 WebView2 吗？装好后重新打开 DeskMemory 即可。",
    "zh-Hant": "DeskMemory 需要 Microsoft Edge WebView2 才能顯示視窗，現在先在瀏覽器中開啟。\n\n"
               "要現在從微軟下載 WebView2 嗎？裝好後重新開啟 DeskMemory 即可。",
}


def ask_for_webview2(data_dir: Path) -> None:
    """A plain Windows message (no page can be shown): Yes opens Microsoft's download."""
    try:
        import ctypes
        from .privacy import load_settings
        text = WEBVIEW2_TEXT.get(load_settings(data_dir).ui_lang, WEBVIEW2_TEXT["en"])
        MB_YESNO, MB_ICONINFORMATION, IDYES = 0x4, 0x40, 6
        if ctypes.windll.user32.MessageBoxW(None, text, "DeskMemory", MB_YESNO | MB_ICONINFORMATION) == IDYES:
            webbrowser.open(WEBVIEW2_DOWNLOAD)
    except Exception as e:
        print(f"[window] WebView2 message failed: {e}")


def set_app_id(app_id: str = "DeskMemory.App") -> None:
    """Our own name in the taskbar, so Windows shows the brain and doesn't group the
    window with other Python programs."""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def desktop_shortcut(data_dir: Path, force: bool = False) -> Path | None:
    """A "DeskMemory" icon (the brain) on the Desktop that starts the app. Made once
    (a marker file remembers), so deleting it is respected; `deskmemory shortcut`
    makes it again. Not needed after the installer exists: it makes its own."""
    if sys.platform != "win32" or os.environ.get("DESKMEMORY_PAIR_TEST") == "1":
        return None
    from .packaged import is_packaged
    if is_packaged():          # Store install: it's in the Start menu; a .lnk into WindowsApps breaks on updates
        return None
    marker = data_dir / "shortcut-made"
    if marker.exists() and not force:
        return None
    try:
        import win32com.client

        from .files import desktop_dir
        desk = desktop_dir()
        if desk is None:
            return None
        link = desk / "DeskMemory.lnk"
        sc = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(link))
        if getattr(sys, "frozen", False):              # the packaged DeskMemory.exe
            sc.TargetPath, sc.Arguments = sys.executable, ""
            sc.WorkingDirectory = str(Path(sys.executable).parent)
            sc.IconLocation = f"{sys.executable},0"
        else:                                          # from the source folder
            exe = Path(sys.executable)
            pythonw = exe.with_name("pythonw.exe")
            sc.TargetPath = str(pythonw if pythonw.exists() else exe)
            sc.Arguments = "-m deskmemory tray"
            sc.WorkingDirectory = str(Path(__file__).resolve().parent.parent)
            icon = icon_file(data_dir)
            if icon:
                sc.IconLocation = f"{icon},0"
        sc.Description = "DeskMemory: your second brain"
        sc.Save()
        marker.write_text(str(link), encoding="utf-8")
        return link
    except Exception:
        return None


def run_app(cfg) -> int:
    """Standalone desktop window with its own shortcut, even without the tray."""
    from .web import WebUI
    import threading
    from . import hotkey
    from .privacy import load_settings
    from .quicksearch import WindowModes
    ui = WebUI(cfg)
    ui.desktop = True
    on_snip = None
    if sys.platform in ("win32","darwin"):
        from .snip import SnipService
        ui.api.snip_service = SnipService(cfg, lambda: load_settings(cfg.data_dir).ui_lang).start()
        on_snip = ui.api.snip_service.trigger
    ui.start()
    modes = WindowModes(cfg.data_dir)
    stop = threading.Event()

    def toggle():
        bring_to_front(os.getpid())
        modes.request("toggle")

    try:
        threading.Thread(target=hotkey.run, args=(lambda: load_settings(cfg.data_dir).shortcuts,
                         None, stop, toggle, on_snip), daemon=True, name="quick-key").start()
        result = run_window(ui.url, cfg.data_dir)
        while ui.api.clips and ui.api.clips.opened():
            stop.wait(.25)
        return result
    finally:
        stop.set()
        ui.stop()
