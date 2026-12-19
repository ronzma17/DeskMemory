"""Automatic receipt and a persistent, profile-bound outbox for the Drive API.

Network calls never hold the recorder lock or the desktop HTTP request that
accepts a dropped file. Only files explicitly staged into this pair are sent.
"""
from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

from . import cloud
from .phone_drop import FROM_PHONE, TO_PHONE, Drop, _check_dir, _entry

POLL_SECONDS = 6
MAX_RETRY = 180


def binding(root):
    # Do not resume a previous queue after the desktop switched Google accounts.
    return hashlib.sha256((Path(root) / cloud.REFRESH_FILE).read_bytes()).hexdigest()


def _private(parent, component):
    path = parent / component
    path.mkdir(mode=0o700, exist_ok=True)
    _check_dir(path)
    return path


class Delivery:
    def __init__(self, root, channel, key, expected, settings):
        from .phone_drive import DriveBox
        if not re.fullmatch(r"[0-9a-f]{32}", channel) or len(key) != 32 or not expected:
            raise ValueError("Invalid connection")
        self.root = Path(root)
        self.channel, self.key, self.expected = channel, key, expected
        self.cache = _private(_private(self.root, "phone-drive"), channel)
        self.folder = _private(self.cache, "DeskMemory Sync")
        self.inbox = _private(_private(Path.home(), "DeskMemory Drop"), FROM_PHONE)
        self.drop = Drop(self.folder)
        self.outgoing = self.folder / TO_PHONE
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.failed = {"send": False, "receive": False}

        def token():
            if not self.bound():
                raise PermissionError
            result = cloud.drive_token(self.root, settings())
            if not self.bound():
                raise PermissionError
            return result
        self.box = DriveBox(self.root, channel, key, self.inbox, token)

    def bound(self):
        try:
            return not self.stopped.is_set() and binding(self.root) == self.expected
        except OSError:
            return False

    def check(self):
        for path in (self.cache.parent, self.cache, self.folder, self.outgoing,
                     self.inbox.parent, self.inbox):
            _check_dir(path)

    def _pending(self):
        self.check()
        return sorted(self.drop._choices(), key=lambda pair: pair[1]["ts"])

    def status(self):
        try:
            pending = len(self._pending())
        except OSError:
            return {"driveError": True, "drivePending": 0}
        return {"drivePending": pending, "driveError": not self.bound() or any(self.failed.values())}

    def publish(self, path, allowed):
        self.check()
        if not self.bound() or not allowed():
            raise PermissionError
        self.box.publish(path, lambda: self.bound() and allowed())

    def drain(self, active):
        for path, item in self._pending():
            if not active():
                return
            self.box.send(path, item["name"], active)
            # Only retire our staging copy, never a newer file which happens
            # to have the same basename. An interrupted upload stays queued.
            if not active():
                return
            self.check()
            if _entry(path, path.lstat()) == item:
                path.unlink()

    def start(self, allowed):
        def active():
            return not self.stopped.is_set() and allowed() and self.bound()

        def run(direction):
            delay = 0
            while not self.stopped.is_set():
                try:
                    if active():
                        self.check()
                        if direction == "send":
                            self.drain(active)
                        else:
                            self.box.receive(active)
                        self.failed[direction] = False
                        delay = 0
                    elif not self.bound():
                        self.failed[direction] = True
                except Exception:
                    # No bearer credentials, file names or provider replies in logs.
                    self.failed[direction] = True
                    delay = min(MAX_RETRY, max(POLL_SECONDS, 2 * delay))
                if direction == "send":
                    self.wake.wait(delay or 30)
                    self.wake.clear()
                else:
                    self.stopped.wait(delay or POLL_SECONDS)

        for lane in ("receive", "send"):
            threading.Thread(target=run, args=(lane,), daemon=True, name="phone-" + lane).start()

    def clear_staging(self):
        # The incoming folder is user-owned. Only discard this unlinked
        # pairing's temporary outgoing copies in the private data directory.
        try:
            for path, item in self._pending():
                try:
                    _check_dir(self.outgoing)
                    if _entry(path, path.lstat()) == item:
                        path.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def stop(self):
        self.stopped.set()
        self.wake.set()
