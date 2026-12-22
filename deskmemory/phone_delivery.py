"""Automatic receipt and a persistent, profile-bound outbox for the Drive API.

Network calls never hold the recorder lock or the desktop HTTP request that
accepts a dropped file. Only files explicitly staged into this pair are sent.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from pathlib import Path

from . import cloud
from .phone_drop import FROM_PHONE, TO_PHONE, Drop, _check_dir, _entry

POLL_SECONDS = 6
FOCUS_POLL = 1
FOCUS_LIFETIME = 5
EVENT_LIFETIME = 60
MAX_RECENT = 12
MAX_RETRY = 180


def binding(root):
    # Do not resume a previous queue after the desktop switched Google accounts.
    path = Path(root) / cloud.REFRESH_FILE
    if path.is_symlink() or not path.is_file():
        raise PermissionError("Missing Google credentials")
    data = path.read_bytes()
    if not data:
        raise PermissionError("Empty Google credentials")
    return hashlib.sha256(data).hexdigest()


def _private(parent, component):
    path = parent / component
    path.mkdir(mode=0o700, exist_ok=True)
    _check_dir(path)
    return path


class Delivery:
    def __init__(self, root, channel, key, expected, settings):
        from .phone_drive import DriveBox
        from .phone_inbox import RecentFiles
        from .phone_messages import DeviceMessages
        if not re.fullmatch(r"[0-9a-f]{32}", channel) or len(key) != 32 or not expected:
            raise ValueError("Invalid connection")
        self.root = Path(root)
        self.channel, self.key, self.expected = channel, key, expected
        self.cache = _private(_private(self.root, "phone-drive"), channel)
        self.folder = _private(self.cache, "DeskMemory Sync")
        self.inbox = _private(_private(Path.home(), "DeskMemory Drop"), FROM_PHONE)
        self.recent = RecentFiles(self.cache, channel, key, self.inbox)
        self.drop = Drop(self.folder)
        self.outgoing = self.folder / TO_PHONE
        self.stopped = threading.Event()
        self.wake = threading.Event()
        self.failed = {"send": False, "receive": False}
        self._guard = threading.Lock()
        self._events = {}
        self._focus_until = 0.0
        self._inbox_wake = threading.Event()
        self._started = False
        self._allowed = lambda: True
        self.notify = lambda name: None

        def token():
            if not self.bound():
                raise PermissionError
            try:
                result = cloud.drive_token(self.root, settings())
            except cloud.CloudError as exc:
                # Never confuse an offline computer or a full Drive with a
                # lost grant. Only definitive credential failures unbind it.
                if isinstance(exc, cloud.NoDrive) or any(reason in str(exc) for reason in
                        ("invalid_grant", "sign in again", "sign in first")):
                    self.box.auth_failed = True
                raise
            if not self.bound():
                raise PermissionError
            return result
        self.box = DriveBox(self.root, channel, key, self.inbox, token)
        self.messages = DeviceMessages(self)
        if hasattr(self.box, "progress"):
            self.box.progress = self._progress
        if hasattr(self.box, "on_foreground"):
            self.box.on_foreground = lambda stamp: self.box.reply_presence(stamp, self._active)

    def _active(self):
        try:
            return self.bound() and self._allowed()
        except Exception:
            return False

    def focus(self):
        """Sustain faster checks while the unlocked transfer panel is visible."""
        if not self._active():
            return
        now = time.monotonic()
        with self._guard:
            wake = now >= self._focus_until
            self._focus_until = now + FOCUS_LIFETIME
        if wake:
            self._inbox_wake.set()
            self.messages.wake.set()

    def focused(self):
        with self._guard:
            return time.monotonic() < self._focus_until

    def _wait_receive(self, began=None):
        # Re-evaluate a sleeping idle lane on the first focus. Repeated panel
        # requests neither start parallel GETs nor restart the poll interval.
        began = time.monotonic() if began is None else began
        while True:
            self._inbox_wake.clear()
            if self.stopped.is_set():
                return
            interval = min(FOCUS_POLL, POLL_SECONDS) if self.focused() else POLL_SECONDS
            remaining = began + interval - time.monotonic()
            if remaining <= 0 or not self._inbox_wake.wait(remaining):
                return

    def _trim(self, now):
        recent = 0
        for ident in reversed(list(self._events)):
            row = self._events[ident]
            if row["state"] != "active":
                recent += 1
                if recent > MAX_RECENT or now - row["at"] >= EVENT_LIFETIME:
                    del self._events[ident]

    def _progress(self, direction, source, name, progress, state, detail=None):
        # Neither a Drive file ID nor a channel ID is sent to the page. Both
        # worker lanes update a single in-memory row per immutable transfer.
        ident = hashlib.sha256(f"{self.channel}:{direction}:{source}".encode()).hexdigest()[:32]
        permitted = state != "done" or self._active()
        # Persist the actual collision-resolved name before exposing the done
        # event. Index I/O must never hold the progress lock or cause redelivery.
        if permitted and direction == "receive" and state == "done":
            try:
                self.recent.record(name, self._active)
            except (OSError, ValueError):
                pass
        with self._guard:
            if self.stopped.is_set():
                return
            previous = self._events.get(ident)
            if direction == "send" and state == "active" and (progress > 0 or detail == "uploading") and previous is None:
                return  # staging identity changed after drain selected the item
            if previous and previous["state"] == "done":
                return
            self._events.pop(ident, None)
            if not permitted:
                return
            if state == "failed" and previous:
                progress = previous["progress"]
            now = time.time()
            self._events[ident] = dict(id=ident, direction=direction, name=name, state=state,
                                       progress=1.0 if state == "done" else min(.99, max(0., progress)),
                                       at=now)
            if direction == "send" and state == "active":
                self._events[ident]["stage"] = "checking" if detail == "checking" else "uploading"
            elif direction == "send" and state == "failed" and detail:
                self._events[ident]["reason"] = detail
            self._trim(now)
        # A tray callback cannot block the status reader or affect a receipt.
        if direction == "receive" and state == "done" and self._active():
            try:
                self.notify(name)
            except Exception:
                pass

    def transfers(self):
        visible = self._active()
        with self._guard:
            self._trim(time.time())
            if not visible or self.stopped.is_set():
                return {"transfers": []}
            return {"transfers": [row.copy() for row in reversed(self._events.values())]}

    def bound(self):
        try:
            return (not self.stopped.is_set() and not getattr(self.box, "auth_failed", False)
                    and binding(self.root) == self.expected)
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
        bound = self.bound()
        try:
            pending = len(self._pending())
        except OSError:
            return {"driveBound": bound, "driveError": True, "drivePending": 0}
        return {"driveBound": bound, "drivePending": pending, "driveError": not bound or any(self.failed.values())}

    def publish(self, path, allowed):
        self.check()
        if not self.bound() or not allowed():
            raise PermissionError
        self.box.publish(path, lambda: self.bound() and allowed())

    def drain(self, active):
        from .phone_drive import upload_failure

        for path, item in self._pending():
            if not active():
                return
            self._progress("send", item["id"], item["name"], 0, "active", "checking")
            try:
                self.box.send(path, item["name"], active)
            except Exception as exc:
                self._progress("send", item["id"], item["name"], 0, "failed", upload_failure(exc))
                raise
            # The card is local history only. Never upload the file twice if
            # the card couldn't be recorded after a successful transfer.
            try:
                self.messages.record_file(item)
            except Exception:
                pass
            self._progress("send", item["id"], item["name"], 1, "done")
            # Only retire our staging copy, never a newer file which happens
            # to have the same basename. An interrupted upload stays queued.
            if not active():
                return
            self.check()
            if _entry(path, path.lstat()) == item:
                path.unlink()

    def start(self, allowed):
        with self._guard:
            if self._started or self.stopped.is_set():
                return
            self._started = True
            self._allowed = allowed
        active = self._active

        def run(direction):
            delay = 0
            while not self.stopped.is_set():
                began = time.monotonic()
                if direction == "receive":
                    with self._guard:
                        self._trim(time.time())  # expire names even when the panel stays closed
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
                if delay:
                    # Focus changes and subsequent drops never bypass backoff.
                    self.stopped.wait(delay)
                elif direction == "send":
                    self.wake.wait(30)
                    self.wake.clear()
                else:
                    self._wait_receive(began)

        if hasattr(self.box, "read_messages"):
            self.messages.start()
        for lane in ("receive", "send"):
            threading.Thread(target=run, args=(lane,), daemon=True, name="phone-" + lane).start()

    def clear_staging(self):
        # The incoming folder is user-owned. Only discard this pairing's
        # private index and temporary outgoing copies.
        try:
            self.messages.forget()
        except OSError:
            pass
        try:
            self.recent.forget()
        except OSError:
            pass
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
        self.messages.wake.set()
        self.wake.set()
        self._inbox_wake.set()
        with self._guard:
            self._events.clear()
            self._allowed = lambda: False
            self.notify = lambda name: None
