"""One hidden Windows WebView for Alt+Shift+V. Never move an already visible panel."""
from __future__ import annotations

import ctypes
import os
import threading
import time
import uuid

PANEL_ENV = "DESKMEMORY_PANEL_ID"


class _Keyboard(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_uint16), ("scan", ctypes.c_uint16), ("flags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class _InputData(ctypes.Union):
    # INPUT's largest member is MOUSEINPUT (five DWORDs and a pointer).
    class Mouse(ctypes.Structure):
        _fields_ = [("fields", ctypes.c_uint32 * 5), ("extra", ctypes.c_size_t)]
    _fields_ = [("key", _Keyboard), ("mouse", Mouse)]


class _Input(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("data", _InputData)]


def send_paste(user32):
    """Queue Ctrl+V together so a mouse click cannot interleave its keystrokes."""
    chord = ((17, 0), (86, 0), (86, 2), (17, 2))
    if not hasattr(user32, "SendInput"):
        for key, flag in chord:
            user32.keybd_event(key, 0, flag, 0)
        return True
    keys = (_Input * 4)(*(_Input(1, _InputData(key=_Keyboard(k, 0, f))) for k, f in chord))
    count = user32.SendInput(len(keys), keys, ctypes.sizeof(_Input))
    if 0 < count < len(keys):
        # Release only keys that went down. Never retry a rejected paste.
        start = 2 if count == 2 else 3
        user32.SendInput(4 - start, ctypes.byref(keys, start * ctypes.sizeof(_Input)), ctypes.sizeof(_Input))
    return count == len(keys)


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
        self._offer = None

    def wanted(self):
        import win32event as events
        return events.WaitForSingleObject(self.visible, 0) == events.WAIT_OBJECT_0

    def request(self, show):
        import win32event as events
        (events.SetEvent if show else events.ResetEvent)(self.visible)
        events.SetEvent(self.changed)

    def offer_paste(self, row, hwnd, pid):
        """One auto-reset event binds this click to a row and the restored window."""
        import win32event as events
        stamp = str(time.monotonic_ns())
        name = f"{self.name}.paste.{stamp}.{row}.{hwnd}.{pid}"
        self._offer = events.CreateEvent(None, False, True, name)
        return stamp

    def take_paste(self, stamp, row, hwnd, pid):
        import win32event as events
        if not isinstance(stamp, str) or not stamp.isascii() or not stamp.isdigit() or len(stamp) > 20:
            return False
        if not 0 <= time.monotonic_ns() - int(stamp) <= 1_000_000_000:
            return False
        # The renderer never picks an HWND. The tray computes the event name
        # independently from the actual foreground, so a focus change fails closed.
        name = f"{self.name}.paste.{stamp}.{row}.{hwnd}.{pid}"
        try:
            event = events.OpenEvent(0x00100000, False, name)  # SYNCHRONIZE
            return events.WaitForSingleObject(event, 0) == events.WAIT_OBJECT_0
        except Exception:
            return False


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
        self._focus_hook = None
        self._target = None

    def _track_focus(self, form):
        """Remember the external HWND even if the click beats the tray polling loop."""
        from ctypes import wintypes as w
        import win32gui
        import win32process

        def remember(hwnd):
            try:
                pid = win32process.GetWindowThreadProcessId(hwnd)[1] if hwnd else 0
                if pid == os.getpid():
                    return  # The panel itself is never a destination.
                shell = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
                external = pid and win32gui.GetClassName(hwnd) not in shell
                target = (hwnd, pid) if external else None
            except Exception:
                target = None
            if target != self._target:
                self.signal._offer = None
                self._target = target

        if not self._focus_hook:
            if not hasattr(form, "FormClosed"):
                return
            # Out-of-context foreground notifications run on the installing
            # WinForms thread. No keyboard/mouse monitoring or window text.
            u = ctypes.WinDLL("user32")
            callback = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG,
                                          w.LONG, w.DWORD, w.DWORD)

            @callback
            def changed(_hook, _event, hwnd, *_):
                if self.displayed and self.epoch == self.displayed:
                    remember(hwnd)

            u.SetWinEventHook.argtypes = (w.DWORD, w.DWORD, w.HANDLE, callback, w.DWORD, w.DWORD, w.DWORD)
            u.SetWinEventHook.restype = w.HANDLE
            u.UnhookWinEvent.argtypes = (w.HANDLE,)
            self._focus_callback = changed
            # EVENT_SYSTEM_FOREGROUND, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS.
            self._focus_hook = u.SetWinEventHook(3, 3, None, changed, 0, 0, 2)
            if not self._focus_hook:
                return

            def stop(*_):
                u.UnhookWinEvent(self._focus_hook)
                self._focus_hook = None
                self._target = None
            form.FormClosed += stop
        remember(win32gui.GetForegroundWindow())

    def allow_paste(self, row, epoch):
        """Restore focus from the foreground helper, before the request to the tray."""
        import win32gui as gui
        import win32process
        from .appwindow import _user32

        def active():
            return epoch == self.displayed == self.epoch and self.signal.wanted()

        target = self._target
        if not target or not active() or type(row) is not int or row <= 0:
            return False
        hwnd, pid = target
        source = gui.GetForegroundWindow()
        owner = win32process.GetWindowThreadProcessId
        if (not source or owner(source)[1] != os.getpid() or owner(hwnd)[1] != pid
                or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd)):
            return False
        if (not active() or self._target != target or gui.GetForegroundWindow() != source
                or not _user32().SetForegroundWindow(hwnd)):
            return False
        # Activation across input queues is asynchronous. Never chase focus
        # after the user clicks a third window, even within the same app.
        for _ in range(25):
            current = gui.GetForegroundWindow()
            if not active() or self._target != target or current not in (None, 0, source, hwnd):
                return False
            if current == hwnd and owner(hwnd)[1] == pid:
                return self.signal.offer_paste(row, hwnd, pid)
            time.sleep(.01)
        return False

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
                    self._target = None
                    self.signal._offer = None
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
                try:
                    self._track_focus(form)
                except Exception:
                    self._target = None  # Copy still works without the native callback.
                form.Show()
                form.Activate()
                self.displayed = epoch

        # Check again on the UI thread, where WinForms serializes this with hide().
        return active() and _queue_panel_action(self.window, reveal)
