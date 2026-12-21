"""Small timing hints for the existing, opt-in desktop recorder.

No hooks or extra background loop. The recorder polls on its normal one-second
tick and must apply the full capture and privacy checks to each due sample.
Only deadlines and activity flags survive a tick. No key, pointer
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
    DISTINCT_GAP = 2.5  # normally require two quiet polls before a new burst

    def __init__(self, idle=None):
        self._idle = idle if idle is not None else _idle_seconds
        self.reset()

    def reset(self):
        self._was_active = self._distinct = self._defer_load = False
        self._distinct_after = float("-inf")
        self._last_poll = float("inf")
        self._reset_action()
        self._follow = None
        self._next_early = self._next_loading = float("-inf")

    def _reset_action(self):
        self._sustained_at = float("inf")
        self._loaded = self._reviewed = False
        self._recover_at = float("inf")
        self._sustained = False
        self._recent_until = self._review_until = self._action_until = float("-inf")

    def observe(self, now: float, text: str):
        """Recognize only short, standalone progress labels after privacy filtering."""
        if (now >= self._next_loading and text and len(text) <= 128 and text.strip()
                and all(_LOADING.fullmatch(line) for line in text.splitlines() if line.strip())):
            # A window that *also* shows a progress label often needs more
            # time than a simple focus change. Defer the one pending check
            # by one tick only when it will still precede the regular check.
            self._follow = now + self.SETTLE + (1. if self._defer_load else 0.)
            self._next_loading = now + 15.
            self._loaded = True

    def due(self, now: float, last_grab: float, every: float, *,
            switched: bool = False, changed: bool = False, new_app: bool = False) -> bool:
        elapsed = now - last_grab
        if elapsed < 0:
            self.reset()
            return True
        # Repeated changes to a page title (progress, unread count, etc.)
        # should not trigger a screenshot of each intermediate title.
        self._defer_load = False
        settling = self._follow is not None and now < self._follow
        if changed or switched or new_app:
            self._reset_action()
            self._follow = now + self.SETTLE
            if new_app or (switched and not settling):
                self._defer_load = math.ceil(self.SETTLE + 1.) < every
                self._was_active = False
                return True
            settling = True

        # An input 0.9 s ago is new on a one-second poll. Treating that
        # tick as settled can spend the early probe while still typing.
        # Retain the old quiet threshold on startup or faster ticks and
        # never extend it beyond one second after a slow capture.
        quiet = max(self.QUIET, min(1., now - self._last_poll))
        self._last_poll = now

        # A hard deadline applies even if the title keeps changing. On
        # startup/resume don't arm a follow-up from pre-recording activity.
        forced = elapsed >= every + self.MAX_DELAY
        try:
            idle = None if forced and not self._was_active else self._idle()
            active = idle is not None and math.isfinite(idle) and 0 <= idle < quiet
            # A brief input may begin and end within one polling interval.
            # Check its age without retaining the event or its timestamp.
            brief = (idle is not None and quiet <= idle < self.QUIET + 1
                     and elapsed > idle + .1)
        except Exception:
            # Sensor failures must never interrupt normal recording.
            idle = None
            active = brief = False

        # A one-second confirmation may immediately follow a regular
        # sample. Only an armed, distinct transition can sample again on
        # the next tick. Charge the fraction of a regular interval
        # brought forward. A regular due tick needs no early credit.
        refill = 2 * every
        if (active and not self._was_active and self._follow is None
                and self._distinct_after <= now <= self._action_until
                and elapsed >= 1. and now + refill >= self._next_early):
            reviewed = self._reviewed
            self._reset_action()
            self._next_early = max(now, self._next_early) + 2 * max(0., every - elapsed)
            if reviewed:
                self._recover_at = now + refill
            # If input continues on the next poll, this was the start
            # of another edit. Preserve the already established quiet
            # gap so its settled frame can use the remaining allowance.
            return True

        # A just-ended burst also looks "brief" to the next poll. Counting
        # it twice would incorrectly extend the gap between separate bursts.
        if active or (brief and not self._was_active):
            self._recover_at = float("inf")
            if not self._was_active:
                # A settled draft can be on screen for just one tick.
                # Only a prior review hint permits the shorter pause.
                gap = 1. if now <= self._review_until else 0.
                self._distinct = now + gap >= self._distinct_after
            # An unspent hint may outlive a brief scroll. Do not add the
            # intervening quiet time to the length of the new burst.
            if not self._was_active or now >= self._distinct_after:
                self._sustained_at = now + every
                self._sustained = False
            if active and now >= self._sustained_at:
                self._sustained = True
            self._distinct_after = now + self.DISTINCT_GAP
            self._was_active = True

        # A deadline can coincide with the first quiet tick. In that case
        # finish the burst below, just as on any other settled sample.
        if forced and (active or settling):
            # A forced sample during motion is not the settled result.
            # Keep the hint until the user stops, subject to the same budget.
            self._was_active = active
            if not settling:
                self._follow = None
            return True

        if active or settling:
            return False

        # A review and a leading probe can put two checks close together.
        # Keep the first periodic check and defer only the second by one
        # tick after uninterrupted idle. A single direct submit stays on
        # the normal cadence. Input or navigation cancels the deferral.
        if (self._follow is None and every <= elapsed < every + 1.
                and self._recover_at <= now < self._recover_at + self.MAX_DELAY
                and idle is not None and math.isfinite(idle) and idle >= refill):
            self._recover_at = float("inf")
            return False

        if elapsed < every:
            if elapsed < 2.:
                return False
            if self._follow is None:
                # Refill one early probe every two normal intervals. A
                # distinct burst may borrow exactly one more, then repays
                # that time. Alternating motion/rest cannot use the reserve.
                reserve = refill if self._distinct else 0.
                if not self._was_active or now + reserve < self._next_early:
                    return False
                self._next_early = max(now, self._next_early) + refill
        if self._was_active and self._follow is None:
            # A short interaction after a loading screen can be a full
            # edit. Let the first settled burst use this one-shot hint
            # only during the loading cooldown. Still require a separate
            # review before considering a leading sample.
            after_load = (self._loaded and now <= self._next_loading
                          and now >= self._sustained_at - every + 2)
            self._loaded = False
            paired = self._distinct and (
                now <= self._review_until or (self._sustained and now <= self._recent_until)
            )
            if paired:
                self._reviewed = True
                self._action_until = now + every + self.MAX_DELAY
                self._review_until = float("-inf")
            elif self._sustained or after_load:
                # If an uninterrupted edit has continued for two more
                # recharge periods, allow a direct submit without review.
                if now >= self._sustained_at + 2 * refill:
                    self._reviewed = False
                    self._action_until = now + every
                else:
                    self._review_until = now + 2 * refill
            self._recent_until = now + 2 * refill
        self._follow = None
        self._was_active = False
        return True
