"""Native Drive transport for one opt-in iPhone pair.

Only opaque dm1 objects in the app-data space are addressed here. Google's
account tokens stay on each device. Recording, backup and restore don't share
the queue, the transfer key, or any mutable state with this module.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import drive
from .phone_drop import MAX_BYTES, _check_dir, _entry, _name, _write_chunk

BLOCK = 1024 * 1024
OVERHEAD = 12 + 16  # AES.GCM combined nonce, ciphertext and tag
PAGE = 100
MAX_BATCH = 8
PRESENCE_SECONDS = 35
_PRESENCE = re.compile(r"([1-9][0-9]{9,10}):([0-9a-f]{32})")
MAX_SNAPSHOT = 17 * BLOCK
MAX_CHANNEL = 2 * BLOCK
MAX_TODOS = MAX_CHANNEL
_HEX = re.compile(r"[0-9a-f]{32}")
_DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")


def _check(active):
    if not active():
        raise PermissionError("Session ended")


def _blocks(size):
    return max(1, (size + BLOCK - 1) // BLOCK)


def _wire_size(size):
    return size + OVERHEAD * _blocks(size)


def _seal(cipher, aad, plain):
    nonce = secrets.token_bytes(12)
    return nonce + cipher.encrypt(nonce, plain, aad.encode())


def _open(cipher, aad, data):
    if len(data) < OVERHEAD:
        raise ValueError("Truncated transfer")
    return cipher.decrypt(data[:12], data[12:], aad.encode())


def _description(cipher, label, name, size, ts):
    raw = json.dumps({"name": _name(name), "size": size, "ts": ts},
                     ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return base64.b64encode(_seal(cipher, label + ":meta", raw)).decode()


def _metadata(cipher, row):
    desc = row.get("description")
    if not isinstance(desc, str) or len(desc) > 2048:
        raise ValueError("Missing transfer metadata")
    data = _open(cipher, row["name"] + ":meta", base64.b64decode(desc, validate=True))
    meta = json.loads(data)
    if not isinstance(meta, dict):
        raise ValueError("Invalid transfer")
    name, size, ts = meta.get("name"), meta.get("size"), meta.get("ts")
    if (not isinstance(name, str) or type(size) is not int or not 0 <= size <= MAX_BYTES
            or type(ts) not in (int, float) or not 0 <= ts <= 32_503_680_000
            or str(row.get("size")) != str(_wire_size(size))):
        raise ValueError("Invalid transfer metadata")
    return _name(name), size


def _chunks(cipher, label, source, size, active):
    # Each chunk is bound to this pair, direction, message, position and length.
    for index in range(_blocks(size)):
        _check(active)
        length = min(BLOCK, size - index * BLOCK)
        block = source.read(length)
        if len(block) != length or (index == _blocks(size) - 1 and source.read(1)):
            raise OSError("Source changed")
        yield _seal(cipher, f"{label}:{index}:{size}", block)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        # Never forward authorization or a resumable upload to a redirect.
        return None


class _RequestFailure(drive.DriveError):
    def __init__(self, reason, code=0):
        super().__init__("Phone sync request failed", code)
        self.reason = reason


def _response_reason(exc):
    # 403 is also used for full storage and throttling. Read only a bounded
    # error body, and never pass through provider text, URLs or account data.
    if exc.code == 403:
        try:
            details = json.loads(exc.read(16384))["error"]["errors"]
            reasons = {item["reason"] for item in details}
            if "storageQuotaExceeded" in reasons:
                return "storage"
            if reasons & {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"}:
                return "rate"
        except (ValueError, TypeError, KeyError, OSError, http.client.HTTPException, RecursionError):
            pass
    if exc.code == 429:
        return "rate"
    if exc.code in (401, 403):
        return "denied"
    return "service"


def upload_failure(exc):
    if isinstance(exc, _RequestFailure):
        return exc.reason
    if isinstance(exc, (TimeoutError, ConnectionError, http.client.HTTPException)):
        return "network"
    if isinstance(exc, (FileNotFoundError, PermissionError, IsADirectoryError)):
        return "local"
    return "service"


def _http(method, url, token, data=None, headers=None):
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": "Bearer " + token, **(headers or {})})
    try:
        # Fail a stalled lookup or small upload quickly so the outbox can retry.
        # Keep the larger timeout for streaming downloads and resumable PUTs.
        small = (method == "GET" and url.startswith(drive.API + "?") or
                 method == "POST" and "uploadType=multipart" in url or
                 method == "PATCH" and "uploadType=media" in url)
        metadata_write = method in ("POST", "PATCH") and url.startswith(drive.API)
        timeout = 8 if metadata_write else 15 if small else 45
        return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 308 and method == "PUT":  # Drive resumable upload, not a redirect
            return exc
        try:
            reason = _response_reason(exc)
        finally:
            exc.close()
        raise _RequestFailure(reason, exc.code) from None
    except (OSError, http.client.HTTPException):
        raise _RequestFailure("network") from None


def _json(response):
    data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise drive.DriveError("Invalid response")
    parsed = json.loads(data)
    if not isinstance(parsed, dict):
        raise drive.DriveError("Invalid response")
    return parsed


def _session(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc not in {"www.googleapis.com", "upload.googleapis.com"}
            or not re.fullmatch(r"/upload/drive/v3/files(?:/[a-zA-Z0-9_-]+)?", parsed.path)
            or not urllib.parse.parse_qs(parsed.query).get("upload_id") or parsed.fragment):
        raise drive.DriveError("Invalid upload destination")
    return url


def _stamp(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


@contextmanager
def _source(path, maximum):
    _check_dir(path.parent)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) |
                 getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > maximum
                or not os.path.samestat(st, path.lstat()) or path.is_symlink()):
            raise ValueError("Invalid source")
        yield f, st


def _fsync_folder(folder):
    if os.name != "nt":
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class ReceiptInbox:
    """Publish completed files without overwrites, including after a crash.

    Keep this encrypted journal in the local profile.
    No network request or cloud credential is needed for local publication.
    """

    def __init__(self, root, channel, key, inbox):
        if not _HEX.fullmatch(channel) or len(key) != 32:
            raise ValueError("Invalid transfer channel")
        # Sent only after an iPhone has opened and committed this channel.
        # This optional UI signal never grants access to records or files.
        self.import_tag = hmac.digest(key, b"DeskMemory:imported:v1:" + channel.encode("ascii"),
                                      "sha256")[:16].hex()
        self.cipher = AESGCM(key)
        self.inbox = Path(inbox)
        self.receipts = Path(root) / ("phone-receipts-" + channel)

    def _write_receipt(self, path, label, state):
        data = _seal(self.cipher, label + ":receipt", json.dumps(state, ensure_ascii=False).encode())
        with tempfile.NamedTemporaryFile(dir=self.receipts, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                f.close()
                os.replace(tmp, path)
                _fsync_folder(self.receipts)
            finally:
                f.close()
                tmp.unlink(missing_ok=True)

    def _received(self, receipt, label):
        if not receipt.exists():
            return False
        if receipt.is_symlink() or receipt.stat().st_size > 4096:
            raise OSError("Invalid receipt")
        state = json.loads(_open(self.cipher, label + ":receipt", receipt.read_bytes()))
        if state == "done":
            return True
        # A process may have exited between the atomic publish and marking it
        # complete. Only the exact staged inode proves that the move succeeded.
        candidate = self.inbox / _name(state["name"])
        try:
            if _stamp(candidate.lstat()) != state["stamp"]:
                return False
        except FileNotFoundError:
            return False
        self._write_receipt(receipt, label, "done")
        return True

    def _publish_received(self, tmp, name, receipt, label, active, original):
        stamp = _stamp(tmp.lstat())
        for n in range(1000):
            _check(active)
            candidate = self.inbox / name
            if n:
                candidate = candidate.with_name(f"{candidate.stem} ({n}){candidate.suffix}")
            if candidate.exists() or candidate.is_symlink():
                continue
            self._write_receipt(receipt, label, {"name": candidate.name, "stamp": stamp})
            _check(active)
            _check_dir(self.inbox.parent)
            _check_dir(self.inbox)
            if not os.path.samestat(self.inbox.stat(), original) or _stamp(tmp.lstat()) != stamp:
                raise OSError("Transfer folder changed")
            try:
                if os.name == "nt":
                    tmp.rename(candidate)   # Windows rename never overwrites
                else:
                    os.link(tmp, candidate)
            except FileExistsError:
                continue
            _fsync_folder(self.inbox)
            self._write_receipt(receipt, label, "done")
            return candidate.name
        raise OSError("Too many duplicates")


class DriveBox(ReceiptInbox):
    """One opt-in channel. The caller schedules one inbox reader and one writer."""

    def __init__(self, root, channel, key, inbox, get_token):
        super().__init__(root, channel, key, inbox)
        self.prefix = "dm1-" + channel + "-"
        self.get_token = get_token
        self._presence = hmac.new(key, b"DeskMemory:foreground:v1:" + channel.encode("ascii"), "sha256")
        self._presence_name = self.prefix + "d-" + self._presence.hexdigest()[:32]
        self._recent = (0, 0.0, 0.0)  # last signed timestamp, monotonic and wall-clock deadlines
        self.on_foreground = lambda stamp: None
        self._desktop = hmac.new(key, b"DeskMemory:desktop:v1:" + channel.encode("ascii"), "sha256")
        self._desktop_name = self.prefix + "p-" + self._desktop.hexdigest()[:32]
        self._desktop_id = None
        self._reply_lock = threading.Lock()
        self.paired_at = 0.0  # only a *new* import may dismiss an open QR
        self._last_confirmation = self._load_pair()
        self.auth_failed = False
        self._token = None
        self._expiry = 0.0
        self._guard = threading.Lock()
        self._refresh = None
        self.progress = lambda direction, source, name, progress, state, stage=None: None
        self._next_cleanup = 0.0
        self._cursor = ""
        self._acked = {}  # a stale list page might briefly repeat a confirmed deletion

    @property
    def paired(self):
        return self._last_confirmation is not None

    def _load_pair(self):
        # Empty ID means a signed foreground signal proved the pairing.
        # Never resurrect a foreground lease or an import event on relaunch.
        try:
            _check_dir(self.receipts)
            with _source(self.receipts / "paired", 1024) as (f, _):
                value = json.loads(_open(self.cipher, self.prefix + "paired:receipt", f.read()))
            if isinstance(value, str) and (not value or _DRIVE_ID.fullmatch(value)):
                return value
        except (InvalidTag, OSError, ValueError):
            pass
        return None

    def _remember_pair(self, confirmation=""):
        if self._last_confirmation == confirmation or (self.paired and not confirmation):
            return
        self._last_confirmation = confirmation
        if confirmation:
            self.paired_at = time.time()
        try:
            self.receipts.mkdir(mode=0o700, exist_ok=True)
            _check_dir(self.receipts)
            self._write_receipt(self.receipts / "paired", self.prefix + "paired", confirmation)
        except OSError:
            pass  # UI state must never interrupt the delivery loop.

    @property
    def phone_online(self):
        """A short foreground lease, independent of the one-time import receipt."""
        _, steady_end, wall_end = self._recent
        return time.monotonic() < steady_end and time.time() < wall_end

    def _observe_presence(self, row, server_date):
        # A stale Drive page must not renew the lease. Compare the signed
        # timestamp to the server clock and use only the remaining seconds.
        desc = row.get("description")
        if not isinstance(desc, str) or str(row.get("size", 0)) != "0":
            return
        match = _PRESENCE.fullmatch(desc)
        if match is None:
            return
        raw, tag = match.groups()
        stamp = int(raw)
        if stamp <= self._recent[0]:
            return
        mac = self._presence.copy()
        mac.update(b":" + raw.encode("ascii"))
        if not hmac.compare_digest(mac.hexdigest()[:32], tag):
            return
        try:
            reference = parsedate_to_datetime(server_date).timestamp() if server_date else time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return
        age = reference - stamp
        if -5 <= age < PRESENCE_SECONDS:
            seconds = PRESENCE_SECONDS - max(0, age)
            self._recent = stamp, time.monotonic() + seconds, time.time() + seconds
            self._remember_pair()
            try:
                self.on_foreground(stamp)
            except Exception:
                pass  # A failed status light cannot interrupt a file delivery.

    def _desktop_proof(self, stamp):
        mac = self._desktop.copy()
        mac.update(b":" + str(stamp).encode("ascii"))
        return f"{stamp}:" + mac.hexdigest()[:32]

    def _advisory(self, active, method, url, **kwargs):
        # A successful inbox list already supplied a token. Do not refresh,
        # invalidate or revoke the actual transfer session for a status light.
        with self._guard:
            token = self._token if self._expiry > time.monotonic() else None
        if not token:
            raise PermissionError
        _check(active)
        return _http(method, url, token, **kwargs)

    def _write_reply(self, stamp, active):
        # The phone supplied this timestamp. Echoing it under a separate
        # domain keeps the response independent of the desktop's clock.
        fid = self._desktop_id
        if not fid:
            rows, _ = self._list(self._desktop_name, active, advisory=True)
            if rows:
                row = rows[0]
                desc = row.get("description")
                proof = _PRESENCE.fullmatch(desc) if isinstance(desc, str) else None
                if (str(row.get("size", 0)) != "0" or not proof or
                        not hmac.compare_digest(desc, self._desktop_proof(int(proof[1])))):
                    return  # Never repurpose a transfer or an unverified marker.
                fid = row["id"]
                if int(proof[1]) == stamp:
                    self._desktop_id = fid
                    return
        body = {"description": self._desktop_proof(stamp)}
        if not fid:
            body.update(name=self._desktop_name, parents=["appDataFolder"], mimeType="application/octet-stream")
        url = drive.API + ("/" + fid if fid else "") + "?fields=id"
        with self._advisory(active, "PATCH" if fid else "POST", url, data=json.dumps(body).encode(),
                            headers={"Content-Type": "application/json; charset=UTF-8"}) as response:
            saved = _json(response).get("id")
            if not isinstance(saved, str) or not _DRIVE_ID.fullmatch(saved) or (fid and saved != fid):
                raise ValueError("Invalid presence response")
            self._desktop_id = saved

    def reply_presence(self, stamp, active):
        """At most one best-effort reply per fresh phone signal, without polling."""
        if self._recent[0] != stamp or not self.phone_online or not self._reply_lock.acquire(False):
            return

        def run():
            try:
                self._write_reply(stamp, lambda: self._recent[0] == stamp and self.phone_online and active())
            except Exception:
                self._desktop_id = None  # Re-discover after deletion or a lost response.
            finally:
                self._reply_lock.release()

        try:
            threading.Thread(target=run, daemon=True, name="phone-presence").start()
        except Exception:
            self._reply_lock.release()

    def _access_token(self, active):
        # At most one lane refreshes authorization. Network I/O never owns
        # the guard. Other lanes can check cancellation while they wait.
        while True:
            _check(active)
            with self._guard:
                if self._expiry > time.monotonic():
                    return self._token
                waiting = self._refresh
                if waiting is None:
                    self._refresh = threading.Event()
                    break
            waiting.wait(1)
        try:
            token = self.get_token()
            _check(active)
            with self._guard:
                self._token = token
                self._expiry = time.monotonic() + 45 * 60
            return token
        finally:
            with self._guard:
                self._refresh.set()
                self._refresh = None

    def _call(self, active, method, url, **kwargs):
        for attempt in range(2):
            token = self._access_token(active)
            _check(active)
            try:
                return _http(method, url, token, **kwargs)
            except drive.DriveError as exc:
                if exc.code == 401 and attempt:
                    # A newly refreshed access token was also rejected.
                    self.auth_failed = True
                if exc.code != 401 or attempt:
                    raise
                with self._guard:
                    if self._token == token:
                        self._expiry = 0.0

    def _list(self, label, active, *, prefix=False, cursor="", before=None, advisory=False):
        # All labels come from validated hex IDs and fixed literals, never a user filename.
        clause = f"name {'contains' if prefix else '='} '{label}' and trashed = false"
        if before:
            clause += f" and createdTime < '{before}'"
        query = dict(spaces="appDataFolder", orderBy="createdTime" if prefix else "modifiedTime desc",
                     pageSize=PAGE if prefix else 1, q=clause,
                     fields="nextPageToken,files(id,name,size,description,createdTime,modifiedTime,version,mimeType)")
        if cursor:
            query["pageToken"] = cursor
        call = self._advisory if advisory else self._call
        with call(active, "GET", drive.API + "?" + urllib.parse.urlencode(query)) as response:
            page = _json(response)
            server_date = response.headers.get("Date")
        rows = []
        for row in page.get("files", [])[:PAGE]:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                continue
            name, fid = row["name"], row.get("id")
            if (not isinstance(fid, str) or not _DRIVE_ID.fullmatch(fid)
                    or str(row.get("mimeType", "")).startswith("application/vnd.google-apps.")):
                continue
            if prefix:
                if not name.startswith(label) or not _HEX.fullmatch(name[len(label):]):
                    continue
            elif name != label:
                continue
            if name == self._desktop_name and not advisory:
                continue  # The reply is never a candidate for file expiry.
            if name == self._presence_name:
                # Piggyback on existing inbox polling, before any slow downloads.
                # This metadata-only item is never shown, downloaded, or deleted.
                _check(active)
                self._observe_presence(row, server_date)
                continue
            rows.append(row)
        return rows, page.get("nextPageToken", "")

    def _put(self, label, size, chunks, active, *, description=None, replace_id=None, progress=None):
        meta = {"name": label}
        url = drive.UPLOAD
        if replace_id:
            url += "/" + replace_id
        else:
            meta["parents"] = ["appDataFolder"]
        if description:
            meta["description"] = description
        headers = {"Content-Type": "application/json; charset=UTF-8",
                   "X-Upload-Content-Type": "application/octet-stream",
                   "X-Upload-Content-Length": str(size)}
        with self._call(active, "PATCH" if replace_id else "POST",
                        url + "?uploadType=resumable&fields=id,name,size", data=json.dumps(meta).encode(),
                        headers=headers) as response:
            session = _session(response.headers.get("Location", ""))
        # Google requires a multiple of 256 KiB per non-final PUT. Repack sealed
        # chunks in a bounded buffer. No plaintext or ciphertext scratch copy.
        pending = bytearray()
        sent = 0
        for part in chunks:
            pending.extend(part)
            if sent + len(pending) > size:
                raise OSError("Unexpected upload length")
            while len(pending) >= 4 * BLOCK or (pending and sent + len(pending) == size):
                piece = bytes(pending[:4 * BLOCK])
                end = sent + len(piece)
                headers = {"Content-Type": "application/octet-stream",
                           "Content-Range": f"bytes {sent}-{end - 1}/{size}"}
                with self._call(active, "PUT", session, data=piece, headers=headers) as response:
                    if response.code == 308:
                        got = drive._stored(response)
                        if not sent < got <= end or got == size:
                            raise drive.DriveError("Incomplete upload")
                        del pending[:got - sent]
                        sent = got
                        if progress:
                            progress(sent / size)
                    else:
                        result = _json(response)
                        if (response.code not in (200, 201) or end != size or result.get("name") != label
                                or str(result.get("size")) != str(size) or not result.get("id")):
                            raise drive.DriveError("Unconfirmed upload")
                        return
        raise drive.DriveError("Incomplete upload")

    def publish(self, snapshot_path, active):
        """Only update the exact channel snapshot. Leave backup objects untouched."""
        label = self.prefix + "s"
        rows, _ = self._list(label, active)
        with _source(Path(snapshot_path), MAX_SNAPSHOT) as (f, st):
            if f.read(8) != b"DMSNAP1\n" or st.st_size < 41:
                raise ValueError("Invalid snapshot")
            f.seek(0)
            self._put(label, st.st_size, iter(lambda: f.read(BLOCK), b""), active,
                      replace_id=rows[0]["id"] if rows else None)

    def _channel_row(self, label, active):
        # An exact lookup must fail closed on malformed results. Treating an
        # invalid row as absent could fork one device's file on every retry.
        query = dict(spaces="appDataFolder", orderBy="modifiedTime desc", pageSize=1,
                     q=f"name = '{label}' and trashed = false",
                     fields="nextPageToken,files(id,name,size,version,mimeType)")
        with self._call(active, "GET", drive.API + "?" + urllib.parse.urlencode(query)) as response:
            page = _json(response)
        _check(active)
        rows = page.get("files")
        if rows == [] and not page.get("nextPageToken"):
            return None
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
        if (not isinstance(row, dict) or row.get("name") != label
                or not isinstance(row.get("id"), str) or not _DRIVE_ID.fullmatch(row["id"])
                or row.get("mimeType", "application/octet-stream") != "application/octet-stream"
                or not isinstance(row.get("size"), str) or not re.fullmatch(r"[1-9][0-9]{0,6}", row["size"])
                or not OVERHEAD < int(row["size"]) <= MAX_CHANNEL + OVERHEAD):
            raise drive.DriveError("Invalid channel file")
        return row

    def read_todos(self, previous, active):
        """Return the authenticated phone revision. The caller commits its marker."""
        return self._read_channel(self.prefix + "tw", previous, active)

    def read_import(self, previous, active):
        """The reminders and calendars of the phone (phone_import.py)."""
        return self._read_channel(self.prefix + "iw", previous, active)

    def read_messages(self, previous, active):
        return self._read_channel(self.prefix + "mp", previous, active)

    def _read_channel(self, label, previous, active):
        # The full, direction-specific name is also the authenticated context.
        row = self._channel_row(label, active)
        if row is None:
            return None
        revision = row.get("version")
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9]{1,20}", revision):
            raise drive.DriveError("Invalid channel revision")
        version = row["id"] + ":" + revision
        if version == previous:
            return None
        size = int(row["size"])
        with self._call(active, "GET", drive.API + "/" + row["id"] + "?alt=media") as response:
            sealed = response.read(size + 1)
            if response.code != 200 or len(sealed) != size:
                raise drive.DriveError("Incomplete channel file")
        _check(active)
        plain = _open(self.cipher, label, sealed)
        _check(active)
        return plain, version

    def write_todos(self, data: bytes, active):
        """Publish only the desktop revision, never a snapshot or inbox item."""
        self._write_channel(self.prefix + "ts", data, active)

    def write_messages(self, data: bytes, active):
        self._write_channel(self.prefix + "md", data, active)

    def _write_channel(self, label, data, active):
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_CHANNEL:
            raise ValueError("Invalid channel length")
        row = self._channel_row(label, active)
        sealed = _seal(self.cipher, label, data)
        if row is None:
            self._send_small(label, None, sealed, active)
        else:
            url = drive.UPLOAD + "/" + row["id"] + "?uploadType=media&fields=id,name,size"
            with self._call(active, "PATCH", url, data=sealed,
                            headers={"Content-Type": "application/octet-stream"}) as response:
                self._confirm_small(response, label, len(sealed), row["id"])
        _check(active)

    @staticmethod
    def _confirm_small(response, label, size, expected_id=None):
        result = _json(response)
        fid = result.get("id")
        if (response.code not in (200, 201) or not isinstance(fid, str)
                or not _DRIVE_ID.fullmatch(fid) or result.get("name") != label
                or (expected_id is not None and fid != expected_id)
                or str(result.get("size")) != str(size)):
            raise drive.DriveError("Unconfirmed upload")

    def _send_small(self, label, description, sealed, active):
        """Send one sealed block with its metadata, without a session round trip."""
        metadata = {"name": label, "parents": ["appDataFolder"], "mimeType": "application/octet-stream"}
        if description is not None:
            metadata["description"] = description
        boundary = secrets.token_hex(24)
        marker = b"--" + boundary.encode("ascii")
        body = b"".join((
            marker, b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n",
            json.dumps(metadata).encode("utf-8"), b"\r\n",
            marker, b"\r\nContent-Type: application/octet-stream\r\n\r\n",
            sealed, b"\r\n", marker, b"--\r\n",
        ))
        headers = {"Content-Type": "multipart/related; boundary=" + boundary,
                   "Content-Length": str(len(body))}
        url = drive.UPLOAD + "?uploadType=multipart&fields=id,name,size"
        with self._call(active, "POST", url, data=body, headers=headers) as response:
            self._confirm_small(response, label, len(sealed))

    def send(self, path, name, active):
        """The same immutable queue item keeps its ID across retries and restarts."""
        name = _name(name)
        with _source(Path(path), MAX_BYTES) as (f, st):
            identity = json.dumps([name, _stamp(st), st.st_ctime_ns]).encode()
            label = self.prefix + "p-" + hashlib.sha256(identity).hexdigest()[:32]
            rows, _ = self._list(label, active)
            if rows:  # the previous upload may have succeeded despite a lost response
                if _metadata(self.cipher, rows[0]) != (name, st.st_size):
                    raise ValueError("Queue identity mismatch")
                return
            description = _description(self.cipher, label, name, st.st_size, time.time())
            ident = _entry(Path(path), st)["id"]
            self.progress("send", ident, name, 0, "active", "uploading")
            chunks = _chunks(self.cipher, label, f, st.st_size, active)
            if st.st_size <= BLOCK:
                self._send_small(label, description, next(chunks), active)
                return
            self._put(label, _wire_size(st.st_size), chunks, active, description=description,
                      progress=lambda value: self.progress("send", ident, name, value, "active"))

    def _delete(self, row, active):
        try:
            with self._call(active, "DELETE", drive.API + "/" + row["id"]):
                pass
        except drive.DriveError as exc:
            if exc.code != 404:
                raise

    def _expire(self, active):
        # Only this pair's authenticated outbound transfers are temporary.
        # createdTime is assigned by Drive, not supplied by the phone's clock.
        cutoff = time.time() - 7 * 86400
        before = datetime.fromtimestamp(cutoff, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows, _ = self._list(self.prefix + "p-", active, prefix=True, before=before)
        removed = 0
        for row in rows:
            try:
                _metadata(self.cipher, row)
                created = datetime.fromisoformat(row["createdTime"])
                if created.tzinfo is None or created.timestamp() >= cutoff:
                    continue
            except (ValueError, TypeError, InvalidTag, KeyError):
                continue
            self._delete(row, active)
            removed += 1
            if removed == MAX_BATCH:
                break
        self._next_cleanup = time.monotonic() + (60 if removed == MAX_BATCH else 6 * 3600)

    def _download(self, row, name, size, receipt, active):
        if shutil.disk_usage(self.inbox).free < size + 128 * BLOCK:
            raise OSError("Storage space")
        label = row["name"]
        original = self.inbox.stat()
        with self._call(active, "GET", drive.API + "/" + row["id"] + "?alt=media") as response:
            if response.code != 200:
                raise drive.DriveError("Missing file")
            with tempfile.NamedTemporaryFile(dir=self.inbox, prefix=".dmreceive-", delete=False) as f:
                tmp = Path(f.name)
                try:
                    pending = 0
                    for index in range(_blocks(size)):
                        _check(active)
                        count = min(BLOCK, size - index * BLOCK) + OVERHEAD
                        chunk = response.read(count)
                        if len(chunk) != count:
                            raise OSError("Interrupted transfer")
                        plain = _open(self.cipher, f"{label}:{index}:{size}", chunk)
                        pending = _write_chunk(f, plain, pending, final=index + 1 == _blocks(size))
                        if index + 1 < _blocks(size):
                            self.progress("receive", label, name, (index + 1) * BLOCK / size, "active")
                    if response.read(1):
                        raise ValueError("Unexpected trailing data")
                    f.flush()
                    os.fsync(f.fileno())
                    f.close()
                    return self._publish_received(tmp, name, receipt, label, active, original)
                finally:
                    f.close()
                    tmp.unlink(missing_ok=True)

    def receive(self, active):
        """Download at most one batch. Only acknowledge durably saved files.

        Malformed entries never block a later legitimate delivery. Failed
        network operations leave the original Drive object available for retry.
        """
        prefix = self.prefix + "d-"
        try:
            rows, cursor = self._list(prefix, active, prefix=True, cursor=self._cursor)
        except drive.DriveError:
            self._cursor = ""
            raise
        count = processed = 0
        for row in rows:
            _check(active)
            # The normal queue listing carries a single metadata-only receipt.
            # No additional Google polling, user file or phone identifier.
            if (row["name"] == prefix + self.import_tag and row.get("description") == "dm-import-v1"
                    and str(row.get("size", 0)) == "0"):
                self._remember_pair(row["id"])
                try:
                    self._delete(row, active)
                except drive.DriveError:
                    pass  # A stale marker must never hold up the file queue.
                continue
            try:
                name, size = _metadata(self.cipher, row)
            except (InvalidTag, ValueError):
                continue
            _check_dir(self.inbox.parent)
            self.inbox.mkdir(mode=0o700, exist_ok=True)
            self.receipts.mkdir(mode=0o700, exist_ok=True)
            _check_dir(self.inbox)
            _check_dir(self.receipts)
            label = row["name"]
            receipt = self.receipts / label[len(prefix):]
            try:
                if label not in self._acked and not self._received(receipt, label):
                    self.progress("receive", label, name, 0, "active")
                    try:
                        saved = self._download(row, name, size, receipt, active)
                    except Exception:
                        self.progress("receive", label, name, 0, "failed")
                        raise
                    # Only receipt cleanup follows this point. An acknowledgement
                    # retry cannot report failure or notify a second time.
                    self.progress("receive", label, saved, 1, "done")
                    count += 1
            except (InvalidTag, ValueError):
                continue
            except drive.DriveError as exc:
                if exc.code == 404:       # stale list result
                    continue
                raise
            self._delete(row, active)
            self._acked[label] = True
            if len(self._acked) > 1024:
                del self._acked[next(iter(self._acked))]
            receipt.unlink(missing_ok=True)
            processed += 1
            if processed >= MAX_BATCH:
                break
        self._cursor = "" if processed else cursor
        if time.monotonic() >= self._next_cleanup:
            self._next_cleanup = time.monotonic() + 3600
            try:
                self._expire(active)
            except drive.DriveError:
                pass  # expiry retries separately, not a delivery error
        return count
