"""How often to take a screenshot right now (12-10): as often as the user chose, unless that
would get in their way.

  * on battery: at most every 10 s; battery at 20% or less: every 30 s
  * a game in front: none at all. Even one every 15 s was reported as stutter on fast PCs,
    and every frame of a game is new, so each one goes through the whole text recognition.
    Somebody who asked for no adjustment gets them as usual, but taken and read in a way that
    should not hold the game up (12-23: capture.GameScreen, busy.Quiet; recorder.py uses it for
    anything recorded in full screen)
  * something else full screen in front (a film, slides): none on Windows, every 15 s on a Mac
    (privacy.FULLSCREEN), or what the user chose
  * the computer is busy with OTHER programs (ours don't count, or our own OCR would slow us
    down): from 85% CPU every 30 s; from 95%, or 85% with a game in front, none at all until
    it is back under 80%
  * a screenshot itself takes long (3 s and more: the PC is struggling): every 20 s

The sensors are passed in, so the rules can be tested without a game or a laptop.
"""
from __future__ import annotations

import time

BATTERY_EVERY = 10
BATTERY_LOW = 20          # percent
BATTERY_LOW_EVERY = 30
FULLSCREEN_EVERY = 15
BUSY = 85                 # % CPU used by other programs
BUSY_EVERY = 30
TOO_BUSY = 95             # pause
CALM = 80                 # ... until under this again
SLOW_SHOT = 3.0           # seconds for one screenshot (grab + text recognition)
SLOW_EVERY = 20
PAUSE = float("inf")


class Pace:
    def __init__(self, cpu=None, battery=None, fullscreen=None, game=None, clock=time.monotonic):
        """cpu() -> % CPU of other programs since the last call; battery() -> (percent, plugged)
        or None (a desktop); fullscreen() -> bool; game() -> bool."""
        self.cpu, self.battery, self.fullscreen, self.clock = cpu, battery, fullscreen, clock
        self.game = game
        self.prefs = None         # the user's Settings (Settings > Smooth); None = the defaults
        self.load = 0.0
        self.shot = 0.0
        self.paused = False
        self._batt, self._batt_at = None, -1e9
        self._full = self._game = False

    def tick(self) -> None:
        """Once a second: read the sensors (the battery every 30 s; it changes slowly)."""
        if self.cpu:
            try:
                self.load = self.load * 0.7 + float(self.cpu()) * 0.3      # ~5 s average
            except Exception:
                pass
        now = self.clock()
        if self.battery and now - self._batt_at >= 30:
            self._batt_at = now
            try:
                self._batt = self.battery()
            except Exception:
                self._batt = None
        if self.fullscreen:
            try:
                self._full = bool(self.fullscreen())
            except Exception:
                self._full = False
        if self.game:
            try:
                self._game = bool(self.game())
            except Exception:
                self._game = False

    @property
    def playing(self) -> bool:
        """A game, or something else full screen, is in front."""
        return self._game or self._full

    def took(self, seconds: float) -> None:
        """How long the last kept screenshot took, grab to text."""
        self.shot = seconds if not self.shot else self.shot * 0.6 + seconds * 0.4

    def _pref(self, name: str, default):
        return getattr(self.prefs, name, default) if self.prefs is not None else default

    def every(self, base: float) -> tuple[float, str]:
        """(seconds between screenshots, why it is longer than base: "" | "battery" |
        "battery_low" | "fullscreen" | "busy" | "slow" | "paused" | "paused_fullscreen" | "paused_game").
        What the user chose in Settings > Smooth (self.prefs) decides each rule."""
        busy_rule = self._pref("pace_busy", "auto")            # auto | slow | off
        full_rule = self._pref("pace_fullscreen", FULLSCREEN_EVERY)
        batt_rule = self._pref("pace_battery", BATTERY_EVERY)
        if busy_rule != "auto":
            self.paused = False
        else:
            if self.paused and self.load < CALM:
                self.paused = False
            if self.load >= TOO_BUSY or (self._full and full_rule and self.load >= BUSY):
                self.paused = True
        if self.paused:
            return PAUSE, "paused"
        if self._game and full_rule:          # 0: they want full screen recorded as usual
            return PAUSE, "paused_game"
        if self._full and full_rule == -1:
            return PAUSE, "paused_fullscreen"
        every, why = float(base), ""

        def at_least(s: float, reason: str) -> None:
            nonlocal every, why
            if s > every:
                every, why = s, reason
        b = self._batt
        if b and not b[1] and batt_rule:
            low = b[0] is not None and b[0] <= BATTERY_LOW
            at_least(max(batt_rule, BATTERY_LOW_EVERY) if low else batt_rule, "battery_low" if low else "battery")
        if self._full and full_rule:
            at_least(full_rule, "fullscreen")
        if busy_rule != "off":
            if self.shot >= SLOW_SHOT:
                at_least(SLOW_EVERY, "slow")
            if self.load >= BUSY:
                at_least(BUSY_EVERY, "busy")
        return every, why

    def on_battery(self) -> bool:
        return bool(self._batt and not self._batt[1])

    def battery_level(self) -> float | None:
        """The battery's percent while NOT plugged in; None when plugged in or a desktop."""
        return float(self._batt[0]) if self.on_battery() and self._batt[0] is not None else None


TOLD = "pace_told"        # meta: {reason: when it was last said, "_any": when anything was}
TELL_AFTER = 120          # a slow-down must last this long before it is worth saying
TELL_UPLOAD_AFTER = 600   # a backup held back by a game / call: this long
TELL_SAME_EVERY = 7 * 86400   # the same reason: at most once a week
TELL_ANY_EVERY = 86400        # any of them: at most once a day
REASONS = ("battery", "battery_low", "fullscreen", "busy", "paused", "slow", "upload_game", "upload_call")


def _low_memory() -> bool:
    """Only describe low available memory if measured when the notice is created."""
    try:
        import psutil
        memory = psutil.virtual_memory()
        return 0 <= memory.available * 10 < memory.total
    except (ImportError, OSError, RuntimeError, AttributeError, TypeError, ValueError):
        return False


def announce(store, reason: str, now: float | None = None, *, interval: float | None = None) -> bool:
    """One note in the speaker that DeskMemory slowed down / paused and why (12-10). Strictly
    rare: each reason once a week, any of them once a day, and never while one is still
    unread. True if it was added."""
    import json
    import secrets
    if reason not in REASONS:
        return False
    now = now or time.time()
    try:
        told = json.loads(store.get_meta(TOLD) or "{}")
        items = json.loads(store.get_meta("notices") or "[]")
    except ValueError:
        told, items = {}, []
    if now - float(told.get(reason, 0)) < TELL_SAME_EVERY or now - float(told.get("_any", 0)) < TELL_ANY_EVERY:
        return False
    if any(isinstance(x, dict) and x.get("kind") == "pace" and not x.get("read") for x in items):
        return False
    args = [reason]
    # Users can change these intervals. Keep the value in effect when the notice was sent.
    if reason in ("battery", "fullscreen") and interval is not None:
        args.append(str(int(interval)))
    elif reason == "slow" and _low_memory():
        # A one-time observation, not a new pacing rule or a separate weekly allowance.
        args.append("low_memory")
    items.append({"id": secrets.token_hex(4), "kind": "pace", "args": args, "ts": now, "read": False})
    told[reason] = told["_any"] = now
    store.set_meta("notices", json.dumps(items[-50:]))
    store.set_meta(TOLD, json.dumps(told))
    return True


def system_sensors(me):
    """The real ones (psutil + busy.py)."""
    import psutil
    from . import busy
    cores = psutil.cpu_count() or 1
    psutil.cpu_percent(None)
    me.cpu_percent(None)

    def cpu() -> float:
        total = psutil.cpu_percent(None)
        ours = me.cpu_percent(None) / cores
        return max(0.0, total - ours)

    def battery():
        b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        return (b.percent, b.power_plugged is not False) if b is not None else None   # None = can't tell: as plugged in
    return cpu, battery, busy.fullscreen_in_front, busy.game_in_front
