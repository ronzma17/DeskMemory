"""Screens of every shape (12-08): scaling (100% / 125% / 150% / 200%), small laptops,
two monitors with different scaling, monitors plugged in and out.

Two kinds of pixels on Windows:
    real pixels      what the screen has: a 1920 x 1080 panel = 1920 x 1080
    logical pixels   real / scaling: the same panel at 150% "feels like" 1280 x 720
A program that doesn't tell Windows it understands scaling ("DPI aware") is lied to:
it is told the screen is 1280 x 720, and a screenshot of "the whole screen" is only
the top-left 2/3 of it. So the recorder must say it is DPI aware BEFORE it makes any
window (the tray icon is a hidden window too).
"""
from __future__ import annotations


def make_dpi_aware() -> None:
    """Tell Windows: I understand scaling, give me real pixels, per monitor.
    Must run before the first window of the process. Safe to call twice."""
    try:
        import ctypes
        u = ctypes.windll.user32
    except Exception:
        return                                       # not Windows
    try:   # Windows 10 1703+: "per monitor v2", the best kind
        if u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:   # Windows 8.1+: per monitor
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:   # Windows 7: one scaling for all screens
        u.SetProcessDPIAware()
    except Exception:
        pass


def _mac_work_area() -> tuple[int, int]:
    """12-13: the main screen without the menu bar and Dock, in points (what window sizes use)."""
    try:
        import AppKit
        f = AppKit.NSScreen.mainScreen().visibleFrame()
        return int(f.size.width), int(f.size.height)
    except Exception:
        return 0, 0


def logical_work_area() -> tuple[int, int]:
    """The main screen without the taskbar, in LOGICAL pixels (what window sizes use).
    Works whether or not this process is DPI aware: an unaware process is told logical
    sizes and 96 dpi, an aware one real sizes and the real dpi; dividing gives the same."""
    import sys
    if sys.platform == "darwin":
        return _mac_work_area()
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        r = wintypes.RECT()
        u.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0)      # SPI_GETWORKAREA
        try:
            dpi = u.GetDpiForSystem() or 96
        except AttributeError:
            dpi = 96
        s = dpi / 96
        return round((r.right - r.left) / s), round((r.bottom - r.top) / s)
    except Exception:
        return 0, 0


def fit(size: tuple[int, int], area: tuple[int, int], margin: int = 24) -> tuple[int, int]:
    """A window size that fits on the screen, with a little air around it.
    1200 x 820 on a 1280 x 672 work area (1080p laptop at 150%) -> 1200 x 648."""
    w, h = size
    aw, ah = area
    if aw <= 0 or ah <= 0:                           # don't know the screen: keep it
        return w, h
    return min(w, aw - 2 * margin), min(h, ah - margin)


def monitor_for(point: tuple[int, int], monitors: list[dict]) -> int:
    """Which mss screen (1, 2, ...) has this desktop point on it? 1 if none does.
    monitors = mss's list: [0] is all screens together, [1:] one per screen."""
    x, y = point
    for i, m in enumerate(monitors[1:], start=1):
        if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
            return i
    return 1


def front_window_center() -> tuple[int, int] | None:
    """The middle of the window in front, in desktop (real) pixels; None if no window."""
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        return (l + r) // 2, (t + b) // 2
    except Exception:
        return None
