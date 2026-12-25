"""Bounded desktop logs. Only write known events, never the raw stdout stream."""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path

from . import __version__

MAX_BYTES = 512 * 1024       # per file, one rotated copy per process type
MAX_AGE = 7 * 86400
FILES = ("deskmemory.log", "window.log")
_HEADER = b"DeskMemory events v1 "
_lock = threading.RLock()

# A print can come from anywhere, including libraries writing exceptions in
# several chunks. Copying even a redacted snippet could record a document title.
# Match prefixes and emit constants. Unknown output never goes to disk.
_EVENTS = {
    "Recording every ": "recorder started",
    "[pause] recording paused": "recording paused",
    "[pause] recording resumed": "recording resumed",
    "[skip] capture failed": "capture failed",
    "[game] screenshots through DXGI": "game screenshots through DXGI",
    "[game] screenshots through GDI": "game screenshots through GDI",
    "[skip] couldn't save": "capture save failed",
    "[keep] cleanup failed": "cleanup failed",
    "[cloud] backup failed": "cloud backup failed",
    "[cloud] Google Drive is full": "cloud storage full",
    "[cloud] another computer uploaded": "cloud merge needed",
    "[cloud] signed in as another": "cloud account mismatch",
    "[backup] failed": "local backup failed",
    "[settings] reloaded": "settings reloaded",
    "[rescue] can't open the memory": "memory could not be opened",
    "[rescue] couldn't look": "memory check failed",
    "[rescue] the key was damaged": "key mended",
    "[rescue] a sign-in was damaged": "sign-in file damaged",
    "[rescue] the memory is damaged": "memory damaged",
    "[rescue] a new memory is ready": "new memory prepared",
    "[rescue] failed": "new memory failed",
    "[tray] recorder crashed": "recorder failure",
    "[tray] stopped": "recorder stopped",
    "[tray] window failed": "window failed",
    "[tray] clipboard unavailable": "clipboard unavailable",
    "[tray] screenshots": "screenshot tool unavailable",
    "[tray] quit took too long": "shutdown timeout",
    "[tray] while quitting": "shutdown error",
    "[snip]": "screenshot tool error",
    "[page]": "page error",
    "[window] WebView2 is missing": "WebView2 missing",
    "[window] hang guard stopped": "window guard stopped",
    "window failed": "window failed",
    "pywebview is not installed": "webview missing",
}


def _discard_expired(path: Path, now: int) -> int:
    """Drop old plaintext logs on upgrade. Measure age from creation, not last append."""
    if path.is_symlink():
        raise OSError("invalid log path")
    try:
        stat = path.stat()
        with path.open("rb") as f:
            header = f.readline(64)
    except FileNotFoundError:
        return 0
    stamp = header.removeprefix(_HEADER).strip()
    if (header.startswith(_HEADER) and stamp.isdigit() and 0 <= now - int(stamp) < MAX_AGE
            and now - stat.st_mtime < MAX_AGE and stat.st_size <= MAX_BYTES):
        return stat.st_size
    path.unlink(missing_ok=True)
    return 0


class SessionLog:
    encoding = "utf-8"
    closed = False

    def __init__(self, path: Path):
        self.path = path
        self.previous = path.with_suffix(".log.1")
        self.event(f"session started {__version__}")

    def event(self, event: str) -> None:
        """Only internal event constants and package locations may enter here."""
        try:
            with _lock:
                now = int(time.time())
                line = (time.strftime("%Y-%m-%d %H:%M:%S") + " " + event + "\n").encode("utf-8")
                header = _HEADER + str(now).encode("ascii") + b"\n"
                if len(header) + len(line) > MAX_BYTES:
                    return
                _discard_expired(self.previous, now)
                size = _discard_expired(self.path, now)
                if size + len(line) > MAX_BYTES:
                    os.replace(self.path, self.previous)
                    size = 0
                with self.path.open("ab") as f:
                    f.write(line if size else header + line)
        except OSError:
            pass  # disk full or the log is open elsewhere: never interrupt recording

    def write(self, text: str) -> int:
        if text and not text.isspace():
            for prefix, event in _EVENTS.items():
                if text.startswith(prefix):
                    self.event(event)
                    break
            else:
                if text.startswith("[window] "):
                    status = "frozen" if "FROZEN" in text else "starting" if "starting." in text else "event"
                    self.event("window " + status)
        return len(text)

    def flush(self) -> None:
        pass  # each event closes its file

    def isatty(self) -> bool:
        return False


def install(data_dir: Path, filename: str) -> None:
    if filename not in FILES:
        raise ValueError("unknown session log")
    directory = Path(data_dir)
    # A user may never open the window after updating. Also clean its old log
    # from the tray, including when running from a development console.
    for name in FILES:
        for suffix in ("", ".1"):
            try:
                _discard_expired(directory / (name + suffix), int(time.time()))
            except OSError:
                pass
    if sys.stdout is None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        sys.stdout = sys.stderr = SessionLog(directory / filename)


def dump_stacks() -> None:
    """No raw traceback paths, code lines, thread names or local variables."""
    output = sys.stdout
    if not isinstance(output, SessionLog):
        return
    output.event("hang detected")
    for frame in list(sys._current_frames().values())[:32]:
        locations = []
        while frame and len(locations) < 10:
            module = frame.f_globals.get("__name__", "")
            if isinstance(module, str) and re.fullmatch(r"deskmemory\.[a-z_]{1,40}", module):
                locations.append(f"{module.removeprefix('deskmemory.')}:{frame.f_lineno}")
            frame = frame.f_back
        if locations:
            output.event("stack " + " ".join(locations))


# faulthandler writes directly to the OS file descriptor, bypassing write().
# The packaged app uses a single Python watchdog for sanitized hang snapshots.
_guard = threading.Condition()
_deadline = None
_watching = False


def _watch():
    global _watching
    with _guard:
        while _deadline is not None:
            left = _deadline - time.monotonic()
            if left <= 0:
                break
            _guard.wait(left)
        expired = _deadline is not None
        _watching = False
    if expired:
        dump_stacks()


def arm_traceback(seconds: float) -> None:
    global _deadline, _watching
    if not isinstance(sys.stdout, SessionLog):
        return
    with _guard:
        _deadline = time.monotonic() + seconds
        if not _watching:
            threading.Thread(target=_watch, name="hang-log", daemon=True).start()
            _watching = True
        _guard.notify()


def cancel_traceback() -> None:
    global _deadline
    with _guard:
        _deadline = None
        _guard.notify()
