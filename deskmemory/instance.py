"""Only one recorder at a time.

Two recorders (say, the tray AND `record` in a terminal) would take every
screenshot twice and fight over the database. Windows has a ready-made tool for
"is this already running?": a named MUTEX. The first program to create the name
owns it; anyone else who tries is told "already exists". Windows removes it
automatically when the owner exits, even if it crashes, so it can't get stuck.
"""
from __future__ import annotations

import hashlib
import os
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .config import make_parent

NAME = "Local\\DeskMemoryRecorder"   # Local\ = per Windows login session
OLD_NAME = "Local\\ScreenMemoryRecorder"   # before the rename (12-04): an old tray may still run
TRAY_NAME = "Local\\DeskMemoryTray"
BELL_NAME = "Local\\DeskMemoryShow"     # rung by a second start: show the window


def mutex_name(data_dir: Path, base: str = NAME) -> str:
    """One lock PER DATA FOLDER: the real recorder in the tray must not block a
    restore or a test into a different folder (e.g. DESKMEMORY_HOME=demo)."""
    folder = str(Path(data_dir).resolve()).lower().encode("utf-8")
    return f"{base}-{hashlib.sha1(folder).hexdigest()[:12]}"


def ring(data_dir: Path) -> bool:
    """Windows: DeskMemory was started again. Ring the running tray's bell, and it shows the window. False: none runs."""
    import ctypes

    import win32api
    import win32event
    try:
        win32api.CloseHandle(win32event.OpenMutex(0x00100000, False, mutex_name(data_dir, TRAY_NAME)))     # SYNCHRONIZE
        bell = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, mutex_name(data_dir, BELL_NAME))
    except win32api.error:
        return False
    # Windows lets a program that was just started come to the front. That is this one, and the window is another's.
    ctypes.windll.user32.AllowSetForegroundWindow(-1)
    win32event.SetEvent(bell)
    win32api.CloseHandle(bell)
    return True


class AlreadyRunning(RuntimeError):
    pass


@contextmanager
def data_access(data_dir: Path, *, exclusive: bool = False):
    """Pin the data folder for a command, or reserve it for a restore.

    Keep this file beside the directory. An in-folder lock would move away with
    the old database. Never unlink the file: all processes must lock the same
    inode, including ones that start between the two renames.

    Readers coexist (including the second launch that opens the existing tray).
    A restore defers immediately if busy. A new reader waits for a swap to finish.
    """
    directory = Path(data_dir).resolve()
    lock = directory.with_name(f".{directory.name}.access.lock")
    make_parent(directory)
    if os.name == "nt":
        import pywintypes
        import win32con
        import win32file
        import winerror

        share = 0 if exclusive else win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE
        deadline = time.monotonic() + 15
        while True:
            try:
                handle = win32file.CreateFile(
                    str(lock), win32con.GENERIC_READ | win32con.GENERIC_WRITE, share, None,
                    win32con.OPEN_ALWAYS, win32con.FILE_ATTRIBUTE_NORMAL, None)
                break
            except pywintypes.error as exc:
                if exc.winerror != winerror.ERROR_SHARING_VIOLATION:
                    raise
                if exclusive:
                    raise AlreadyRunning("Data folder is in use") from None
                if time.monotonic() >= deadline:
                    raise TimeoutError("DeskMemory is still restoring") from exc
                time.sleep(.05)
        try:
            yield
        finally:
            handle.Close()
    else:
        import fcntl
        with lock.open("a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH)
            except BlockingIOError:
                raise AlreadyRunning("Data folder is in use") from None
            yield


@contextmanager
def restore_access(data_dir: Path):
    """Reserve a swap, checking tray and recorder locks held by older builds too."""
    with data_access(data_dir, exclusive=True), ExitStack() as held:
        if os.name == "nt":
            import win32api
            import win32event
            import winerror
            for base in (TRAY_NAME, NAME, OLD_NAME):
                handle = win32event.CreateMutex(None, False, mutex_name(data_dir, base))
                existed = win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS
                held.callback(win32api.CloseHandle, handle)
                if existed:
                    raise AlreadyRunning(_message())
        else:
            import fcntl
            for name in ("tray.lock", "recorder.lock"):
                try:
                    f = held.enter_context((data_dir / name).open("r"))
                except FileNotFoundError:
                    continue
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise AlreadyRunning(_message()) from None
        yield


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
