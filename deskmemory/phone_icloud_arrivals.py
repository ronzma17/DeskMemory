"""Materialize private CloudDocuments arrivals in the user's local Drop folder.

The transfer worker only sees the paired channel. iOS publishes immutable files
using a new name on collision, including across app restarts. Bind receipts to
that name, not to a provider inode which can change on download or eviction.
"""
import hashlib
import hmac
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
from itertools import islice

from cryptography.exceptions import InvalidTag

from .phone_arrivals import Arrivals, RESCAN_SECONDS, _remote, _stamp
from .phone_delivery import _private
from .phone_drive import ReceiptInbox, _source
from .phone_drop import BLOCK, FROM_PHONE, MAX_BYTES, _check_dir, _name, _write_chunk


def _download(path):
    # Modern iCloud files are dataless; older providers use .<name>.icloud.
    # The download API takes the logical item URL in both cases.
    try:
        import objc
        from Foundation import NSFileManager, NSURL
        with objc.autorelease_pool():
            url = NSURL.fileURLWithPath_(str(path))
            ok, _ = NSFileManager.defaultManager().startDownloadingUbiquitousItemAtURL_error_(url, None)
    except Exception as exc:
        raise OSError("iCloud unavailable") from exc
    if not ok:
        raise OSError("iCloud download pending")


class CloudArrivals(Arrivals):
    def __init__(self, inbox, allowed, notify, root, channel, key):
        super().__init__(inbox, allowed, notify)
        self.destination = _private(_private(Path.home(), "DeskMemory Drop"), FROM_PHONE)
        self._box = ReceiptInbox(root, channel, key, self.destination)
        self._key = key
        self.paired_at = 0.0
        self._confirmation = self.inbox.parent / ("Imported-" + self._box.import_tag)
        self._downloads = {}
        self._known = set()

    def _event(self, ident, name, state, progress):
        with self._guard:
            if self._stop.is_set():
                return
            for prior in self._events:
                if prior["id"] == ident:
                    self._events.remove(prior)
                    break
            self._events.appendleft(dict(id=ident, mode="folder", direction="receive", name=name,
                                         progress=progress, state=state, at=time.time()))
        if state == "done" and self._active():
            try:
                self.notify(name)
            except Exception:
                pass

    def _copy(self, path, stamp, name, receipt, ident):
        _check_dir(self.destination.parent)
        _check_dir(self.destination)
        original = self.destination.stat()
        size = stamp[2]
        if shutil.disk_usage(self.destination).free < size + 128 * 1024**2:
            raise OSError("Storage space")
        with _source(path, MAX_BYTES) as (src, info):
            if stamp != _stamp(info):
                raise OSError("Source changed")
            with tempfile.NamedTemporaryFile(dir=self.destination, prefix=".dmreceive-", delete=False) as out:
                tmp = Path(out.name)
                try:
                    copied = pending = 0
                    while copied < size:
                        if not self._active():
                            raise PermissionError
                        data = src.read(min(size - copied, BLOCK))
                        if not data:
                            raise OSError("Incomplete file")
                        copied += len(data)
                        pending = _write_chunk(out, data, pending, final=copied == size)
                        self._event(ident, name, "active", min(.99, copied / size))
                    out.flush()
                    os.fsync(out.fileno())
                    out.close()
                    if stamp != _stamp(os.fstat(src.fileno())) or stamp != _stamp(path.lstat()):
                        raise OSError("Source changed")
                    return self._box._publish_received(tmp, name, receipt, ident, self._active, original)
                finally:
                    out.close()
                    tmp.unlink(missing_ok=True)

    def _receive(self, raw, now):
        placeholder = raw.startswith(".") and raw.endswith(".icloud")
        logical = raw[1:-7] if placeholder else raw
        name = _name(logical)
        ident = hmac.new(self._key, b"icloud-arrival\0" + name.encode(), hashlib.sha256).hexdigest()
        path = self.inbox / logical
        receipt = self._box.receipts / ident
        if self._box._received(receipt, ident):
            return
        info = (self.inbox / raw).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
            return
        if placeholder or _remote(info):
            if now >= self._downloads.get(logical, 0) and self._active():
                self._downloads[logical] = now + RESCAN_SECONDS
                if not path.is_symlink():
                    self._event(ident, name, "active", None)
                    _download(path)
            self._pending[raw] = None
            return
        self._downloads.pop(logical, None)
        stamp = _stamp(info)
        if stamp is None:
            return
        if not self._active():
            self._pending[raw] = None
            return
        try:
            saved = self._copy(path, stamp, name, receipt, ident)
        except OSError:
            if self._active():
                self._event(ident, name, "failed", 0.)
            raise
        self._event(ident, saved, "done", 1.)

    def _poll(self):
        if not self._active():
            return
        _check_dir(self.inbox.parent)
        # Inspect metadata only. iCloud may expose a placeholder first.
        for marker in (self._confirmation, self._confirmation.with_name("." + self._confirmation.name + ".icloud")):
            try:
                info = marker.lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                self.paired_at = max(self.paired_at, info.st_mtime)
                break
        _check_dir(self.inbox)
        info = self.inbox.lstat()
        now = time.monotonic()
        if _remote(info):
            if now >= self._rescan:
                self._rescan = now + RESCAN_SECONDS
                _download(self.inbox)
            return
        directory = info.st_dev, info.st_ino, info.st_mtime_ns
        if directory != self._directory or now >= self._rescan:
            # Include items uploaded while this computer was asleep or offline.
            # Reconcile provider changes even with an unchanged directory time.
            with os.scandir(self.inbox) as entries:
                names = {e.name for e in entries if not e.name.startswith(".") or e.name.endswith(".icloud")}
            for raw in (self._known or set()) - names:
                self._pending.pop(raw, None)
                self._downloads.pop(raw[1:-7] if raw.startswith(".") else raw, None)
            self._pending.update(dict.fromkeys(names - (self._known or set())))
            self._known, self._directory = names, directory
            self._rescan = now + RESCAN_SECONDS
        if not self._pending:
            return
        self._box.receipts.mkdir(mode=0o700, exist_ok=True)
        _check_dir(self._box.receipts)
        for raw in list(islice(self._pending, 32)):
            if not self._active():
                break
            retry = self._pending.pop(raw)
            if retry and now < retry:
                self._pending[raw] = retry
                continue
            try:
                self._receive(raw, now)
            except OSError:
                self._pending[raw] = now + RESCAN_SECONDS
            except (InvalidTag, ValueError, TypeError, KeyError):
                continue  # Don't replay an untrusted file or a corrupt receipt.
