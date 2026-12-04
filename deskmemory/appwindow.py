"""DeskMemory's own window, instead of a tab in the web browser.

The page is the same one the browser showed (web/index.html, served on 127.0.0.1);
only the frame around it changes: pywebview puts it in a normal Windows window drawn
by WebView2, the Edge engine that ships with Windows 10/11.

Why the window runs in a SEPARATE process:
  pystray (the tray icon) and pywebview (the window) both insist on owning the main
  thread of their process. Two processes = no fight. Bonus: closing the window ends
  that process and gives its ~100 MB back, while the tray keeps recording.

If pywebview or WebView2 is missing, we fall back to the web browser, like before.
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path

TITLE = "DeskMemory"            # selfscreen.py skips windows with this title
URL_ENV = "DESKMEMORY_UI_URL"   # how the tray hands the link to the window process
SIZE = (1200, 820)
LOGIN_SIZE = (460, 780)       # the sign-in window: just the card, nothing around it
MIN_SIZE = (420, 520)
RESIZE_STEPS = 12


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

    def show(self, url: str) -> None:
        if self.proc and self.proc.poll() is None:     # still open (or still starting up:
            bring_to_front(self.proc.pid)              # a window takes ~1 s to appear)
            return                                     # never a second window
        env = dict(os.environ, **{URL_ENV: url})       # not on the command line: other
        if getattr(sys, "frozen", False):              # programs can read those
            folder = Path(sys.executable).parent
        else:
            folder = Path(__file__).resolve().parent.parent   # the repo, for -m deskmemory
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(child_command(), env=env, cwd=folder, creationflags=flags)

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


def bring_to_front(pid: int) -> bool:
    """Find the window of that process and show it (restore it if minimized)."""
    try:
        import win32con
        import win32gui
        import win32process
    except ImportError:
        return False
    found: list[int] = []

    def check(hwnd, _) -> bool:
        if (win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd) == TITLE
                and win32process.GetWindowThreadProcessId(hwnd)[1] == pid):
            found.append(hwnd)
        return True
    win32gui.EnumWindows(check, None)
    if not found:
        return False
    try:
        if win32gui.IsIconic(found[0]):
            win32gui.ShowWindow(found[0], win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(found[0])
    except Exception:          # Windows may refuse focus stealing; it then flashes instead
        pass
    return True


def icon_file(data_dir: Path) -> str | None:
    """The same dot as the tray icon, saved once as .ico for the title bar."""
    path = data_dir / "app-brain.ico"          # new name: older copies held the old dot
    if not path.exists():
        try:
            from .brainicon import save_ico
            data_dir.mkdir(parents=True, exist_ok=True)
            save_ico(path)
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


class Bridge:
    """What the page may ask of its window (pywebview exposes the public methods to the
    page's JavaScript as window.pywebview.api.*). Names with _ are not exposed."""

    def __init__(self, url: str):
        self._url, self._window, self._problems = url, None, None

    def set_mode(self, mode: str) -> None:
        """"login": a small window with only the sign-in card; "app": the full app."""
        w, h = LOGIN_SIZE if mode == "login" else SIZE
        self._resize(w, h)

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

        import webview

        from .brainicon import animations_on
        win = self._window
        if win is None:
            return
        try:
            sc = webview.screens[0]
            w0, h0 = int(win.width or w), int(win.height or h)
            steps = list(range(1, RESIZE_STEPS + 1)) if animations_on() and (w0, h0) != (w, h) else [RESIZE_STEPS]
            for k in steps:
                f = 1 - (1 - k / RESIZE_STEPS) ** 3                # ease-out: fast, then settles
                cw, ch = round(w0 + (w - w0) * f), round(h0 + (h - h0) * f)
                win.resize(cw, ch)
                win.move(max(0, (sc.width - cw) // 2), max(0, (sc.height - ch) // 2))
                if k < RESIZE_STEPS:
                    time.sleep(0.016)                            # ~60 frames a second
        except Exception:
            pass


def start_size(data_dir: Path) -> tuple[int, int]:
    """Signed in (or chose to go without an account): the app. Else the sign-in window."""
    from .ask import RELAY_TOKEN_FILE
    from .privacy import load_settings
    try:
        skip = load_settings(data_dir).skip_login
    except Exception:
        skip = False
    return SIZE if skip or (Path(data_dir) / RELAY_TOKEN_FILE).exists() else LOGIN_SIZE


def run_window(url: str, data_dir: Path) -> int:
    """Show the page in a window and block until it is closed (main thread only)."""
    if not only_window(data_dir):
        return 0
    try:
        import webview
    except ImportError:
        print("pywebview is not installed: opening the web browser instead")
        webbrowser.open(url)
        return 0
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # visited sites, Stripe...
    try:
        bridge = Bridge(url)
        w, h = start_size(data_dir)
        bridge._window = webview.create_window(
            TITLE, url, width=w, height=h, min_size=MIN_SIZE,
            text_select=True,          # people copy booking numbers
            background_color="#F6F3EC", js_api=bridge)
        # private_mode: WebView2 keeps no cache on disk, so decrypted screenshots
        # never end up as plain files in its cache folder.
        webview.start(gui="edgechromium", private_mode=True, icon=icon_file(data_dir))
    except Exception as e:     # e.g. the WebView2 runtime is missing (rare on Windows 10/11)
        print(f"window failed ({e}): opening the web browser instead")
        webbrowser.open(url)
    return 0


def run_app(cfg) -> int:
    """`deskmemory app`: page server + window in this one process, no tray (handy for testing)."""
    from .web import WebUI
    ui = WebUI(cfg).start()
    try:
        return run_window(ui.url, cfg.data_dir)
    finally:
        ui.stop()
