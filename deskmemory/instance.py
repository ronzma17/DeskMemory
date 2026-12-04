"""Only one recorder at a time.

Two recorders (say, the tray AND `record` in a terminal) would take every
screenshot twice and fight over the database. Windows has a ready-made tool for
"is this already running?": a named MUTEX. The first program to create the name
owns it; anyone else who tries is told "already exists". Windows removes it
automatically when the owner exits, even if it crashes, so it can't get stuck.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

NAME = "Local\\DeskMemoryRecorder"   # Local\ = per Windows login session
OLD_NAME = "Local\\ScreenMemoryRecorder"   # before the rename (12-04): an old tray may still run


def mutex_name(data_dir: Path, base: str = NAME) -> str:
    """One lock PER DATA FOLDER: the real recorder in the tray must not block a
    restore or a test into a different folder (e.g. DESKMEMORY_HOME=demo)."""
    folder = str(Path(data_dir).resolve()).lower().encode("utf-8")
    return f"{base}-{hashlib.sha1(folder).hexdigest()[:12]}"


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    def __init__(self, data_dir: Path):
        self._handle = None
        self._file = None
        if sys.platform == "win32":
            import win32api
            import win32event
            import winerror
            try:    # an OLD ScreenMemory tray recording into this same folder?
                old = win32event.OpenMutex(win32event.SYNCHRONIZE, False, mutex_name(data_dir, OLD_NAME))
                win32api.CloseHandle(old)
                raise AlreadyRunning(_message())
            except win32api.error:
                pass                                # no: carry on
            self._handle = win32event.CreateMutex(None, False, mutex_name(data_dir))
            if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                win32api.CloseHandle(self._handle)
                self._handle = None
                raise AlreadyRunning(_message())
        else:  # other systems (tests on Linux): an exclusive lock on a file
            import fcntl
            data_dir.mkdir(parents=True, exist_ok=True)
            self._file = open(data_dir / "recorder.lock", "w")
            try:
                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self._file.close()
                self._file = None
                raise AlreadyRunning(_message()) from None

    def release(self) -> None:
        if self._handle is not None:
            import win32api
            win32api.CloseHandle(self._handle)
            self._handle = None
        if self._file is not None:
            self._file.close()
            self._file = None


def _message() -> str:
    return ("DeskMemory is already recording (in the tray, or in another terminal)."
            " Stop that one first.")
