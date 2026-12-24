"""The reminders and calendars of a paired iPhone (ios/DeskMemory/PhoneImport.swift).

The phone reads them and writes everything into one encrypted file in the user's Google Drive, next to its
to-dos. This computer picks it up and outside.receive brings our copy up to date. Nothing goes back except
how far we got (outside.for_phone, sent with the to-dos).
"""
from __future__ import annotations

import json
import math
import re
import threading
import zlib
from datetime import datetime, timedelta

from . import mac_eventkit, outside

POLL = 5.0                  # seconds, while DeskMemory is open on the phone: someone may be waiting for it
IDLE = 300.0                # otherwise it can only be something it left there earlier
MAX_TEXT = 24 << 20         # unpacked
LIMITS = {"lists": 500, "items": 10_000, "done": 50_000, "calendars": 500, "events": outside.MAX_EVENTS}


def _some(data: dict, key: str) -> list:
    rows = data.get(key) or []
    if not isinstance(rows, list) or len(rows) > LIMITS[key]:
        raise ValueError(key)
    return rows


def _text(data: dict, key: str, limit: int = 1000) -> str:
    value = data.get(key) or ""
    if not isinstance(value, str):
        raise ValueError(key)
    return value.replace("\0", "")[:limit]


def _moment(value) -> datetime:
    if type(value) not in (int, float) or not math.isfinite(value) or not 86400 < value < 250_000_000_000:
        raise ValueError("time")
    return datetime.fromtimestamp(value)


def _day(value) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d")


def _reminder(r: dict) -> dict:
    due, clock = _text(r, "due"), _text(r, "time")
    if r.get("at") is not None:                            # set in a time zone: what that is on this computer
        due, clock = _moment(r["at"]).strftime("%Y-%m-%d %H:%M").split()
    if due:
        _day(due)
    if clock and not (due and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", clock)):
        raise ValueError("time")
    rule = r.get("repeat") if due else None
    repeat, custom = mac_eventkit.repeat_name(rule["kind"], rule["every"], sorted(rule.get("days") or []), rule.get("fancy", False)) \
        if rule else ("", False)
    return {"id": _text(r, "id"), "title": _text(r, "title", 5000), "notes": _text(r, "notes", 10_000), "due": due, "time": clock,
            "priority": mac_eventkit.priority(int(r.get("priority") or 0)), "repeat": repeat, "custom_repeat": custom,
            "url": _text(r, "url")}


def _event(e: dict, calendars: list) -> dict:
    calendar = calendars[e["cal"]]
    all_day = "day" in e
    start = _day(e["day"]) if all_day else _moment(e["start"])
    until = _day(e["last"]) + timedelta(days=1) if all_day else _moment(e["end"])
    return outside.event("iphone", _text(e, "id") + "/" + _text(calendar, "id"), _text(e, "title"), start, until, all_day,
                         calendar=_text(calendar, "name"), color=_text(calendar, "color"), place=_text(e, "place"), url=_text(e, "url"))


def read(raw: bytes) -> dict:
    """The phone's file as outside.receive takes it. ValueError if it's damaged, or from a version we don't know."""
    try:
        unpack = zlib.decompressobj(-15)                   # what Apple calls zlib has no header
        text = unpack.decompress(raw, MAX_TEXT)
        if not unpack.eof:
            raise ValueError("size")
        data = json.loads(text)
        if data["v"] != 1 or not re.fullmatch("[0-9a-f]{32}", data["id"]) or type(data["n"]) is not int:
            raise ValueError("version")
        found = {"id": data["id"], "n": data["n"], "off": data.get("off") is True, "lists": None, "events": None}
        if data.get("lists") is not None:                  # None = not allowed on the phone
            found["lists"] = [{"id": _text(x, "id"), "name": _text(x, "name"), "default": x.get("main") is True,
                               "items": [r for r in map(_reminder, _some(x, "items")) if r["id"]]} for x in _some(data, "lists")]
            found["done"] = {x for x in _some(data, "done") if isinstance(x, str)}
        if data.get("events") is not None:
            calendars = _some(data, "calendars")
            found["events"] = [_event(e, calendars) for e in _some(data, "events")]
            found["window"] = _moment(data["from"]), _moment(data["to"])
        return found
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, OSError, RecursionError, zlib.error):
        raise ValueError("Unknown import") from None


class PhoneImport:
    """Runs as long as the pairing (phone_sync.Mirror)."""

    def __init__(self, store, delivery, settings, todos):
        self.store, self.delivery, self.settings, self.todos = store, delivery, settings, todos
        self.box = delivery.box
        self.previous = None

    def start(self) -> None:
        threading.Thread(target=self._run, name="phone-import", daemon=True).start()

    def check(self) -> bool:
        """True if there was something new."""
        update = self.box.read_import(self.previous, self.delivery._active)
        if update is None:
            return False
        raw, version = update
        try:
            found = read(raw)
        except ValueError:
            self.previous = version                        # downloading it again won't help
            raise
        if not self.delivery._active():
            raise PermissionError("Inactive pairing")
        result = outside.receive(self.store, found, self.settings().ui_lang or "en")
        self.previous = version
        if result["changed"]:
            self.todos.revision += 1                       # an open To-dos page reads the list again
        self.todos.wake.set()                              # the phone waits for the answer
        return True

    def _run(self) -> None:
        rest, wait, online = 0.0, POLL, False
        while not self.delivery.stopped.wait(POLL):
            opened, online = self.box.phone_online and not online, self.box.phone_online
            rest -= POLL
            if rest > 0 and not opened or not self.delivery._active():
                continue
            try:
                self.check()
                wait = POLL if online else IDLE
            except Exception:                              # noqa: BLE001 (never print a title or an answer from Google)
                wait = POLL if opened else min(IDLE, wait * 2)
            rest = wait
