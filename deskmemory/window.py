"""Which app / window is in front right now (Windows only)."""
from __future__ import annotations

# 12-14: Chrome shows "Incognito" in a private window's title only on its new tab page:
# once you open a site there, the title is just the site's. A window never changes between
# private and normal, so once we have seen it as private, its window id (hwnd) is remembered
# for as long as it is open, and every title it shows gets this tag. privacy.skip_reason and
# privacy_mask then treat it as a private window, whatever the page.
PRIVATE_TAG = " [Incognito]"
_private: dict[tuple[int, int], bool] = {}         # (hwnd, pid) -> seen as private


def tag_private(hwnd: int, pid: int, title: str) -> str:
    from .privacy import PRIVATE_WINDOW_MARKERS
    key = (int(hwnd or 0), int(pid or 0))
    low = (title or "").lower()
    if any(m.lower() in low for m in PRIVATE_WINDOW_MARKERS):
        if key not in _private:
            if len(_private) > 500:                # closed windows: forget the oldest
                for k in list(_private)[:250]:
                    del _private[k]
            _private[key] = True
        return title
    return title + PRIVATE_TAG if key in _private else title


def active_window() -> tuple[str, str]:
    """Return (process_name, window_title). Empty strings if unknown."""
    import sys
    if sys.platform == "darwin":                    # 12-13: the Mac
        try:
            from .mac_native import active_window as mac
            import objc
            with objc.autorelease_pool():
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
    return app, tag_private(hwnd, pid, title)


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
        # A missing window list cannot be treated as a desktop with no exclusions.
        from .mac_native import visible_windows as mac
        import objc
        with objc.autorelease_pool():
            return mac()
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
        found.append((names[pid], tag_private(hwnd, pid, win32gui.GetWindowText(hwnd)), (l, t, r, b), hwnd))
        return True  # keep going

    win32gui.EnumWindows(callback, None)
    return found
