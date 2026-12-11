"""How often to take a screenshot right now (12-10): as often as the user chose, unless that
would get in their way.

  * on battery: at most every 10 s; battery at 20% or less: every 30 s
  * something full screen in front (a game, a film): every 15 s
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
    def __init__(self, cpu=None, battery=None, fullscreen=None, clock=time.monotonic):
        """cpu() -> % CPU of other programs since the last call; battery() -> (percent, plugged)
        or None (a desktop); fullscreen() -> bool."""
        self.cpu, self.battery, self.fullscreen, self.clock = cpu, battery, fullscreen, clock
        self.load = 0.0
        self.shot = 0.0
        self.paused = False
        self._batt, self._batt_at = None, -1e9
        self._full = False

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

    def took(self, seconds: float) -> None:
        """How long the last kept screenshot took, grab to text."""
        self.shot = seconds if not self.shot else self.shot * 0.6 + seconds * 0.4

    def every(self, base: float) -> tuple[float, str]:
        """(seconds between screenshots, why it is longer than base: "" | "battery" |
        "battery_low" | "fullscreen" | "busy" | "slow" | "paused")."""
        if self.paused and self.load < CALM:
            self.paused = False
        if self.load >= TOO_BUSY or (self._full and self.load >= BUSY):
            self.paused = True
        if self.paused:
            return PAUSE, "paused"
        every, why = float(base), ""

        def at_least(s: float, reason: str) -> None:
            nonlocal every, why
            if s > every:
                every, why = s, reason
        b = self._batt
        if b and not b[1]:
            at_least(BATTERY_LOW_EVERY if b[0] is not None and b[0] <= BATTERY_LOW else BATTERY_EVERY,
                     "battery_low" if b[0] is not None and b[0] <= BATTERY_LOW else "battery")
        if self._full:
            at_least(FULLSCREEN_EVERY, "fullscreen")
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


def system_sensors(me):
    """The real ones (psutil + busy.fullscreen_in_front)."""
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
    return cpu, battery, busy.fullscreen_in_front
