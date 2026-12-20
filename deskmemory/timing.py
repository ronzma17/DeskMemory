"""Small timing hints for the existing, opt-in desktop recorder.

No hooks or extra background loop. The recorder polls on its normal one-second
tick and must apply the full capture and privacy checks to each due sample.
Only deadlines and a recent-activity flag survive a tick. No key, pointer
position, event type, OCR text, window name or pixels are retained.
"""
from __future__ import annotations

from ctypes import Structure, byref, c_uint32, sizeof
import math
import re
import sys


class _LastInput(Structure):
    _fields_ = [("cbSize", c_uint32), ("dwTime", c_uint32)]


def _idle_seconds() -> float | None:
    """Read an aggregate session timer. Missing OS support is nonfatal."""
    if sys.platform == "win32":
        from ctypes import windll
        info = _LastInput(sizeof(_LastInput), 0)
        if windll.user32.GetLastInputInfo(byref(info)):
            # Both values are modulo 2**32 milliseconds. GetTickCount can
            # also cross the signed boundary with ctypes' default restype.
            return ((windll.kernel32.GetTickCount() - info.dwTime) & 0xffffffff) / 1000
    elif sys.platform == "darwin":
        import Quartz
        return Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType)
    return None


_LOADING = re.compile(
    r"\s*(?:(?:loading|please wait|fetching|refreshing)(?:\s+(?:page|data|results|messages))?"
    r"|(?:正在)?(?:加[载載]|[载載]入|[读讀]取|刷新)(?:中)?|[请請]稍候)[\s.…。·]*", re.I)


class SmartTiming:
    """Shift a scheduled capture toward the end of activity on an idle PC.

    Use monotonic seconds. A changed application always gets its first look.
    A title change or a short loading indicator arms one settling probe. Long
    bursts still get a periodic sample, even on a broken or noisy idle timer.
    """

    QUIET = .8
    SETTLE = 1.5
    MAX_DELAY = 2.

    def __init__(self, idle=None):
        self._idle = idle if idle is not None else _idle_seconds
        self.reset()

    def reset(self):
        self._was_active = False
        self._follow = None
        self._next_early = self._next_loading = float("-inf")

    def observe(self, now: float, text: str):
        """Recognize only short, standalone progress labels after privacy filtering."""
        if (now >= self._next_loading and text and len(text) <= 128 and text.strip()
                and all(_LOADING.fullmatch(line) for line in text.splitlines() if line.strip())):
            self._follow = now + self.SETTLE
            self._next_loading = now + 15.

    def due(self, now: float, last_grab: float, every: float, *,
            switched: bool = False, changed: bool = False, new_app: bool = False) -> bool:
        elapsed = now - last_grab
        if elapsed < 0:
            self.reset()
            return True
        # Repeated changes to a page title (progress, unread count, etc.)
        # should not trigger a screenshot of each intermediate title.
        settling = self._follow is not None and now < self._follow
        if changed or switched or new_app:
            self._follow = now + self.SETTLE
            if new_app or (switched and not settling):
                self._was_active = False
                return True
            settling = True

        # A deadline is independent of timer availability or the number of
        # times the current title churns. Includes first capture and resume.
        if elapsed >= every + self.MAX_DELAY:
            self._was_active = False
            if not settling:
                self._follow = None
            return True

        try:
            idle = self._idle()
            active = idle is not None and math.isfinite(idle) and 0 <= idle < self.QUIET
            # A brief input may begin and end within one polling interval.
            # Check its age without retaining the event or its timestamp.
            if idle is not None and self.QUIET <= idle < self.QUIET + 1 and elapsed > idle + .1:
                self._was_active = True
        except Exception:
            # Sensor failures must never interrupt normal recording.
            active = False
        if active:
            self._was_active = True
        if active or settling:
            return False

        early = elapsed >= 2. and (self._follow is not None
                                   or (self._was_active and now >= self._next_early))
        if elapsed < every and not early:
            return False
        if elapsed < every:
            # A pointer that moves for one second then rests for another
            # shouldn't double capture work. Allow at most one input-triggered
            # early probe per two ordinary intervals. Window/load probes are
            # independently bounded by their own triggers.
            self._next_early = now + 2 * every
        self._follow = None
        self._was_active = False
        return True
