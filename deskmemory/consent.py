"""Device-local recording permission. An onboarding flag or a backup is not permission."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time

FILE = "capture-consent-v1.json"
_mutex = threading.RLock()


def _read(folder):
    try:
        data = json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
            return {}
        if any(type(data.get(k)) not in (int, float) for k in ("first", "since")):
            return {}
        if data["enabled"]:
            start, first = float(data["since"]), float(data["first"])
            if not (0 < first <= start and math.isfinite(start)):
                return {}
        elif data["since"] != 0 or data["first"] < 0 or not math.isfinite(data["first"]):
            return {}
        return data
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


def choice(folder) -> bool | None:
    return _read(folder).get("enabled")


def since(folder) -> float:
    state = _read(folder)
    return float(state["since"]) if state.get("enabled") else 0.0


def first(folder) -> float:
    state = _read(folder)
    return float(state["first"]) if state.get("enabled") else 0.0


def configure(folder, enabled: bool):
    """Persist before starting any collector. Re-enabling never backfills the disabled gap."""
    if type(enabled) is not bool:
        raise ValueError("Choose whether to record")
    folder = Path(folder)
    with _mutex:
        state = _read(folder)
        if state.get("enabled") is enabled:
            return
        active = time.time() if enabled else 0.0
        first_at = state.get("first") or active
        if not isinstance(first_at, (float, int)) or not (0 < first_at <= time.time()):
            first_at = active
        new = {"enabled": enabled, "since": active, "first": first_at}
        folder.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=folder, prefix=".capture-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(new, fp)
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(name, folder / FILE)
        finally:
            Path(name).unlink(missing_ok=True)


class RecordingGate:
    """Start one worker only after affirmative consent. Pause/resume cannot grant permission."""
    def __init__(self, folder, control, start):
        self.folder, self.control, self.start = folder, control, start
        self._mu = threading.RLock()
        self.enabled = False
        self.started = False
        if choice(folder) is not True:
            self.control.paused.set()

    def refresh(self):
        with self._mu:
            allowed = choice(self.folder) is True
            if allowed == self.enabled and (not allowed or self.started):
                return
            self.enabled = allowed
            if not allowed:
                self.control.paused.set()
                return
            if self.control.stop.is_set():
                return
            self.control.paused.clear()
            if not self.started:
                self.start()
                self.started = True

    def pause(self, on):
        with self._mu:
            if not self.enabled:
                return
            (self.control.paused.set if on else self.control.paused.clear)()
