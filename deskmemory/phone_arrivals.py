"""Observe local arrivals in the paired sync folder using metadata only."""
import os
import secrets
import stat
import threading
import time
from collections import deque
from itertools import islice
from pathlib import Path
from typing import Callable

from .phone_drop import MAX_BYTES, _check_dir, _name

POLL_SECONDS = 1
SCAN_LIMIT = 8192
RESCAN_SECONDS = 30
# Windows FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN and RECALL_ON_DATA_ACCESS.
_PLACEHOLDER = stat.FILE_ATTRIBUTE_OFFLINE | 0x40000 | 0x400000
_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)


def _remote(info):
    return (getattr(info, "st_file_attributes", 0) & _PLACEHOLDER
            or getattr(info, "st_flags", 0) & _DATALESS)


def _stamp(info):
    attrs = getattr(info, "st_file_attributes", 0)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
            or attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_TEMPORARY)
            or (attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT
                and getattr(info, "st_reparse_tag", 0) & 0xFFFF0FFF != 0x9000001A)
            or _remote(info)):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


class Arrivals:
    def __init__(self, inbox: Path, allowed: Callable[[], bool], notify: Callable[[str], None]):
        self.inbox, self.allowed, self.notify = inbox, allowed, notify
        self._stop = threading.Event()
        self._guard = threading.Lock()
        self._started = False
        self._events = deque(maxlen=12)
        # Only the monitor thread touches directory state.
        self._directory = self._known = None
        self._rescan = 0.0
        self._pending = {}

    def _active(self):
        try:
            return not self._stop.is_set() and self.allowed()
        except Exception:
            return False

    def transfers(self):
        if not self._active():
            return []
        with self._guard:
            cutoff = time.time() - 60
            return [row.copy() for row in self._events if row["at"] > cutoff]

    def _arrived(self, name):
        if not self._active():
            return
        with self._guard:
            if self._stop.is_set():
                return
            self._events.appendleft(dict(id=secrets.token_hex(16), mode="folder", direction="receive",
                                         name=name, progress=1., state="done", at=time.time()))
        if self._active():
            try:
                self.notify(name)
            except Exception:
                pass

    def _poll(self):
        if not self._active():
            return
        _check_dir(self.inbox.parent)
        _check_dir(self.inbox)
        info = self.inbox.lstat()
        if _remote(info):
            return
        directory = info.st_dev, info.st_ino, info.st_mtime_ns
        # A provider may preserve mtime, or two directory changes may share
        # a timestamp on a coarse clock. Reconcile occasionally even then.
        now = time.monotonic()
        if directory != self._directory or now >= self._rescan:
            self._rescan = now + RESCAN_SECONDS
            names = set()
            with os.scandir(self.inbox) as entries:
                for index, entry in enumerate(entries):
                    if index == SCAN_LIMIT:
                        # Never compare partial listings and replay old names.
                        self._pending.clear()
                        self._known, self._directory = None, directory
                        return
                    names.add(entry.name)
            if self._known is None or self._directory[:2] != directory[:2]:
                self._pending.clear()  # First listing or a replacement folder.
            else:
                for name in names - self._known:
                    self._pending[name] = (None, 10)
                for name in self._known - names:
                    self._pending.pop(name, None)
            self._known, self._directory = names, directory
        # File writes need not change the directory mtime. Recheck only new
        # names until two successive samples agree, without opening any file.
        for name in list(islice(self._pending, 32)):
            previous, retries = self._pending.pop(name)
            if name.lower().endswith((".icloud", ".tmp", ".partial", ".part", ".download", ".crdownload")):
                continue
            try:
                clean = _name(name)
                info = (self.inbox / name).lstat()
                # Some sync clients create a placeholder just before publishing
                # the data. Allow a short grace period without forcing a fetch.
                if _remote(info) and retries:
                    self._pending[name] = (None, retries - 1)
                    continue
                current = _stamp(info)
            except (OSError, ValueError):
                continue
            if current is not None:
                if current == previous:
                    self._arrived(clean)
                else:
                    self._pending[name] = (current, retries)

    def start(self):
        with self._guard:
            if self._started or self._stop.is_set():
                return
            self._started = True

        def run():
            while not self._stop.is_set():
                try:
                    self._poll()
                except OSError:
                    self._directory = self._known = None
                    self._pending.clear()
                self._stop.wait(POLL_SECONDS)
        threading.Thread(target=run, name="phone-arrivals", daemon=True).start()

    def stop(self):
        self._stop.set()
        with self._guard:
            self._events.clear()
