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
MIN_SIZE = (760, 520)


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
        if self.proc and self.proc.poll() is None:     # still open
            if bring_to_front(self.proc.pid):
                return
        env = dict(os.environ, **{URL_ENV: url})       # not on the command line: other
        repo = Path(__file__).resolve().parent.parent  # programs can read those
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(child_command(), env=env, cwd=repo, creationflags=flags)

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
    path = data_dir / "app.ico"
    if not path.exists():
        try:
            from .tray import make_icon
            data_dir.mkdir(parents=True, exist_ok=True)
            make_icon("recording").save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        except Exception:
            return None
    return str(path)


def run_window(url: str, data_dir: Path) -> int:
    """Show the page in a window and block until it is closed (main thread only)."""
    try:
        import webview
    except ImportError:
        print("pywebview is not installed: opening the web browser instead")
        webbrowser.open(url)
        return 0
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True   # visited sites, Stripe...
    try:
        webview.create_window(TITLE, url, width=SIZE[0], height=SIZE[1], min_size=MIN_SIZE,
                              text_select=True,          # people copy booking numbers
                              background_color="#FFFFFF")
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
