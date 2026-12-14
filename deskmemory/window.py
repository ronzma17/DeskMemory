"""Which app / window is in front right now (Windows only)."""
from __future__ import annotations


def active_window() -> tuple[str, str]:
    """Return (process_name, window_title). Empty strings if unknown."""
    import sys
    if sys.platform == "darwin":                    # 12-13: the Mac
        try:
            from .mac_native import active_window as mac
            return mac()
        except Exception:
            return "", ""
    try:
        import psutil
        import win32gui
        import win32process
    except ImportError:  # not on Windows, or pywin32 not installed
        return "", ""

    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:  # e.g. lock screen
        return "", ""
    title = win32gui.GetWindowText(hwnd)
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        app = psutil.Process(pid).name()
    except (psutil.Error, ValueError):
        app = ""
    return app, title


def visible_windows() -> list[tuple[str, str, tuple[int, int, int, int], int]]:
    """All windows you can see, TOP-MOST FIRST: [(process_name, title, (l, t, r, b), hwnd), ...].

    hwnd is Windows' id number for the window; it stays the same until it is closed
    (on a Mac: the window number, and the box is in the screenshot's pixels).

    EnumWindows lists top-level windows in Z-order (what's on top comes first).
    We skip windows that are hidden, minimized, "cloaked" (Windows keeps some
    app windows alive but invisible, e.g. on another virtual desktop), or empty.
    """
    import sys
    if sys.platform == "darwin":
        try:
            from .mac_native import visible_windows as mac
            return mac()
        except Exception:
            return []
    try:
        import ctypes
        import psutil
        import win32gui
        import win32process
    except ImportError:
        return []

    DWMWA_CLOAKED = 14
    dwm = ctypes.windll.dwmapi
    found: list = []
    names: dict[int, str] = {}

    def is_cloaked(hwnd) -> bool:
        value = ctypes.c_int(0)
        dwm.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
        return value.value != 0

    def callback(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd) or is_cloaked(hwnd):
            return True
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if r - l <= 0 or b - t <= 0:
            return True
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid not in names:
            try:
                names[pid] = psutil.Process(pid).name()
            except (psutil.Error, ValueError):
                names[pid] = ""
        found.append((names[pid], win32gui.GetWindowText(hwnd), (l, t, r, b), hwnd))
        return True  # keep going

    win32gui.EnumWindows(callback, None)
    return found
