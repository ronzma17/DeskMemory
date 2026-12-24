"""Tray requests reuse the existing DeskMemory window and unlocked page."""
from __future__ import annotations

import sys
import threading

from .instance import mutex_name

_MODES = ("mini", "toggle", "full", "phone")


class WindowModes:
    """The tray and WebView2 run in different processes. Like the tray's show
    event, these work even if the window already has focus or is still loading."""

    def __init__(self, data_dir):
        self.events = {}
        self.path = None
        if sys.platform == "darwin":        # 12-13: no Windows events: a small file in the data folder
            from pathlib import Path
            self.path = Path(data_dir) / "window-mode"
        if sys.platform == "win32":
            import win32event
            for mode in _MODES:
                name = mutex_name(data_dir, "Local\\DeskMemoryMode-" + mode)
                self.events[mode] = win32event.CreateEvent(None, False, False, name)

    def request(self, mode):
        if self.path is not None:
            import time
            try:
                self.path.write_text(f"{mode} {time.time()}", encoding="utf-8")
            except OSError:
                pass
        if self.events:
            import win32event
            win32event.SetEvent(self.events[mode])

    def listen(self, window):
        if self.path is not None:
            return self._listen_file(window)
        if not self.events:
            return
        import win32event
        modes = list(self.events)
        handles = list(self.events.values())

        def run():
            window.events.loaded.wait()
            while True:
                index = win32event.WaitForMultipleObjects(handles, False, win32event.INFINITE)
                mode = modes[index - win32event.WAIT_OBJECT_0]
                try:
                    # run_js executes the literal script. evaluate_js uses eval, blocked by our CSP.
                    window.run_js(f'window.deskMode("{mode}")')
                except Exception as e:
                    print(f"[window] {mode}: {e}", flush=True)

        threading.Thread(target=run, daemon=True, name="window-mode").start()


    def _listen_file(self, window):
        path = self.path
        try:
            seen = path.read_text(encoding="utf-8")
        except OSError:
            seen = ""

        def run():
            nonlocal seen
            window.events.loaded.wait()
            import time
            while True:
                time.sleep(0.2)
                try:
                    now = path.read_text(encoding="utf-8")
                except OSError:
                    continue
                if now == seen:
                    continue
                seen = now
                mode = now.split(" ")[0]
                if mode in _MODES:
                    try:
                        window.restore()        # in front now, but if it was minimized it is still in the Dock
                        window.run_js(f'window.deskMode("{mode}")')
                    except Exception as e:
                        print(f"[window] {mode}: {e}", flush=True)

        threading.Thread(target=run, daemon=True, name="window-mode").start()


def bounds(area, height, scale, anchor=None):
    """All values except the requested height are physical pixels. Keep a bar
    dragged by the user where they left it as results arrive."""
    left, top, right, bottom = area
    width = min(round(680 * scale), right - left)
    h = min(round(max(56, min(height, 700)) * scale), bottom - top)
    x, y = anchor or (left + (right - left - width) // 2, top + (bottom - top) // 5)
    return max(left, min(x, right - width)), max(top, min(y, bottom - h)), width, h


class MiniLayout:
    """Only touched on the WinForms thread. Preserve the complete main-window
    geometry, including its usual minimum size and the pre-maximize position."""

    def __init__(self):
        self.saved = None

    def apply(self, form, height, scale, pointer=False):
        from System.Drawing import Rectangle, Size
        from System.Windows.Forms import Cursor, FormWindowState, Screen

        if not height:
            if self.saved is not None:
                rect, minimum, state, top = self.saved
                form.TopMost = top
                form.MinimumSize = minimum
                form.Bounds = rect
                form.WindowState = state
                self.saved = None
            return

        first = self.saved is None
        if first:
            state = form.WindowState
            if state != FormWindowState.Normal:
                form.WindowState = FormWindowState.Normal
            self.saved = form.Bounds, form.MinimumSize, state, form.TopMost
            # The main window normally can't shrink below 520 logical pixels.
            form.MinimumSize = Size(1, 1)
            form.TopMost = True
        screen = Screen.FromPoint(Cursor.Position) if first and pointer else Screen.FromControl(form)
        a = screen.WorkingArea
        anchor = None if first else (form.Left, form.Top)
        x, y, width, h = bounds((a.Left, a.Top, a.Right, a.Bottom), height, scale, anchor)
        # Include the frame on machines using a system title bar.
        dw, dh = form.Width - form.ClientSize.Width, form.Height - form.ClientSize.Height
        form.Bounds = Rectangle(x, y, min(width + dw, a.Width), min(h + dh, a.Height))
