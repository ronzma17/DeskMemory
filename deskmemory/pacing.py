"""Share an automatic-picture budget across a local day, without a new activity log.

A skipped image still goes through the recorder's ordinary OCR and privacy path.
The only source of bytes already spent is RecentBudget, including after restart.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import NamedTuple

from PIL import Image, ImageChops

from .budget import BLOCK, MB
from .keyframes import signal
from .preview import MAX_ALLOCATION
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


# Coarse geometry, horizontal variation and color diversity. At most 70
# classes per recording session. No sampled pixels or addresses survive.
_Profile = tuple[int, int, bool]


def image_profile(img: Image.Image) -> _Profile | None:
    """Use only approved, masked RGB pixels. A failed hint cannot block recording."""
    if img.mode != "RGB" or min(img.size) < 1:
        return None
    try:
        small = img.resize((160, 90), Image.Resampling.NEAREST)
        edges = ImageChops.difference(small, ImageChops.offset(small, 1, 0)).convert("L")
        area = min(6, (img.width * img.height - 1) // 2_000_000)
        return area, min(4, int(edges.entropy())), small.getcolors(2048) is None
    except (MemoryError, OSError, RuntimeError, ValueError):
        return None


class _Request(NamedTuple):
    ts: float
    used: int
    cap: int
    events: set
    native_probe: bool
    available: float
    full_limit: float
    preview_limit: float
    detail: bool
    profile: _Profile | None


class _Pending(NamedTuple):
    total: int
    ts: float
    events: set
    borrowed: bool
    preview_cost: int = 0
    profile: _Profile | None = None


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
        self._costs: dict[_Profile, tuple[float, float]] = {}
        self._saved_at: dict[_Profile, float] = {}
        self._estimated = 128 * 1024
        self._recent = set()
        self._preview_events = set()
        self._last_detail = float("-inf")
        self._last_candidate = float("-inf")
        self._request = None
        if self._pending:
            self._pending = self._pending._replace(events=set(), profile=None)

    def _fraction(self, local, ts, used, cap, *, legacy):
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
            self._preview_credit = self._released = 0.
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
        # Keep an evening reserve for longer shifts. A constant percentage
        # would make the smallest plans run out of context previews first.
        # Start at 12%, release 65-70% across the first eight active hours.
        reserve = min(.23, max(.18, 84 * MB / cap))
        daytime = .70 if legacy else .88 - reserve
        overtime = .12 if legacy else .02
        cold = .12 + daytime * min(h / 8, 1) + overtime * min(1, max(0, h - 8) / 17)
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
            self._preview_credit = self._released = 0.
            self._scale = 1.
            if used / cap > self._earned + .04:
                self._scale = (1 - used / cap) / (1 - self._earned)
        return 1 - (1 - self._earned) * self._scale

    def _begin(self, ts, used, cap, *, legacy=False):
        earned = self._fraction(datetime.fromtimestamp(ts), ts, used, cap, legacy=legacy)
        saved = self._pending
        self._pending = None
        if saved and used >= saved.total:
            if saved.preview_cost:
                self._preview_credit = max(0., self._preview_credit - saved.preview_cost)
                if saved.events:
                    self._preview_events = saved.events
                    self._last_detail = saved.ts
            else:
                if saved.profile is not None:
                    self._saved_at[saved.profile] = saved.ts
                self._last_picture = saved.ts
                self._recent = saved.events
                self._preview_events = set()
                if saved.borrowed:
                    self._last_event = saved.ts
        if ts < max(self._last_picture, self._last_detail):  # wall clock moved backwards
            self._last_picture = self._last_event = ts
            self.reset()
        # A preview may use only part of newly released capacity. Credit
        # cannot accumulate beyond a few previews, even on a sparse day.
        # Preview writes never consume a native screenshot's event priority.
        released = earned * cap
        growth = max(0., released - self._released)
        self._released = released
        self._preview_credit = min(3 * MAX_ALLOCATION, self._preview_credit + .40 * growth)
        return earned

    @property
    def preview_budget(self) -> int:
        """Maximum allocation incl. encryption, rounded down to whole blocks."""
        req = self._request
        if req is None:
            return 0
        limit = min(req.preview_limit, MAX_ALLOCATION, req.cap - req.used)
        return max(0, int(limit) // BLOCK) * BLOCK

    @property
    def preview_target(self) -> int:
        """Preferred encoder size, separate from the hard admission limit."""
        req = self._request
        limit = self.preview_budget
        # Once past the initial allowance and its small burst credit,
        # favor the next full-size capture over a larger context thumbnail.
        # Priority events can still spend the full preview allowance.
        if (limit and self._last_picture != float("-inf") and not req.detail
                and req.available < max(6 * MAX_ALLOCATION, .03 * req.cap)
                and req.used > .12 * req.cap + 3 * MAX_ALLOCATION):
            return min(limit, BLOCK)
        return limit

    @property
    def can_preview(self) -> bool:
        """Try a context-only image if the current native candidate is declined."""
        return self.preview_budget >= BLOCK

    @property
    def prefers_detail(self) -> bool:
        """Extra encoding work is useful only for new, permitted signals."""
        return self.can_preview and self._request.detail

    def plan(self, ts: float, used: int, cap: int, *, text: str = "", motion: bool = False,
             estimate: int | None = None, profile: _Profile | None = None) -> str:
        """Choose 'full', 'preview' or 'text' before any full image encoding.

        An optional estimate is a known allocation (e.g. a compact patch).
        Otherwise learn an approximate size from previous native attempts.
        The estimate is a CPU hint only. The exact encrypted, rounded size
        must still pass admit() or admit_preview() before a write.
        """
        self._request = None
        self.last_paced = False
        room = cap - used
        if used < 0 or room < BLOCK:
            return "text"
        earned = self._begin(ts, used, cap)
        events = _events(text)
        changes = {kind for kind, _ in events - self._recent}
        urgent = bool(changes & {"result", "incoming", "attachment"})
        elapsed = ts - self._last_picture
        periodic = elapsed >= 120
        new_value = "value" in changes and ts - self._last_event >= 45 and elapsed >= 15
        due = periodic or urgent or new_value
        available = earned * cap - used
        if motion and not due and self._end - ts > 3600:
            available -= .20 * earned * cap
        # Short advances are bounded by the daily reserve. A persistent
        # status or a looping video must not use up the rest of the day.
        if urgent:
            bonus = .03 if "result" in changes else .005
        else:
            # Collections of changing numbers can otherwise repeatedly
            # borrow an entire large screenshot from neighboring minutes.
            bonus = .002 if periodic else .0001 if new_value else 0.
        extra = cap * min(bonus, (1 - earned) * (.65 if urgent else .15))
        first = self._last_picture == float("-inf")
        full = room if first else min(room, available + extra)
        # Ordinary previews and small deltas can borrow up to 448 KiB.
        # The credit bucket still caps a burst at 96 KiB.
        advance = min(room, available + 14 * MAX_ALLOCATION, self._preview_credit)
        # An oversized first shot or important change must not lose even
        # its context. Its own native allowance can fund a cheaper preview.
        preview = max(advance, full) if first or urgent else advance
        # A large confirmation can leave the following screens without
        # pictures. Only if a normal preview cannot fit, allow one block
        # within a 640 KiB lead. Never lend this extra room to a delta.
        if preview < BLOCK:
            preview = max(preview, min(room, available + 20 * MAX_ALLOCATION,
                                       self._preview_credit, BLOCK))
        if estimate is not None and estimate <= MAX_ALLOCATION:
            full = max(full, advance)
            preview = min(preview, estimate - BLOCK)
        # Repeated preview signals do not justify repeated detail encoding.
        # Keep this separate from _recent: they still deserve a native retry.
        unseen = {kind for kind, _ in events - self._recent - self._preview_events}
        detail = bool(unseen & {"result", "incoming", "attachment"}) or (
            "value" in unseen and not motion and ts - self._last_detail >= 90)
        # Known deltas bypass the predictor and never train the native cost.
        if estimate is not None:
            profile = None
        need = estimate if estimate is not None else self._estimated * .75
        if due:
            need = 0
        # An isolated amount or ID gets the same priority as before. In a
        # table of continuously changing values, keep the small advance
        # but still compare costs. Never throttle infrequent screenshots.
        fresh_value = new_value and not any(kind == "value" for kind, _ in self._recent)
        burst = 0 <= ts - self._last_candidate < 15
        self._last_candidate = ts
        if (profile is not None and burst and self._active >= 4 and self._end - ts > 60
                and elapsed < 60 and not (urgent or fresh_value)):
            # Favor cheaper pictures when many screens compete for the
            # same few blocks. With little credit, share it across 48
            # candidates (four minutes at 5 s). With lots of credit,
            # taper smoothly toward 256 KiB per frame so the opening
            # burst cannot drain the day on expensive images. Keep the
            # small-document floor and extra room for high resolutions.
            # A class that has gone an hour without a confirmed native
            # save can compete for the full released amount again.
            pred, sampled = self._costs.get(profile, (None, 0.))
            if pred is None or ts - self._saved_at.get(profile, float("-inf")) < 3600:
                credit = max(0, available)
                limit = max(80 * 1024, credit / (48 + credit / (256 * 1024)))
                if profile[0] >= 3:
                    limit += 40 * 1024
                full = min(full, limit)
            if pred is not None and 0 <= ts - sampled < 1800:
                need = .90 * pred
            else:
                # A preceding photograph must not block a first document trial.
                need = min(64 * 1024, .55 * self._estimated)
        self._request = _Request(ts, used, cap, events, estimate is None, available,
                                 full, preview, detail, profile)
        if full >= max(BLOCK, need):
            return "full"
        self.last_paced = True
        if self.can_preview:
            return "preview"
        self._request = None
        return "text"

    def admit(self, cost: int) -> bool:
        """Test the final native file once. A decline can still permit a preview."""
        req = self._request
        if req is None or cost <= 0:
            return False
        if req.native_probe:
            # Learn small native documents too, without mistaking frequent
            # one-block patch writes for the next full screenshot's size.
            sample = min(cost, 512 * 1024)
            self._estimated = .95 * self._estimated + .05 * sample
            if req.profile is not None:
                prev, _ = self._costs.get(req.profile, (sample, 0.))
                self._costs[req.profile] = (.70 * prev + .30 * sample, req.ts)
        if cost > req.full_limit:
            self.last_paced = cost <= req.cap - req.used
            self._request = req._replace(preview_limit=min(req.preview_limit, cost - BLOCK))
            return False
        self._pending = _Pending(req.used + cost, req.ts, req.events, cost > req.available,
                                 profile=req.profile)
        self._request = None
        self.last_paced = False
        return True

    def admit_preview(self, cost: int, *, deferred_detail: bool = False) -> bool:
        """A failed or cancelled write consumes no preview credit."""
        req = self._request
        limit = self.preview_budget
        self._request = None
        if req is None or cost <= 0:
            return False
        if cost > limit:
            self.last_paced = cost <= req.cap - req.used
            return False
        events = req.events if req.detail and not deferred_detail else set()
        self._pending = _Pending(req.used + cost, req.ts, events, False, cost)
        self.last_paced = False
        return True

    def decide(self, ts: float, used: int, cap: int, cost: int, *,
               text: str = "", motion: bool = False) -> bool:
        """Call once the encoded cost is known, before writing the picture.

        Never advance the saved-event baseline on a failed file or DB write.
        The next measured total confirms the previous decision. Manual images
        and explicitly protected operations do not enter this path.
        """
        self._request = None
        self.last_paced = False
        if cost <= 0 or used < 0 or used + cost > cap:
            return False
        # Retain the native-only schedule for callers replaying older days.
        earned = self._begin(ts, used, cap, legacy=True)
        events = _events(text or "")
        elapsed = ts - self._last_picture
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
        self._pending = _Pending(used + cost, ts, events, borrowed)
        return True
