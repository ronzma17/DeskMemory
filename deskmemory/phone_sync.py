"""A small, offline-first mirror. No phone code runs until explicitly enabled.

The desktop is the sole writer of DeskMemory.dmsnap. The cloud file provider
moves ciphertext. It never receives the QR key or a copy of the database key.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import busy, crypto, jobs
from .phone_drop import Drop, _check_dir
from .phone_records import PhoneRecords

CONFIG = "phone-sync-v1.dpapi"
FILE = "DeskMemory.dmsnap"
MAGIC = b"DMSNAP1\n"
FOLDER = "DeskMemory Sync"
INTERVAL = 15 * 60
LIMITS = {"chat": 100, "todo": 100, "clip": 100, "file": 400, "web": 500, "screen": 1800}
MIB = 1024 * 1024


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _qr(key):
    import qrcode
    buf = io.BytesIO()
    qrcode.make("dmsnap1:" + base64.b64encode(key).decode()).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _atomic(path, data, allowed=lambda: True):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".phone-", delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            if not allowed():
                raise PermissionError
            os.replace(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)


def _stamp(path):
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return None


def _folder_default():
    home = Path.home()
    for folder in (home / "Library/Mobile Documents/com~apple~CloudDocs", home / "iCloudDrive"):
        if folder.is_dir():
            return str(folder)
    return ""


def _shrink(record):
    record["text"] = record["text"][:12000]
    if "turns" in record:
        turns = []
        remaining = 16000
        for turn in reversed(record["turns"]):
            q = turn["q"][:min(remaining, 2000)]
            a = turn["answer"][:remaining-len(q)]
            turns.append(dict(q=q, answer=a, ts=turn["ts"]))
            remaining -= len(q) + len(a)
            if remaining < 1 or len(turns) >= 64:
                break
        record["turns"] = list(reversed(turns))
    return record


def collect(reader, allowed):
    items, images = [], {}
    spent = 0
    for kind, limit in LIMITS.items():
        if not allowed():
            raise PermissionError
        # Reserve room for every category even when many chats are very long.
        budget = {"chat": 2*MIB, "clip": MIB, "file": MIB, "todo": MIB, "web": MIB}.get(kind, 7*MIB)
        count = attempts = 0
        seen = set()
        max_images, max_attempts = (8, 12) if kind == "clip" else (40, 60)
        for i, row in enumerate(reader.recent(kind, limit)):
            if i % 64 == 0:
                if not allowed():
                    raise PermissionError
                time.sleep(0)  # yield to capture, UI and other application threads
            # A concurrent edit can move a record across a page boundary.
            # An archive containing duplicate identifiers is rejected on iOS.
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            has_image, row["image"] = row["image"], False
            size = len(_json(_shrink(row))) + 1
            if size > budget:
                continue
            budget -= size
            # Cap attempts as well as successes. A partial restore can contain
            # thousands of references whose image data isn't on disk yet.
            if has_image and count < max_images and attempts < max_attempts and spent < 1_400_000:
                attempts += 1
                if not allowed():
                    raise PermissionError
                try:
                    _, data = reader.image(kind, row["id"], True)
                except (ValueError, KeyError, FileNotFoundError):
                    pass  # retention may have removed a screenshot since the list
                else:
                    if len(data) <= 100_000 and spent + len(data) <= 1_400_000:
                        images[kind + "/" + row["id"]] = base64.b64encode(data).decode()
                        row["image"] = True
                        spent += len(data)
                        count += 1
            items.append(row)
    items.sort(key=lambda x: x["ts"], reverse=True)
    return {"items": items, "images": images}


def _chunks(payload):
    # A single json.dumps on many MiB of OCR can hold the GIL across a frame.
    # Keep just a small UTF-8 buffer and let the recorder run between chunks.
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    buf = bytearray()
    for token in encoder.iterencode(payload):
        buf.extend(token.encode())
        if len(buf) >= 64 * 1024:
            yield buf
            buf = bytearray()
            time.sleep(0)
    if buf:
        yield buf


def _digest(payload):
    digest = hashlib.sha256()
    for chunk in _chunks(payload):
        digest.update(chunk)
    return digest.digest()


def seal(payload, key):
    # Apple Compression COMPRESSION_ZLIB reads raw DEFLATE, not a zlib wrapper.
    compressor = zlib.compressobj(3, zlib.DEFLATED, -15)
    output, size = io.BytesIO(), 0
    for chunk in _chunks(payload):
        size += len(chunk)
        if size > 16 * MIB:
            raise ValueError("Snapshot size")
        output.write(compressor.compress(chunk))
    output.write(compressor.flush())
    compact = output.getvalue()
    header = MAGIC + size.to_bytes(4, "big")
    nonce = secrets.token_bytes(12)
    return header + nonce + AESGCM(key).encrypt(nonce, compact, header)


class Mirror:
    """One small export at a time. No loop when disabled, no desktop Store lock."""
    def __init__(self, root, lock, blocked):
        self.root, self.lock, self.blocked = Path(root), lock, blocked
        self.config = self.root / CONFIG
        self.guard = threading.RLock()
        self.writing = threading.Lock()
        self.worker = None
        self.generation = 0
        self.closed = False
        self.error = ""
        self.synced = 0
        self.current = None
        self.owner = None
        self.proof = ""
        self.last_seen = None
        self.last_digest = None
        self.parent = _folder_default()
        if self.config.is_file():
            try:
                saved = json.loads(crypto._unprotect(self.config.read_bytes()))
                if saved["owner"] == self._owner():
                    self.owner = saved["owner"]
                    self.parent = saved["parent"]
                    self.synced = saved["synced"]
                    self.current = bytes.fromhex(saved["key"])
                    self._schedule()
            except Exception:
                self.error = "unavailable"

    @property
    def folder(self):
        return Path(self.parent) / FOLDER

    def _owner(self):
        return hashlib.sha256((self.root / crypto.KEY_FILE).read_bytes()).hexdigest()

    def _version(self):
        return tuple(_stamp(self.root / k) for k in ("screenmemory.db", "screenmemory.db-wal",
                        "clipboard.db", "clipboard.db-wal", "settings.json", crypto.KEY_FILE))

    def _schedule(self):
        if self.worker:
            return
        self.worker = threading.Event()
        def run(stop):
            while not stop.wait(INTERVAL):
                try:
                    if not self.blocked() and not busy.busy():
                        self.refresh()
                except TimeoutError:
                    self.error = "busy"
                except Exception:
                    self.error = "unavailable"
        threading.Thread(target=run, args=(self.worker,), name="phone-sync", daemon=True).start()

    def suspend(self, forget=False):
        with self.guard:
            self.generation += 1
            if self.worker:
                self.worker.set()
                self.worker = None
            self.current = self.last_digest = self.last_seen = None
            self.error = ""
            self.synced = 0
            if forget:
                self.config.unlink(missing_ok=True)
            else:
                self.closed = True

    def _save(self, key, parent, owner, now):
        raw = _json({"key": key.hex(), "parent": parent, "owner": owner, "synced": now})
        _atomic(self.config, crypto._protect(raw))

    def refresh(self, *, parent=None, force=False):
        if not self.writing.acquire(blocking=False):
            raise TimeoutError
        try:
            with busy.background():
                self._publish(parent, force)
        finally:
            self.writing.release()

    def _publish(self, parent, force):
        generation, previous = self.generation, self.current
        initial = parent is not None
        if initial:
            parent = Path(parent).expanduser()
            if not parent.is_absolute() or not parent.is_dir():
                raise ValueError("Choose a sync folder")
            parent = str(parent.resolve())
            if Path(parent).is_relative_to(self.root.resolve()):
                raise ValueError("Private data folder")
            if previous is not None:
                raise TimeoutError
        elif previous is None:
            return
        else:
            parent = self.parent
        if self.blocked() or self.closed or jobs.running():
            raise TimeoutError
        if not self.lock.valid(self.proof):
            raise PermissionError
        folder = Path(parent) / FOLDER
        Drop(folder)
        target = folder / FILE
        known = _stamp(target)
        if known and initial:
            # Never overwrite another session's snapshot or an unrelated file.
            raise FileExistsError("Use a new folder, or move the old copy first")
        if target.is_symlink():
            raise PermissionError
        version = self._version()
        if not force and known and version == self.last_seen:
            return
        owner = self._owner()
        if previous and self.owner != owner:
            raise PermissionError("Different profile")
        key = previous or secrets.token_bytes(32)
        def active():
            return (not self.closed and self.generation == generation and self.current is previous
                    and not jobs.running() and self.lock.valid(self.proof))
        payload = collect(PhoneRecords(self.root), active)
        digest = _digest(payload)
        if known and not force and digest == self.last_digest:
            self.last_seen = version
            self.error = ""
            return
        now = time.time()
        payload.update(created=now, name=socket.gethostname()[:100], tzOffset=time.localtime().tm_gmtoff
                       if hasattr(time.localtime(), "tm_gmtoff") else -time.timezone)
        encrypted = seal(payload, key)
        with self.guard:
            if (not active() or self.blocked() or owner != self._owner()
                    or version[2:] != self._version()[2:] or _stamp(target) != known):
                raise TimeoutError
            _check_dir(folder)
            _atomic(target, encrypted, active)
            try:
                self._save(key, parent, owner, now)
            except Exception:
                if initial:
                    target.unlink(missing_ok=True)
                raise
            self.last_digest, self.last_seen = digest, version
            self.owner = owner
            self.current, self.parent, self.synced = key, parent, now
            self.error = ""
            self._schedule()

    def status(self):
        return {"parent": self.parent, "syncing": self.current is not None, "synced": self.synced,
                "syncError": self.error, "snapshotFolder": str(self.folder) if self.parent else ""}

    def command(self, body, proof):
        if not self.lock.valid(proof):
            return {"error": "locked"}
        self.proof = proof
        action = body.get("action")
        if action == "syncStop":
            self.suspend(forget=True)
        elif action == "export":
            parent = body.get("parent") or self.parent
            if not parent:
                raise ValueError("Choose a folder")
            self.refresh(parent=parent)
        elif action == "syncNow":
            self.refresh(force=True)
        if action in ("export", "syncQR") and self.current:
            return {"snapshotQR": _qr(self.current)}
        return {}


class Phone:
    """Attach to the existing desktop's authenticated control plane only."""
    def __init__(self, api):
        from .phone_live import Live
        self.api = api
        self.root = Path(api.data_dir)
        self.closed = False
        self.live = Live(self.root, Path.home() / "DeskMemory Drop")
        self.mirror = Mirror(self.root, api.lock, self._blocked)

    def _blocked(self):
        return (self.closed or self.api._restore.get("running") or self.api._switched
                or self.api._clean_status.get("running"))

    def _credentials(self):
        from .ask import RELAY_TOKEN_FILE, AI_KEY_FILE
        return tuple(_stamp(self.root / name) for name in (crypto.KEY_FILE, RELAY_TOKEN_FILE, AI_KEY_FILE))

    def command(self, body, proof):
        if self.closed or not self.api.lock.valid(proof):
            return {"error": "locked"}
        action = body.get("action")
        stamp = self._credentials()
        def active():
            return not self._blocked() and self.api.lock.valid(proof) and self._credentials() == stamp
        live = self.live.command(body if action in ("start", "stop") else {"action": "status"}, active)
        try:
            result = self.mirror.command(body, proof)
        except FileExistsError:
            result = {"error": "exists"}
        except TimeoutError:
            result = {"error": "busy"}
        except Exception:
            result = {"error": "unavailable"}
        if not self.api.lock.valid(proof) or self.closed:
            return {"error": "locked"}
        return {**live, "folder": str(self.live.folder), **self.mirror.status(), **result}

    def open_folder(self, what):
        if what == "phoneSync":
            if not self.mirror.current:
                raise ValueError("Sync disabled")
            path = self.mirror.folder
        else:
            path = Drop(self.live.folder).root
        _check_dir(path)
        return path

    def close(self, forget=False):
        self.closed = True
        self.live.stop()
        self.mirror.suspend(forget=forget)
