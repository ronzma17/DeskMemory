"""Private, pair-scoped device messages, separate from AI chats and snapshots.

Each device owns one encrypted Drive file. It contains only this device's
outstanding text plus the contiguous sequence numbers durably received from
the peer. File bytes still use the existing transfer service exactly once.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import drive
from .phone_drive import MAX_CHANNEL, _check, _fsync_folder, _open, _seal, _source
from .phone_drop import _check_dir
from .phone_sync import _atomic, _json

HISTORY = 300
MAX_PENDING = 500
MAX_BYTES = 1024 * 1024
MAX_TEXT = 8192
MAX_BATCH = 100
MAX_LOCAL = 24 * MAX_BYTES  # includes JSON escape expansion for control characters
POLL = 2
IDLE = 15
_HEX = re.compile(r"[0-9a-f]{32}")


def _identifier(value):
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _valid_text(value):
    return (isinstance(value, str) and bool(value.strip()) and "\0" not in value
            and len(value.encode()) <= MAX_TEXT)


def _decode(data):
    if not 0 < len(data) <= MAX_CHANNEL:
        raise ValueError("Bad message batch size")
    batch = json.loads(data.decode("utf-8"))
    if (not isinstance(batch, dict) or type(batch.get("v")) is not int or batch["v"] != 1
            or not _identifier(batch.get("client")) or not isinstance(batch.get("acks"), dict)
            or len(batch["acks"]) > 32 or not isinstance(batch.get("items"), list)
            or len(batch["items"]) > MAX_BATCH):
        raise ValueError("Invalid envelope")
    for client, ack in batch["acks"].items():
        if not _identifier(client) or type(ack) is not int or not 0 <= ack < 2**63:
            raise ValueError("Invalid delivery receipt")
    ids, last = set(), None
    for row in batch["items"]:
        if (not isinstance(row, dict) or set(row) != {"id", "seq", "ts", "text"}
                or not _identifier(row["id"]) or row["id"] in ids
                or type(row["seq"]) is not int or not 0 < row["seq"] < 2**63
                or (last is not None and row["seq"] != last + 1)
                or type(row["ts"]) not in (float, int) or not 0 < row["ts"] < 253402300800
                or not _valid_text(row["text"])):
            raise ValueError("Invalid device message")
        ids.add(row["id"])
        last = row["seq"]
    return batch


def _pending(row):
    return row["direction"] == "send" and row["kind"] == "text" and row["state"] != "delivered"


def _envelope(state):
    items = []
    packet = {"v": 1, "client": state["client"], "acks": state["acks"], "items": items}
    size = len(_json(packet))
    for row in state["items"]:
        if _pending(row):
            item = {key: row[key] for key in ("id", "seq", "ts", "text")}
            size += len(_json(item)) + 1
            if size > MAX_CHANNEL or len(items) >= MAX_BATCH:
                break
            items.append(item)
    return packet


class DeviceMessages:
    def __init__(self, delivery):
        self.delivery = delivery
        self.path = delivery.cache / "messages.dm"
        self._label = "DeskMemory:messages:local:v1:" + delivery.channel
        self._cipher = AESGCM(delivery.key)
        self.channel = hashlib.sha256(self._label.encode()).hexdigest()[:32]
        self._lock = threading.RLock()
        self._meta = None
        self._dirty = self.path.exists()
        self._published = self._previous = None
        self.wake = threading.Event()

    def _active(self):
        return self.delivery._active() and bool(getattr(self.delivery.box, "paired", False))

    def _read(self):
        _check_dir(self.path.parent.parent)
        _check_dir(self.path.parent)
        try:
            with _source(self.path, MAX_LOCAL) as (f, _):
                state = json.loads(_open(self._cipher, self._label, f.read(MAX_LOCAL)))
        except FileNotFoundError:
            return dict(client=secrets.token_hex(16), last=0, acks={}, items=[], unread=0, revision="0")
        # A corrupt queue must never be treated as an empty queue.
        if not _identifier(state["client"]) or not isinstance(state["items"], list):
            raise ValueError("Invalid local history")
        return state

    def _cache_meta(self, state):
        self._meta = {"messageChannel": self.channel, "messageRevision": state["revision"],
                      "messageUnread": state["unread"]}

    def _save(self, state, allowed, *, read_only=False):
        if not read_only:
            # Only delivered messages and file references count towards the limit.
            rows = state["items"]
            trim = sum(not _pending(row) for row in rows) - HISTORY
            if trim > 0:
                # Prefer read messages and file receipts for eviction. The
                # last N incoming texts are unread, regardless of wall clock.
                incoming = [r["id"] for r in rows if r["direction"] == "receive"]
                unread = set(incoming[-state["unread"]:]) if state["unread"] else set()
                history = sorted((r for r in rows if not _pending(r)), key=lambda r: r["id"] in unread)
                discard = {r["id"] for r in history[:trim]}
                state["items"] = [r for r in rows if r["id"] not in discard]
            state["unread"] = min(state["unread"], sum(r["direction"] == "receive" for r in state["items"]))
            state["revision"] = secrets.token_hex(16)
        raw = _seal(self._cipher, self._label, _json(state))
        if len(raw) > MAX_LOCAL:
            raise OSError("Local history too large")
        _check_dir(self.path.parent.parent)
        _check_dir(self.path.parent)
        _atomic(self.path, raw, allowed)
        self._cache_meta(state)
        _fsync_folder(self.path.parent)

    def forget(self):
        with self._lock:
            _check_dir(self.path.parent.parent)
            _check_dir(self.path.parent)
            self.path.unlink(missing_ok=True)
            self._meta = None

    def status(self):
        if not self._active():
            return {}
        with self._lock:
            if self._meta is None:
                try:
                    self._cache_meta(self._read())
                except (OSError, ValueError, InvalidTag):
                    return {"messageChannel": self.channel, "messageRevision": "error", "messageUnread": 0}
            return self._meta.copy()

    def record_file(self, item):
        # An upload can precede the phone's first import receipt.
        active = self.delivery._active
        with self._lock:
            _check(active)
            state = self._read()
            ident = item["id"][:32]
            if any(r["id"] == ident for r in state["items"]):
                return
            state["items"].append(dict(kind="file", id=ident, ts=time.time(), direction="send",
                                       name=item["name"], size=item["size"], state="sent"))
            self._save(state, active)

    def request(self, body, allowed):
        action = body.get("action")
        if action not in ("send", "list", "read"):
            return {"error": "invalid"}
        with self._lock:
            _check(allowed)
            state = self._read()
            if action == "send":
                ident, text = body.get("id"), body.get("text")
                if not _identifier(ident) or not _valid_text(text):
                    return {"error": "invalid"}
                previous = next((r for r in state["items"] if r["id"] == ident), None)
                if previous:
                    if previous["direction"] != "send" or previous.get("text") != text:
                        return {"error": "invalid"}
                else:
                    pending = [r for r in state["items"] if _pending(r)]
                    if (len(pending) >= MAX_PENDING or
                            sum(len(r["text"].encode()) for r in pending) + len(text.encode()) > MAX_BYTES):
                        return {"error": "full"}
                    state["last"] += 1
                    state["items"].append(dict(kind="text", id=ident, ts=time.time(), seq=state["last"],
                                               direction="send", text=text, state="queued"))
                    self._save(state, allowed)
                    self._dirty = True
                self.wake.set()
            elif action == "read":
                if state["revision"] != body.get("revision"):
                    return {"error": "stale"}
                if state["unread"]:
                    state["unread"] = 0
                    self._save(state, allowed, read_only=True)
            _check(allowed)
            self._cache_meta(state)
            result = {"ok": True, **self._meta}
            if action != "read":
                result["items"] = [{k: v for k, v in row.items() if k != "seq"} for row in state["items"]]
            return result

    def _receive(self):
        change = self.delivery.box.read_messages(self._previous, self._active)
        if change is None:
            return
        data, version = change
        batch = _decode(data)
        client, rows = batch["client"], batch["items"]
        with self._lock:
            _check(self._active)
            state = self._read()
            ack = batch["acks"].get(state["client"], 0)
            if ack > state["last"] or client == state["client"]:
                raise ValueError("Unrelated receipt")
            changed = False
            for row in state["items"]:
                if _pending(row) and row["seq"] <= ack:
                    row["state"] = "delivered"
                    changed = True
            if rows:
                if client not in state["acks"] and len(state["acks"]) >= 32:
                    raise ValueError("Too many senders")
                # An installation with no journal may join mid-stream. Once
                # established, never acknowledge a gap or resurrect a replay.
                high = state["acks"].get(client, rows[0]["seq"] - 1)
                seen = {r["id"] for r in state["items"]}
                for row in rows:
                    if row["seq"] <= high:
                        continue
                    if row["seq"] != high + 1 or row["id"] in seen:
                        raise ValueError("Non-contiguous or duplicate message")
                    state["items"].append(dict(row, kind="text", direction="receive", state="delivered"))
                    seen.add(row["id"])
                    state["unread"] += 1
                    high = row["seq"]
                    changed = True
                state["acks"][client] = high
            if changed:
                self._save(state, self._active)
                self._dirty = True
            elif rows:
                # A new peer revision may be a retry after a lost receipt.
                # The version check prevents re-acking every idle poll.
                self._published = None
                self._dirty = True
            self._previous = version

    def _publish(self):
        with self._lock:
            if not self._dirty:
                return
            _check(self._active)
            state = self._read()
            packet = _envelope(state)
            data = _json(packet)
            digest = hashlib.sha256(data).digest()
            # A crash after saving an ack but before clearing Drive leaves
            # the last sent page online. Republish the empty envelope on
            # recovery, but never create a channel for file-only history.
            if digest == self._published or (not state["last"] and not packet["acks"]):
                self._dirty = False
                return
        # Never hold the journal lock or a desktop request across network I/O.
        self.delivery.box.write_messages(data, self._active)
        with self._lock:
            _check(self._active)
            current = self._read()
            if current["client"] != packet["client"]:
                return
            sent = {row["seq"] for row in packet["items"]}
            changed = False
            for row in current["items"]:
                if _pending(row) and row["seq"] in sent and row["state"] == "queued":
                    row["state"] = "sent"
                    changed = True
            if changed:
                self._save(current, self._active)
            self._published = digest
            self._dirty = _envelope(current) != packet

    def start(self):
        threading.Thread(target=self._run, name="phone-messages", daemon=True).start()

    def _exchange(self):
        try:
            self._publish()
        except drive.DriveError as exc:
            # A full Drive can still contain the receipt that will shrink the
            # outgoing batch. Keep the failed write queued for the next pass.
            if drive.is_full(exc):
                self._receive()
            raise
        self._receive()
        self._publish()

    def _run(self):
        retry = 0
        while not self.delivery.stopped.is_set():
            self.wake.clear()
            delay = POLL
            if self._active():
                try:
                    self._exchange()
                    retry = 0
                    if not self.delivery.box.phone_online and not self.delivery.focused():
                        delay = IDLE
                except Exception:
                    # Keep any failed write queued. No user text in diagnostics.
                    retry = min(60, max(2, retry * 2))
                    delay = retry
            self.wake.wait(delay)


def command(phone, body, proof):
    if phone._blocked() or not phone.api.lock.valid(proof):
        return {"error": "locked"}
    mirror = phone.mirror
    delivery = mirror.delivery
    if delivery is None:
        return {"error": "unpaired"}
    mirror.proof = proof
    messages = delivery.messages
    if body.get("channel") != messages.channel or not messages._active():
        return {"error": "unpaired"}

    def allowed():
        return (mirror.delivery is delivery and phone.api.lock.valid(proof)
                and not phone._blocked() and messages._active())

    try:
        return messages.request(body, allowed)
    except PermissionError:
        return {"error": "locked"}
    except UnicodeError:
        return {"error": "invalid"}
    except (OSError, ValueError, InvalidTag):
        return {"error": "storage"}
