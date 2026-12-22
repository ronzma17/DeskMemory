"""Fast two-way to-dos for a single opt-in Drive pairing.

The desktop is the only writer of the projection; iOS owns a cumulative
journal. Acknowledging an operation and changing the desktop list are ONE
SQLCipher transaction. A crash anywhere, including after a Drive upload,
therefore needs neither a distributed lock nor last-writer wall clocks.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import re
import threading
import time
from contextlib import contextmanager
from datetime import date

import sqlcipher3

from . import crypto, diary
from .phone_drive import MAX_TODOS
from .phone_records import RECENT_LIMITS, _todos
from .store import Store

POLL = 3.0
IDLE = 15.0
DEBOUNCE = .45
FIELDS = {"add": {"title", "notes", "ts", "done"}, "edit": {"title", "notes"},
          "done": {"done"}, "delete": set()}


def _encode(data):
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def _journal(raw):
    if not 0 < len(raw) <= MAX_TODOS:
        raise ValueError("Invalid journal length")
    msg = json.loads(raw.decode("utf-8"))
    if (not isinstance(msg, dict) or type(msg.get("v")) is not int or msg["v"] != 1
            or not isinstance(msg.get("client"), str) or not re.fullmatch("[a-f0-9]{32}", msg["client"])
            or not isinstance(msg.get("ops"), list) or len(msg["ops"]) > 1000):
        raise ValueError("Invalid journal")
    last = None
    for op in msg["ops"]:
        if not isinstance(op, dict):
            raise ValueError("Invalid operation")
        seq, key, action = op.get("seq"), op.get("id"), op.get("action")
        if (type(seq) is not int or not 0 < seq < 2**63 or (last is not None and seq != last + 1)
                or not isinstance(action, str) or action not in FIELDS
                or set(op) - {"action", "seq", "id"} - FIELDS[action]
                or not isinstance(key, str)
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.[a-zA-Z0-9_-]{1,16}", key)):
            raise ValueError("Invalid operation fields")
        date.fromisoformat(key[:10])
        last = seq
        if action == "add" and (not re.fullmatch("[a-f0-9]{16}", key[11:])
                                or type(op.get("ts")) not in (int, float) or not 0 < op["ts"] < 253_402_300_800
                                or "title" not in op):
            raise ValueError("Invalid new to-do")
        if action == "edit" and not ({"title", "notes"} & op.keys()):
            raise ValueError("No changed fields")
        if (action == "done" or "done" in op) and type(op.get("done")) is not bool:
            raise ValueError("Invalid completion")
        for field, limit in (("title", 300), ("notes", 2000)):
            if field in op:
                s = op[field]
                if (not isinstance(s, str) or len(s) > limit or "\0" in s
                        or (field == "title" and not s.strip())):
                    raise ValueError("Invalid to-do text")
                s.encode("utf-8")  # JSON may include isolated UTF-16 surrogates
    return msg["client"], msg["ops"]


class _Batch:
    """A private connection, no migrations, no nested commits in diary helpers."""
    get_meta = Store.get_meta

    def __init__(self, conn):
        self.conn = conn

    def set_meta(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?,?)", (key, value))


@contextmanager
def _database(store):
    # Don't keep a handle open during network I/O, sleep, restore or logout.
    conn = sqlcipher3.connect(store.db_path.resolve().as_uri() + "?mode=rw", uri=True, timeout=.1)
    try:
        conn.execute(crypto.db_key_pragma(store.key))
        yield _Batch(conn)
    finally:
        conn.close()


def _apply(db, op, settings):
    day, ident = op["id"].split(".")
    rows = diary.loops(db, day)
    old = next((r for r in rows if r["id"] == ident), None)
    action = op["action"]
    if action == "add":
        if old is not None:
            raise ValueError("Conflicting to-do ID")
        if len(rows) >= 500:
            raise ValueError("Daily to-do capacity reached")
        done = op.get("done", False)
        rows.append({"id": ident, "text": op["title"], "notes": op.get("notes", ""),
                     "by": "you", "tidy": True, "added": op["ts"],
                     "status": "done" if done else "open", "done_at": op["ts"] if done else None,
                     "done_by": "you" if done else None})
        diary.set_loops(db, day, rows)
        return
    # Never re-create deleted rows or accept a hidden AI suggestion from a phone.
    if old is None or old["pending"] or (
            old["by"] == "ai" and not settings.auto_todos and old["status"] != "done"):
        return
    patch = {}
    if action == "edit":
        # Merge only the fields edited on the phone. Due dates, attachments,
        # tags, reminders and concurrent desktop edits to other fields survive.
        action = "set"
        if "title" in op:
            patch["text"] = op["title"]
        if "notes" in op:
            patch["notes"] = op["notes"]
    elif action == "done":
        if op["done"] == (old["status"] == "done"):
            return
        action = "done" if op["done"] else "undo"
        if action == "done" and old["repeat"] and old["due"] and len(rows) >= 500:
            raise ValueError("No room for next repeat")
    diary.update_loop(db, day, ident, action, item=patch, summary=False)


class TodoSync:
    def __init__(self, store, delivery, settings):
        self.store, self.delivery, self.settings = store, delivery, settings
        self.box = delivery.box
        self.key = "phone-todos-v1:" + delivery.channel
        self.wake = store.todo_changed
        self.stopped = threading.Event()
        self.flushing = threading.Event()
        self.flushed = threading.Event()
        self.thread = threading.Thread(target=self._run, name="phone-todos", daemon=True)
        self.previous = self.published = self.seen = None
        self.revision = 0
        self.failed = False

    def start(self):
        self.thread.start()

    def _active(self):
        return not self.stopped.is_set() and self.delivery._active()

    def _check(self):
        if not self._active():
            raise PermissionError("Inactive pairing")

    def _receive(self):
        update = self.box.read_todos(self.previous, self._active)
        if update is None:
            return False
        raw, version = update
        self._check()
        client, ops = _journal(raw)
        settings = self.settings()
        # Bounded transactions also give a local editor a chance between batches.
        changed = False
        for i in range(0, len(ops), 12):
            with _database(self.store) as db, self.store.lock, db.conn:
                self._check()
                db.conn.execute("BEGIN IMMEDIATE")
                acks = json.loads(db.get_meta(self.key) or "{}")
                before = high = acks.get(client, 0)
                for op in ops[i:i+12]:
                    if op["seq"] <= high:
                        continue
                    if op["seq"] != high + 1:
                        raise ValueError("Missing earlier changes")
                    _apply(db, op, settings)
                    high += 1
                if high != before:
                    acks[client] = high
                    db.set_meta(self.key, json.dumps(acks))
                    db.set_meta("todo-generation", str(int(db.get_meta("todo-generation") or 0) + 1))
                    self._check()
            if high != before:
                self.revision += 1
                self.wake.set()
                changed = True
        self.previous = version
        return changed

    def _publish(self):
        self._check()
        settings = self.settings()
        with _database(self.store) as db:
            db.conn.execute("BEGIN")
            seen = (db.get_meta("todo-generation"), settings.auto_todos)
            if self.seen == seen:
                return
            acks = json.loads(db.get_meta(self.key) or "{}")
            rows = _todos(db, settings, time.monotonic() + 5, snapshot=True, split_notes=True)
            recent = heapq.nlargest(RECENT_LIMITS["todo"], rows, key=lambda pair: pair[0])
            items = [r for _, r in recent]
            # Only the read-only detail excerpt may be shortened. Never trim
            # an editable title/notes field or acknowledge a partial journal.
            for item in items:
                item["text"] = item["text"][:1200]
            data = {"v": 1, "acks": acks, "items": items}
            digest = hashlib.sha256(_encode(data)).digest()
            if digest == self.published:
                self.seen = seen
                return
            db.conn.rollback()
            self._check()
            with db.conn:
                db.conn.execute("BEGIN IMMEDIATE")
                # Reserve before upload so neither retries nor clock rollback
                # can assign an already published revision to different data.
                rev_key = self.key + ":rev"
                data["rev"] = max(time.time_ns() // 1000, int(db.get_meta(rev_key) or 0) + 1)
                db.set_meta(rev_key, str(data["rev"]))
        payload = _encode(data)
        if len(payload) > MAX_TODOS:
            raise ValueError("To-do projection too large")
        self._check()
        self.box.write_todos(payload, self._active)
        self._check()
        self.seen, self.published = seen, digest

    def _run(self):
        last_read = float("-inf")
        retry = 0
        delay = 0
        while not self.stopped.is_set():
            woke = self.wake.wait(delay)
            self.wake.clear()
            if woke and not self.flushing.is_set():
                self.flushing.wait(DEBOUNCE)
            if self.stopped.is_set():
                break
            closing = self.flushing.is_set()
            failed = False
            try:
                # Try local changes first, including immediately on relaunch.
                # A bad / stale phone journal cannot block desktop publication.
                if self._active():
                    try:
                        self._publish()
                    except Exception:
                        failed = True
                    interval = POLL if self.box.phone_online else IDLE
                    if not closing and time.monotonic() - last_read >= interval and self._active():
                        if self._receive():
                            self._publish()
                        last_read = time.monotonic()
            except Exception:
                failed = True  # Never log a provider response or a task title.
            self.failed = failed
            if closing:
                self.flushed.set()
                return
            retry = min(60, max(POLL, retry * 2)) if failed else 0
            delay = retry or POLL

    def flush(self, timeout=2.0):
        """One bounded final attempt. The authoritative data is already durable."""
        if self.thread.is_alive() and not self.stopped.is_set():
            self.flushing.set()
            self.wake.set()
            self.flushed.wait(timeout)

    def stop(self):
        self.stopped.set()
        self.flushing.set()
        self.wake.set()
