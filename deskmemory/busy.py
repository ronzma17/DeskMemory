"""Stay out of the way of games and calls (12-10).

The cloud backup uploads a few hundred MB. Uploading at full speed fills the line, and an
online game's ping or a video call stutters. So a backup:
  * waits while something is full screen in front (most games, a video, a presentation),
    or while the microphone is in use (a call, in any app or browser);
  * sends at most about half of what the line can carry (see drive.upload);
  * packs and sends at Windows' background priority (CPU, disk and memory).

Full-screen detection also runs on macOS. Microphone and priority controls are Windows-only.
"""
from __future__ import annotations

import sys
import time

IS_WIN = sys.platform == "win32"
MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def fullscreen_in_front() -> bool:
    """The window in front covers its whole monitor (and isn't the desktop itself)."""
    if sys.platform == "darwin":
        try:
            from .mac_native import fullscreen
            return fullscreen()
        except Exception:
            return False
    if not IS_WIN:
        return False
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if not hwnd or hwnd in (u.GetShellWindow(), u.GetDesktopWindow()):
        return False
    cls = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(hwnd, cls, 64)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    r = wintypes.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    mon = u.MonitorFromWindow(hwnd, 2)            # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO(); mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not mon or not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    return r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom


def mic_in_use() -> bool:
    """Some app is using the microphone right now: Windows keeps, per app, when it last
    started and stopped using it (Settings > Privacy > Microphone); stop = 0 means now."""
    if not IS_WIN:
        return False
    import winreg
    try:
        import psutil
        running = {(pr.info["name"] or "").lower() for pr in psutil.process_iter(["name"])}
    except Exception:
        running = None

    def scan(path: str) -> bool:
        try:
            root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return False
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    return False
                i += 1
                if sub == "NonPackaged":
                    if scan(path + "\\NonPackaged"):
                        return True
                    continue
                # "C:#Program Files#Zoom#bin#Zoom.exe": an app that crashed mid-call stays
                # "in use"; only believe it while that program is still running
                if running is not None and sub.lower().endswith(".exe") and sub.split("#")[-1].lower() not in running:
                    continue
                try:
                    with winreg.OpenKey(root, sub) as k:
                        start = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(k, "LastUsedTimeStop")[0]
                except OSError:
                    continue
                if start and not stop:
                    return True

    return scan(MIC_KEY)


def busy() -> str:
    """"game" (full screen in front), "call" (microphone in use) or "" (go ahead)."""
    try:
        if fullscreen_in_front():
            return "game"
        if mic_in_use():
            return "call"
    except Exception:            # never let a check stop a backup for good
        return ""
    return ""


def wait_until_free(should_stop=None, poll: float = 10, on_wait=None, deadline=None) -> None:
    """Block while busy(), and go on within `poll` seconds of the game / call ending (12-10: not
    "try again in a while": that could keep landing in the next game). Waiting costs nothing
    to speak of: a sleeping thread, and a few cheap Windows calls every 10 s.
    on_wait(reason) once when it starts waiting.
    deadline (time.monotonic()), one for all or {"game": t, "call": t}: go ahead anyway after
    it, so an app that crashed while using the microphone (Windows may still say "in use")
    can't hold the backups back for good."""
    told = False
    while True:
        why = busy()
        end = deadline.get(why) if isinstance(deadline, dict) else deadline
        if not why or (should_stop and should_stop()) or (end is not None and time.monotonic() >= end):
            return
        if on_wait and not told:
            on_wait(why)
            told = True
        time.sleep(poll)


class background:
    """with busy.background(): ...  this thread at Windows' background priority (lower CPU,
    disk and memory priority), back to normal after."""

    def __enter__(self):
        self.on = False
        if IS_WIN:
            try:
                import ctypes
                k = ctypes.windll.kernel32
                self.on = bool(k.SetThreadPriority(k.GetCurrentThread(), 0x00010000))   # THREAD_MODE_BACKGROUND_BEGIN
            except Exception:
                self.on = False
        return self

    def __exit__(self, *exc):
        if self.on:
            try:
                import ctypes
                k = ctypes.windll.kernel32
                k.SetThreadPriority(k.GetCurrentThread(), 0x00020000)                   # THREAD_MODE_BACKGROUND_END
            except Exception:
                pass
        return False
