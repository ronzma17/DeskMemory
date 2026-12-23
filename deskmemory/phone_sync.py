"""A small, offline-first mirror. No phone code runs until explicitly enabled.

The desktop is the sole writer of DeskMemory.dmsnap. Google Drive receives
only ciphertext. It never receives the QR key or a copy of the database key.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import busy, crypto, jobs, outside
from .phone_drop import _check_dir
from .phone_records import RECENT_LIMITS, PhoneRecords

CONFIG = "phone-sync-v1.dpapi"
INTRO_SEEN = "iphone-intro-v1.seen"
# Set only after the iPhone app is live. This is the numeric App Store ID,
# never the bundle ID, Google client ID, a pairing code or a browser-provided URL.
APP_STORE_ID = ""
FILE = "DeskMemory.dmsnap"
MAGIC = b"DMSNAP1\n"
INTERVAL = 15 * 60
RESUME_DELAY = 5
RETRY_DELAY = 20
MAX_RECORDS = 3000  # Existing iPhone versions reject larger archives.
MIB = 1024 * 1024


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _qr_png(text):
    import qrcode
    buf = io.BytesIO()
    qrcode.make(text).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _qr(key, channel):
    return _qr_png(f"dmcloud1:{channel}:" + base64.b64encode(key).decode())


def _intro(root, *, include_code=False):
    if (root / INTRO_SEEN).is_file():
        return {"introPending": False}
    info = {"introPending": True}
    if include_code and APP_STORE_ID.isascii() and APP_STORE_ID.isdigit() and 8 <= len(APP_STORE_ID) <= 12:
        try:
            info["introStoreQR"] = _qr_png("https://apps.apple.com/app/id" + APP_STORE_ID)
        except Exception:
            pass  # A store image is optional. Never interrupt pairing for it.
    return info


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


def _fit_chat(row, target):
    """Keep the newest complete turns. At minimum include a readable excerpt."""
    turns = row["turns"]
    row.update(turns=[], chatTruncated=True)
    left = target - len(_json(row)) - 1
    for turn in reversed(turns):
        size = len(_json(turn)) + 1
        if size > left:
            if not row["turns"]:
                excerpt = dict(turn)
                while size > left and (excerpt["q"] or excerpt["answer"]):
                    field = "q" if len(excerpt["q"]) > len(excerpt["answer"]) else "answer"
                    excerpt[field] = excerpt[field][:len(excerpt[field]) // 2]
                    size = len(_json(excerpt)) + 1
                row["turns"].append(excerpt)
            break
        row["turns"].append(turn)
        left -= size
    row["turns"].reverse()
    return len(_json(row)) + 1


def collect(reader, allowed):
    items, images = [], {}
    spent = 0
    for kind, limit in RECENT_LIMITS.items():
        if not allowed():
            raise PermissionError
        # Reserve room for every category even when many chats are very long.
        budget = {"chat": 2*MIB, "clip": MIB, "file": MIB, "todo": MIB, "web": MIB}.get(kind, 7*MIB)
        count = attempts = 0
        seen = set()
        max_images, max_attempts = (8, 12) if kind == "clip" else (40, 60)
        rows = reader.recent(kind, min(limit, MAX_RECORDS - len(items)))
        if kind == "screen":
            # Give a handful of favorite covers priority while reserving
            # most preview slots for the latest timeline frames.
            favorites = [r for r in rows if r.get("favorite")]
            if len(favorites) > 12:
                regular = [r for r in rows if not r.get("favorite")]
                rows = favorites[:12] + regular[:40] + favorites[12:] + regular[40:]
        for i, row in enumerate(rows):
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
            if kind == "chat":
                # Reserve space for every remaining desktop conversation
                # rather than dropping older chats after one big transcript.
                target = budget - 6144 * (len(rows) - i - 1)
                if size > target:
                    size = _fit_chat(row, target)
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
    if not allowed():
        raise PermissionError
    # Include the preference in the encrypted content digest so a model-only
    # change syncs on the next regular refresh, without new polling or requests.
    return {"items": items, "images": images, "askModel": reader.ask_model()}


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
    def __init__(self, root, lock, blocked, settings=None, notify=None, store=None):
        self.store, self.todos = store, None
        self.notify = notify or (lambda name: None)
        self.settings = settings
        self.delivery = None
        self.root, self.lock, self.blocked = Path(root), lock, blocked
        self.config = self.root / CONFIG
        self.guard = threading.RLock()
        self.writing = threading.Lock()
        self.worker = None
        self.generation = 0
        self.closed = False
        self.error = ""
        self.synced = 0
        self.owner = None
        self.proof = ""
        self.last_seen = None
        self.last_digest = None
        self.reconnect_drive = False
        if self.config.is_file():
            try:
                saved = json.loads(crypto._unprotect(self.config.read_bytes()))
                if saved["owner"] == self._owner():
                    # Retire older providers in place. Don't resolve their paths,
                    # start watchers or publish any data without a Drive opt-in.
                    if "iCloudChannel" in saved or not saved.get("channel"):
                        self.reconnect_drive = True
                        return
                    from .phone_delivery import Delivery
                    key = bytes.fromhex(saved["key"])
                    synced = float(saved["synced"])
                    if not math.isfinite(synced) or synced < 0:
                        raise ValueError("Invalid sync timestamp")
                    self.delivery = Delivery(self.root, saved["channel"], key, saved["binding"], self.settings)
                    self.owner = saved["owner"]
                    self.synced = synced
                    self._schedule(resume=True)
            except Exception:
                self.error = "unavailable"

    @property
    def current(self):
        delivery = self.delivery
        return delivery.key if delivery else None

    def _owner(self):
        return hashlib.sha256((self.root / crypto.KEY_FILE).read_bytes()).hexdigest()

    def _version(self):
        return tuple(_stamp(self.root / k) for k in ("screenmemory.db", "screenmemory.db-wal",
                        "clipboard.db", "clipboard.db-wal", "settings.json", crypto.KEY_FILE))

    def _schedule(self, *, resume=False):
        if self.worker:
            return
        delivery = self.delivery

        def active():
            return (self.delivery is delivery and not self.closed and not self.blocked()
                    and self.lock.valid(self.proof) and self.owner == self._owner())

        delivery.notify = self.notify
        delivery.start(active)
        if self.store is not None and hasattr(delivery.box, "read_todos"):
            from .phone_todos import TodoSync
            self.todos = TodoSync(self.store, delivery, self.settings)
            self.todos.start()
            if hasattr(delivery.box, "read_import"):
                from .phone_import import PhoneImport
                PhoneImport(self.store, delivery, self.settings, self.todos).start()
        self.worker = threading.Event()

        def run(stop):
            # Catch up after sleep/relaunch even if nobody opens Settings.
            # On contention, back off and retry rather than skipping 15 minutes.
            delay = RESUME_DELAY if resume else INTERVAL
            retry = RETRY_DELAY
            while not stop.wait(delay):
                try:
                    if not active() or jobs.running() or busy.busy():
                        delay = RETRY_DELAY
                        continue
                    self.refresh(session=delivery)
                except TimeoutError:
                    reason = "busy"
                except Exception:
                    reason = "unavailable"
                else:
                    delay, retry = INTERVAL, RETRY_DELAY
                    continue
                with self.guard:
                    if stop.is_set() or self.delivery is not delivery:
                        return
                    self.error = reason
                delay, retry = retry, min(180, retry * 2)
        threading.Thread(target=run, args=(self.worker,), name="phone-sync", daemon=True).start()

    def suspend(self, forget=False):
        with self.guard:
            self.generation += 1
            if self.todos:
                self.todos.stop()
                self.todos = None
            if self.worker:
                self.worker.set()
                self.worker = None
            if self.delivery:
                self.delivery.stop()
                if forget:
                    self.delivery.clear_staging()
                self.delivery = None
            self.last_digest = self.last_seen = None
            self.error = ""
            self.synced = 0
            if forget:
                self.config.unlink(missing_ok=True)
                self.reconnect_drive = False
                if self.store is not None:
                    outside.stop(self.store, "iphone")     # its reminders and calendars. Pairing again starts over
            else:
                self.closed = True

    def _save(self, owner, now, delivery):
        # The empty parent field lets earlier Drive builds reopen this session.
        raw = _json(dict(key=delivery.key.hex(), parent="", owner=owner, synced=now,
                         channel=delivery.channel, binding=delivery.expected))
        _atomic(self.config, crypto._protect(raw))

    def refresh(self, *, force=False, start=False, session=None):
        if not self.writing.acquire(blocking=False):
            raise TimeoutError
        try:
            with busy.background():
                self._publish(force, start, session)
        finally:
            self.writing.release()

    def _publish(self, force, start, session):
        generation, previous = self.generation, self.delivery
        if session is not None and session is not previous:
            return
        if start and previous is not None:
            raise TimeoutError
        if self.blocked() or self.closed or jobs.running():
            raise TimeoutError
        if not self.lock.valid(self.proof):
            raise PermissionError
        if start:
            if not self.settings:
                raise TimeoutError
            from .phone_delivery import Delivery, binding
            delivery = Delivery(self.root, secrets.token_hex(16), secrets.token_bytes(32),
                                binding(self.root), self.settings)
        elif previous is None:
            return
        else:
            delivery = previous

        def active():
            return (not self.closed and self.generation == generation and self.delivery is previous
                    and not jobs.running() and self.lock.valid(self.proof))

        if not active() or self.blocked():
            raise TimeoutError
        owner = self._owner()
        if not delivery.bound() or (previous and self.owner != owner):
            raise PermissionError("Different profile")
        delivery.check()
        target = delivery.folder / FILE
        known = _stamp(target)
        if known and start:
            raise FileExistsError("Different session")
        if target.is_symlink():
            raise PermissionError
        version = self._version()
        if not force and known and version == self.last_seen:
            self.error = ""
            return
        payload = collect(PhoneRecords(self.root), active)
        digest = _digest(payload)
        if known and not force and digest == self.last_digest:
            self.last_seen = version
            self.error = ""
            return
        now = time.time()
        payload.update(created=now, name=socket.gethostname()[:100], tzOffset=time.localtime().tm_gmtoff
                       if hasattr(time.localtime(), "tm_gmtoff") else -time.timezone)
        encrypted = seal(payload, delivery.key)

        def unchanged():
            return (active() and not self.blocked() and owner == self._owner()
                    and version[2:] == self._version()[2:] and _stamp(target) == known)

        # Never wait on Google while holding the UI/teardown guard. A failed
        # publish must leave the previous profile and last sync time intact.
        if not unchanged():
            raise TimeoutError
        with tempfile.TemporaryDirectory(dir=delivery.cache) as tmp:
            staged = Path(tmp) / FILE
            _atomic(staged, encrypted, active)
            delivery.publish(staged, unchanged)
        with self.guard:
            if not unchanged() or not delivery.bound():
                raise TimeoutError
            _check_dir(delivery.folder)
            _atomic(target, encrypted, active)
            try:
                self._save(owner, now, delivery)
            except Exception:
                if start:
                    target.unlink(missing_ok=True)
                raise
            self.last_digest, self.last_seen = digest, version
            self.owner, self.synced = owner, now
            self.delivery = delivery
            self.reconnect_drive = False
            self.error = ""
            self._schedule()

    def progress(self):
        delivery = self.delivery
        # Presence only comes from the current unlocked Drive worker. No
        # provider requests or guesses based on pairing time in this path.
        active = bool(delivery and delivery._active())
        online = bool(active and getattr(delivery.box, "phone_online", False))
        todos = self.todos if active else None
        return {"synced": self.synced, "nativeDrive": delivery is not None,
                **({"loopsRevision": todos.revision, "todoSyncError": todos.failed} if todos else {}),
                **(delivery.messages.status() if active and hasattr(delivery, "messages") else {}),
                "phoneOnline": online, "reconnectDrive": self.reconnect_drive,
                "paired": bool(active and getattr(delivery.box, "paired", False)),
                "pairedAt": getattr(delivery.box, "paired_at", 0) if active and not self.error else 0,
                "syncError": self.error, "syncBusy": self.writing.locked(),
                **(delivery.status() if delivery else {"driveBound": False})}

    def status(self):
        delivery = self.delivery
        return {"parent": "", "syncing": delivery is not None,
                "snapshotFolder": str(delivery.inbox) if delivery else "", **self.progress()}

    def command(self, body, proof):
        if not self.lock.valid(proof):
            return {"error": "locked"}
        self.proof = proof
        action = body.get("action")
        if action == "syncStop":
            self.suspend(forget=True)
        elif action == "driveStart":
            self.refresh(start=True)
        elif action == "syncNow":
            if self.todos:
                self.todos.wake.set()
            self.refresh(force=True)
        if action in ("driveStart", "syncQR"):
            with self.guard:
                delivery = self.delivery
                if not delivery or not self.lock.valid(proof) or not delivery._active():
                    raise PermissionError
                return {"snapshotQR": _qr(delivery.key, delivery.channel)}
        return {}


class Phone:
    """Control Google Drive pairing through the desktop's authenticated local UI."""
    def __init__(self, api):
        self.api = api
        self.root = Path(api.data_dir)
        self.closed = False
        self.mirror = Mirror(self.root, api.lock, self._blocked, api._settings,
                             self._received, getattr(api, "store", None))

    def _received(self, _name):
        # Tray notices never include file names or paths.
        notify = getattr(getattr(self.api, "recorder", None), "phone_received", None)
        if notify and not self._blocked():
            notify()

    def transfers(self, proof, *, focused=True):
        """Read a bounded event buffer without waiting for Drive."""
        empty = {"active": False, "transfers": [], "phoneOnline": False, "paired": False, "driveBound": False}
        if self._blocked() or not self.api.lock.valid(proof):
            return empty
        mirror = self.mirror
        delivery = mirror.delivery
        if not delivery:
            return empty
        mirror.proof = proof
        if focused:
            delivery.focus()
        rows = [dict(event, mode="drive") for event in delivery.transfers()["transfers"]]
        progress = mirror.progress()
        if self._blocked() or not self.api.lock.valid(proof) or delivery is not mirror.delivery:
            return empty
        return {"active": True, "transfers": rows, **progress}

    def _blocked(self):
        return (self.closed or self.api._restore.get("running") or self.api._switched
                or self.api._clean_status.get("running"))

    def _credentials(self):
        from .ask import RELAY_TOKEN_FILE
        from .cloud import REFRESH_FILE
        return tuple(_stamp(self.root / name) for name in (crypto.KEY_FILE, RELAY_TOKEN_FILE, REFRESH_FILE))

    def send_target(self, mode, proof):
        if self._blocked() or not self.api.lock.valid(proof):
            raise PermissionError
        mirror = self.mirror
        delivery = mirror.delivery
        if mode != "drive" or not delivery:
            raise ValueError("Unpaired")
        previous = self._credentials()
        mirror.proof = proof

        def allowed():
            if (self._blocked() or self._credentials() != previous or not self.api.lock.valid(proof)
                    or mirror.delivery is not delivery or not delivery._active()):
                return False
            _check_dir(delivery.folder)
            _check_dir(delivery.outgoing)
            return True
        if not allowed():
            raise PermissionError
        return delivery.outgoing, allowed

    def sent(self, mode):
        delivery = self.mirror.delivery
        if mode == "drive" and delivery:
            delivery.wake.set()

    def command(self, body, proof):
        if self.closed or not self.api.lock.valid(proof):
            return {"error": "locked"}
        action = body.get("action")
        if action == "introSeen":
            # Webview storage can change when the loopback port changes. Keep
            # this preference with the desktop profile, independent of pairing.
            try:
                _atomic(self.root / INTRO_SEEN, b"1", lambda: not self._blocked() and self.api.lock.valid(proof))
            except PermissionError:
                return {"error": "locked"}
            except OSError:
                return {"error": "storage"}
            return {"ok": True}
        if action not in ("status", "driveStart", "syncNow", "syncStop", "syncQR"):
            return {"error": "unsupported"}
        from .cloud import REFRESH_FILE
        drive_ready = (self.root / REFRESH_FILE).is_file()
        try:
            if action == "driveStart":
                generation = self.mirror.generation
                stamp = self._credentials()
                if self._blocked() or not self.api.lock.valid(proof):
                    raise PermissionError
                if self.mirror.current:
                    raise TimeoutError
                from . import cloud
                try:
                    valid = drive_ready and cloud.has_drive(self.root, self.api._settings())
                except cloud.CloudError as exc:
                    # Revocation leaves a file behind. Only prompt for a new
                    # grant on an authorization error, never on network failure.
                    if "invalid_grant" not in str(exc):
                        raise
                    valid = False
                if self._blocked() or not self.api.lock.valid(proof) or self._credentials() != stamp:
                    raise PermissionError
                if self.mirror.generation != generation:
                    raise TimeoutError
                if not valid:
                    return {**self.mirror.status(), "driveReady": False, "error": "drive_auth"}
            result = self.mirror.command(body, proof)
            if action == "status":
                result.update(_intro(self.root, include_code=body.get("intro") is True))
        except FileExistsError:
            result = {"error": "exists"}
        except TimeoutError:
            result = {"error": "busy"}
        except Exception:
            result = {"error": "unavailable"}
        if not self.api.lock.valid(proof) or self.closed:
            return {"error": "locked"}
        return {"driveReady": drive_ready, **self.mirror.status(), **result}

    def received_folder(self, mode, proof):
        delivery = self.mirror.delivery
        if mode != "drive" or not delivery or not self.api.lock.valid(proof) or self._blocked():
            raise PermissionError
        self.mirror.proof = proof
        if not delivery._active():
            raise PermissionError
        _check_dir(delivery.inbox.parent)
        _check_dir(delivery.inbox)
        return delivery.inbox

    def open_folder(self, what):
        if what not in ("phoneSync", "phoneSyncReceived") or not self.mirror.delivery:
            raise ValueError("Sync disabled")
        return self.received_folder("drive", self.mirror.proof)

    def close(self, forget=False):
        self.closed = True
        self.mirror.suspend(forget=forget)
