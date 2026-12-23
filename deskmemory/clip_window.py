"""One hidden Windows WebView for Alt+Shift+V. Never move an already visible panel."""
from __future__ import annotations

import os
import threading
import uuid

PANEL_ENV = "DESKMEMORY_PANEL_ID"


def placement(work, anchor, size):
    """Prefer free space beside the active window. A maximized app gets one in-place overlay."""
    left, top, right, bottom = work
    x0, y0, x1, _ = anchor
    w, h = size
    if x1 + 10 + w <= right:
        x = x1 + 10
    elif x0 - 10 - w >= left:
        x = x0 - 10 - w
    else:
        x = right - w - 14
    return max(left, min(x, right - w)), max(top, min(y0, bottom - h))


def position_hidden(hwnd):
    import win32api
    import win32gui as gui
    from .appwindow import set_pos

    if not hwnd or gui.IsWindowVisible(hwnd):
        return
    anchor = gui.GetForegroundWindow()
    if not anchor or anchor == hwnd or gui.IsIconic(anchor):
        return
    monitor = win32api.MonitorFromWindow(anchor, 2)
    work = win32api.GetMonitorInfo(monitor)["Work"]
    box = gui.GetWindowRect(anchor)
    # Crossing a DPI boundary can resize the form. Clamp again only while hidden.
    for _ in range(2):
        l, t, r, b = gui.GetWindowRect(hwnd)
        x, y = placement(work, box, (r - l, b - t))
        if (x, y) == (l, t):
            break
        set_pos(hwnd, x, y, 0, 0, 0x0015)  # NOSIZE | NOZORDER | NOACTIVATE


class PanelSignal:
    """Private per-launch Win32 events. No clipboard data or unlock keys cross here."""

    def __init__(self, name=None):
        import win32event as events
        self.name = name or "Local\\DeskMemory.Clips." + uuid.uuid4().hex
        self.visible = events.CreateEvent(None, True, False, self.name + ".visible")
        self.changed = events.CreateEvent(None, False, False, self.name + ".changed")

    def wanted(self):
        import win32event as events
        return events.WaitForSingleObject(self.visible, 0) == events.WAIT_OBJECT_0

    def request(self, show):
        import win32event as events
        (events.SetEvent if show else events.ResetEvent)(self.visible)
        events.SetEvent(self.changed)


CLIP_APP_ID = "DeskMemory.Clipboard"


def taskbar_button(form, icon):
    """Configure the actual WinForms HWND while hidden, after the prewarm Show/Hide."""
    import win32gui
    hwnd = form.Handle.ToInt64()
    ex = win32gui.GetWindowLong(hwnd, -20)
    win32gui.SetWindowLong(hwnd, -20, (ex | 0x40000) & ~0x08000080)
    # Keep the borderless panel minimizable via the taskbar.
    style = win32gui.GetWindowLong(hwnd, -16)
    win32gui.SetWindowLong(hwnd, -16, style | 0x00020000 | 0x00080000)
    if icon:
        try:
            from System.Drawing import Icon
            form.Icon = Icon(icon)
            form.ShowIcon = True
        except Exception:
            pass  # pywebview also receives the ICO at startup
    try:
        # Set the window identity as well: packaged windows share the same executable.
        from win32com.propsys import propsys, pscon
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        key = pscon.PKEY_AppUserModel_ID
        store.SetValue(key, propsys.PROPVARIANTType(CLIP_APP_ID))
        def clear_identity(*_):
            try:
                store.SetValue(key, propsys.PROPVARIANTType())
            except Exception:
                pass
        form.FormClosed += clear_identity
    except Exception:
        pass  # the helper process already has a distinct AppUserModelID


class PanelController:
    """The helper waits without polling. A late web response cannot reopen a closed panel."""

    def __init__(self, window, signal, hwnd, icon=None):
        self.icon = icon
        self.window, self.signal, self.hwnd = window, signal, hwnd
        self.epoch = 0
        self.displayed = 0
        self._startup_style = None

    def prepare_hidden(self):
        """pywebview does a transparent Show/Hide on start. Don't steal focus or flash a taskbar tile."""
        try:
            import win32gui
            hwnd = self.window.native.Handle.ToInt64()
            style = win32gui.GetWindowLong(hwnd, -20)
            # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, without WS_EX_APPWINDOW.
            win32gui.SetWindowLong(hwnd, -20, (style | 0x08000080) & ~0x40000)
            self._startup_style = style
        except Exception:
            pass

    def start(self):
        threading.Thread(target=self._listen, name="clipboard-show", daemon=True).start()

    def _listen(self):
        import win32api
        import win32event as events
        try:
            parent = win32api.OpenProcess(0x00100000, False, os.getppid())  # SYNCHRONIZE
            if not self.window.events.loaded.wait(15):
                raise TimeoutError("WebView2 did not load")
            timeout = events.INFINITE
            while True:
                event = events.WaitForMultipleObjects([parent, self.signal.changed], False, timeout)
                if event == events.WAIT_TIMEOUT:
                    # One watchdog wake per open. Never reveal stale content on failure.
                    if self.signal.wanted() and self.displayed != self.epoch:
                        raise TimeoutError("clipboard document did not respond")
                    timeout = events.INFINITE
                    continue
                if event != events.WAIT_OBJECT_0 + 1:
                    break
                self.epoch += 1
                on = self.signal.wanted()
                timeout = 10000 if on else events.INFINITE
                if not on:
                    self.window.hide()
                # The document fetches its current rows only when requested.
                self.window.run_js(f"window.clipVisibility({self.epoch}, {int(on)})")
        except Exception as exc:
            print("[clipboard] window unavailable:", type(exc).__name__)
        self.epoch += 1
        self.signal.request(False)
        self.window.destroy()

    def ready(self, epoch):
        from .appwindow import _queue_panel_action

        def active():
            return epoch == self.epoch and epoch != self.displayed and self.signal.wanted()

        def reveal(form):
            if not active():
                return
            if not self.displayed and hasattr(form, "Handle"):
                try:
                    taskbar_button(form, self.icon)
                except Exception:
                    if self._startup_style is not None:
                        import win32gui
                        win32gui.SetWindowLong(form.Handle.ToInt64(), -20, self._startup_style)
                self._startup_style = None
            try:
                position_hidden(self.hwnd())
            except Exception:
                pass  # A disappearing foreground app should not prevent opening.
            if active():
                form.Show()
                form.Activate()
                self.displayed = epoch

        # Check again on the UI thread, where WinForms serializes this with hide().
        return active() and _queue_panel_action(self.window, reveal)
