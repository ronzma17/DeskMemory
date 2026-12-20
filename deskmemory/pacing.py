"""Share an automatic-picture budget across a local day, without a new activity log.

A skipped image still goes through the recorder's ordinary OCR and privacy path.
The only source of bytes already spent is RecentBudget, including after restart.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re

from .keyframes import signal
from .textnorm import normalize

_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")


def _activity(store, today, now):
    """Only active minutes, using the existing timestamp index. One read per day.

    Multiple changes a second in a game should not make its hour more important
    than an hour of document work. Never fetch window names, images or text.
    """
    active = 0
    latest = float("-inf")
    hours = [0] * 24
    previous = set()
    if store is not None:
        try:
            rows = store.conn.execute(
                "SELECT DISTINCT CAST(ts / 60 AS INTEGER) FROM captures "
                "WHERE ts >= ? AND ts < ?", ((today - timedelta(days=7)).timestamp(), now))
            for minute, in rows:
                d = datetime.fromtimestamp(60 * minute)
                if d.date() == today.date():
                    active += 1
                    latest = max(latest, minute)
                else:
                    hours[d.hour] += 1
                    previous.add(d.date())
        except Exception:
            # A missing / busy history must not prevent the recorder saving.
            return 0, float("-inf"), [0] * 24, 0.
    # A handful of captures is not a schedule. Keep a cold-start component
    # even after several days, so a change of routine can still be recorded.
    weight = min(.65, len(previous) * .2, sum(hours) / 600)
    return active, latest, hours, weight


def _events(text):
    """Remember only short-lived, process-local fingerprints of permitted signals."""
    if len(text) > 8192:
        text = text[:4096] + "\n" + text[-4096:]
    lines = text.splitlines()
    if len(lines) > 96:
        lines = lines[:48] + lines[-48:]
    result = set()
    for line in lines:
        token = line.strip().casefold()
        if not token.isascii():
            token = normalize(token)
        kind = signal(token)
        if kind:
            result.add((kind, hash(_CLOCK.sub("", token))))
    return result


class DailyPacer:
    """Recorder-local admission control. All byte counts include block rounding.

    Large bursts can use the initial allowance immediately. Further bytes are
    released with active recording minutes and the user's past week of activity.
    An unused allowance carries forward. All reservations expire by midnight.
    """

    def __init__(self, store=None):
        self.store = store
        self._day = None
        self._pending = None
        self.reset()

    def reset(self):
        """Forget transient hints on pause/exclusion. Do not refill the daily allowance."""
        self.last_paced = False
        self._recent = set()
        if self._pending:
            size, when, _, borrowed = self._pending
            self._pending = size, when, set(), borrowed

    def _fraction(self, local, ts, used, cap):
        if self._day != local.date():
            self._pending = None
            self.reset()
            self._day = local.date()
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
            self._active, self._latest, self._hours, self._weight = _activity(self.store, midnight, ts)
            self._end = (midnight + timedelta(days=1)).timestamp()
            self._last_picture = self._last_event = float("-inf")
            self._latest_ts = ts
            self._earned = 0.
            self._cap = None
        # A clock rewind must not count the same active minute twice.
        if ts < self._latest_ts:
            ts = self._latest_ts
            local = datetime.fromtimestamp(ts)
        self._latest_ts = ts
        minute = int(ts // 60)
        if minute > self._latest:
            self._active += 1
            self._latest = minute
        h = (self._active - 1 + (ts % 60) / 60) / 60
        # 12% immediately and another 70% over eight active hours.
        # Keep making progress on long shifts and leave some for the evening.
        cold = .12 + .70 * min(h / 8, 1) + .12 * min(1, max(0, h - 8) / 17)
        hour = local.hour
        earlier = sum(self._hours[:hour]) + self._hours[hour] * (local.minute + local.second / 60) / 60
        learned = .12 + .78 * earlier / max(1, sum(self._hours))
        fraction = cold * (1 - self._weight) + learned * self._weight
        # A late start or long idle gap must not strand the reserve. Count
        # actual time to next local midnight, including short/long DST days.
        remaining = max(0., min(1., (self._end - ts - 60) / (8 * 3600)))
        self._earned = max(self._earned, 1 - (1 - fraction) * remaining)
        if self._cap != cap:
            # A lower setting or an imported history can put the day's spend
            # well ahead of schedule. Pace the remaining bytes from here.
            self._cap = cap
            self._scale = 1.
            if used / cap > self._earned + .04:
                self._scale = (1 - used / cap) / (1 - self._earned)
        return 1 - (1 - self._earned) * self._scale

    def decide(self, ts: float, used: int, cap: int, cost: int, *,
               text: str = "", motion: bool = False) -> bool:
        """Call once the encoded cost is known, before writing the picture.

        Never advance the saved-event baseline on a failed file or DB write.
        The next measured total confirms the previous decision. Manual images
        and explicitly protected operations do not enter this path.
        """
        self.last_paced = False
        if cost <= 0 or used < 0 or used + cost > cap:
            return False
        earned = self._fraction(datetime.fromtimestamp(ts), ts, used, cap)
        if self._pending:
            size, when, events, borrowed = self._pending
            self._pending = None
            if used >= size:
                self._last_picture = when
                self._recent = events
                if borrowed:
                    self._last_event = when
        events = _events(text or "")
        elapsed = ts - self._last_picture
        if elapsed < 0:  # wall clock moved backwards
            self._last_picture = self._last_event = ts
            self.reset()
            elapsed = 0
        # Leave room for neighboring ordinary windows on long video runs.
        # Permit regular sampling and stop reserving in the final hour.
        allowance = cap * earned
        if motion and elapsed < 120 and self._end - ts > 3600:
            allowance *= .80
        # Under pressure, leave space for two more frames of the same
        # size. This favors small, lossless text shots over large images.
        cushion = min(2 * cost, cap * .002) if self._end - ts > 60 else 0
        borrowed = used + cost + cushion > allowance
        if borrowed and self._last_picture != float("-inf"):
            # Newly visible results have a separate margin above routine
            # amounts and notifications. Repeated labels never qualify.
            changed = events - self._recent
            result = any(kind == "result" for kind, _ in changed)
            bonus = .03 if result else .01 if changed and ts - self._last_event >= 45 else 0
            # Occasional samples after a burst can use a small advance.
            if elapsed >= 120:
                bonus = max(bonus, .003)
            bonus = min(bonus, (1 - earned) * (.65 if result else .15))
            if not bonus or used + cost > cap * (earned + bonus):
                self.last_paced = True
                return False
        self._pending = used + cost, ts, events, borrowed
        return True
