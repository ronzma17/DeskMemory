"""Which app / window is in front right now (Windows only)."""
from __future__ import annotations


def active_window() -> tuple[str, str]:
    """Return (process_name, window_title). Empty strings if unknown."""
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
