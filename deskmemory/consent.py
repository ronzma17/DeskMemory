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


def ask_again(folder) -> None:
    """The settings are lost, and what the user never wants recorded with them (privacy.py). The app asks as it did
    at the start, and records nothing until then."""
    with _mutex:
        (Path(folder) / FILE).unlink(missing_ok=True)


class RecordingGate:
    """Start one worker only after affirmative consent. Pause/resume cannot grant permission."""
    def __init__(self, folder, control, start):
        self.folder, self.control, self.start = folder, control, start
        self._mu = threading.RLock()
        self.enabled = False
        self.started = False
        self._pauses: set[str] = set()
        if choice(folder) is not True:
            self.control.paused.set()

    def _sync_pause(self):
        if not self.enabled or self._pauses:
            self.control.paused.set()
        else:
            self.control.paused.clear()

    def refresh(self):
        with self._mu:
            permission = choice(self.folder)
            allowed = permission is True
            if permission is False:
                # Turning recording off ends this manual session. Device and
                # merge holds still apply if recording is enabled again.
                self._pauses.discard("manual")
            if allowed == self.enabled and (not allowed or self.started):
                return
            self.enabled = allowed
            if allowed and self.control.stop.is_set():
                return
            self._sync_pause()
            if allowed and not self.started:
                self.start()
                self.started = True

    def pause(self, on: bool, *, reason: str = "manual") -> bool:
        """Each caller can only release its own pause. Repeated device checks are idempotent."""
        with self._mu:
            if (reason == "manual" and not self.enabled) or on == (reason in self._pauses):
                return False
            if on:
                self._pauses.add(reason)
            else:
                self._pauses.discard(reason)
            self._sync_pause()
            return True
