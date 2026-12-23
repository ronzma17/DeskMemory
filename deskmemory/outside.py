"""To-dos and calendar events copied from other apps, and kept up to date (Apple's Reminders and
Calendar on a Mac, Microsoft To Do and Outlook). One way only: nothing is ever written back there.

outside_events  a read-only copy of the calendars, a year back and a year ahead
outside_todos   which of our to-dos is which reminder over there. The to-do itself lives with all the
                others (diary.py): edit it, tick it, delete it like any other.
    home    the list it is in over there
    marks   what each field looked like over there last time. Only what changed THERE is copied
            again, so what you changed here stays
    mine    the to-do as it was last written from here: still the same = you haven't touched it
    state   "" | done (ticked, because it was done there) | away (not there any more, seen once) | gone

A reader (mac_eventkit.read, microsoft.read) answers
    {"state": "ok" | "denied" | "ask" (this Mac never asked you) | "signin" | "offline" | "error" | "unavailable",
     "denied": ["reminders" | "calendar"],                  the part that wasn't allowed
     "lists": [{id, name, default, items}] or None,         every list, with its open reminders
     "done": {ids that were finished there},
     "events": [...] or None,
     "window": (first, last)}                               the days those events were read for, if not all of span()
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import sys
import threading
import time
from datetime import date, datetime, timedelta

from . import diary

SCHEMA = """
CREATE TABLE IF NOT EXISTS outside_events (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    item TEXT NOT NULL,
    calendar TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    place TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    all_day INTEGER NOT NULL DEFAULT 0,
    start REAL NOT NULL,
    until REAL NOT NULL,
    day TEXT NOT NULL DEFAULT '',
    last_day TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS outside_todos (
    source TEXT NOT NULL,
    item TEXT NOT NULL,
    home TEXT NOT NULL DEFAULT '',
    day TEXT NOT NULL,
    todo TEXT NOT NULL,
    marks TEXT NOT NULL DEFAULT '{}',
    mine TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, item)
);
"""
EVENT = ("id", "source", "item", "calendar", "color", "title", "place", "url", "all_day", "start", "until", "day", "last_day")
SOURCES = ("apple", "microsoft")
CONNECTED = "outside"        # meta: {source: {"id", "since", "at", "full", "state", "denied", "lists": [the lists made for it]}}
SPAN = 365                   # days of calendar kept up to date, back and ahead
MAX_EVENTS = 20_000
PER_DAY = 300                # a day keeps 500 at most (diary.set_loops): leave room for what you add yourself
DONE_BACK = 30 * 86400       # look this far back for reminders finished on another device
FRESH = {"apple": (60, 600), "microsoft": (300, 1800)}       # read again after ... seconds: To-dos opened, in the background
_ONE = threading.Lock()      # one update at a time


# ---- what is connected -----------------------------------------------------------------------
def connections(store) -> dict:
    try:
        raw = json.loads(store.get_meta(CONNECTED) or "{}")
    except ValueError:
        raw = {}
    return {k: v for k, v in raw.items() if k in SOURCES and isinstance(v, dict)} if isinstance(raw, dict) else {}


def _connect(store, source: str, conn: dict | None) -> None:
    every = connections(store)
    every.pop(source, None)
    store.set_meta(CONNECTED, json.dumps({**every, **({source: conn} if conn else {})}, ensure_ascii=False))


def summary(store) -> dict:
    """For the page: what is connected, and how much came from it."""
    with store.lock:
        return {k: {"since": c.get("since", 0), "at": c.get("at", 0), "state": c.get("state", "ok"), "denied": c.get("denied", []),
                    "todos": store.conn.execute("SELECT COUNT(*) FROM outside_todos WHERE source = ?", (k,)).fetchone()[0],
                    "events": store.conn.execute("SELECT COUNT(DISTINCT item) FROM outside_events WHERE source = ?", (k,)).fetchone()[0]}
                for k, c in connections(store).items()}


def refresh(store, data_dir, source: str, lang: str = "en", *, connect: str = "") -> dict:
    """Read the source and bring our copy up to date. connect = the new connection's id, the first time:
    only then may the computer ask the person for permission.
    {"state", "denied", "todos": new ones, "changed": anything to draw again}"""
    if source not in SOURCES:
        raise ValueError("unknown source")
    with _ONE:
        with store.lock:
            conn = connections(store).get(source)
            waiting = {item: home for item, home in store.conn.execute(
                "SELECT item, home FROM outside_todos WHERE source = ? AND state IN ('', 'away')", (source,))}
        if not (conn or connect):
            return {"state": "off", "changed": False}
        now = datetime.now()
        full = bool(connect) or not 0 <= now.timestamp() - conn.get("full", 0) < 86400
        try:
            if source == "apple":
                if sys.platform != "darwin":
                    return {"state": "unavailable", "changed": False}
                from . import mac_eventkit
                found = mac_eventkit.read(ask=bool(connect), since=(conn or {}).get("at", now.timestamp()) - DONE_BACK)
            else:
                from . import microsoft
                found = microsoft.read(data_dir, connect or conn["id"], waiting, full)
        except Exception as e:                                        # noqa: BLE001 (tried again next time)
            print(f"[outside] {source}: {type(e).__name__}")
            found = {"state": "error"}
        with store.lock:
            now_conn = connections(store).get(source)
            if not connect and (now_conn or {}).get("id") != conn["id"]:
                if source == "microsoft":                              # stopped or deleted while we were reading,
                    microsoft.forget(data_dir, conn["id"])             # and reading leaves a new token behind
                return {"state": "off", "changed": False}
            if found["state"] != "ok":
                if now_conn and found["state"] in ("denied", "ask", "signin"):
                    _connect(store, source, {**now_conn, "state": found["state"]})
                return {"state": found["state"], "denied": found.get("denied", []), "changed": False}
            conn = {"lists": [], "since": now.timestamp(), **(now_conn or {}), "id": connect or now_conn["id"],
                    "at": now.timestamp(), "state": "ok", "denied": found.get("denied", [])}
            new, changed = 0, False
            if found.get("lists") is not None:
                new, changed = sync_todos(store, source, found["lists"], found.get("done", ()), lang, now, conn["lists"])
            if found.get("events") is not None:
                changed |= sync_events(store, source, found["events"], now, found.get("window"))
                if full:
                    conn["full"] = now.timestamp()
            _connect(store, source, conn)
        return {"state": "ok", "denied": conn["denied"], "todos": new, "changed": changed}


def stop(store, source: str) -> None:
    """No more updates. What came in stays."""
    with store.lock:
        _connect(store, source, None)


def undo(store, source: str) -> dict:
    """Take back what came from one source, except to-dos you have changed or ticked since."""
    if source not in SOURCES:
        raise ValueError("unknown source")
    with _ONE, store.lock:
        made = connections(store).get(source, {}).get("lists", [])
        days, dropped, kept = _Days(store), [], 0
        for link in _links(store, source).values():
            o = days.find(link)
            if o and _shape(o) != link["mine"]:
                kept += 1                           # still known: importing again won't add it twice
                continue
            if o:
                days.remove(link["day"], o["id"])
            dropped.append((source, link["item"]))
        days.save()
        with store.conn:
            store.conn.executemany("DELETE FROM outside_todos WHERE source = ? AND item = ?", dropped)
            store.conn.execute("DELETE FROM outside_events WHERE source = ?", (source,))
        _drop_empty(store, made)
        _connect(store, source, None)
    return {"kept": kept}


def _drop_empty(store, made: list) -> None:
    """The lists that were only made for an import go when nothing is left in them."""
    used = {o["list"] for d in diary._days_with_loops(store) for o in diary.loops(store, d)} if made else ()
    for x in made:
        if x not in used:
            diary.edit_lists(store, "delete", {"id": x})


# ---- to-dos ------------------------------------------------------------------------------------
_REPEATS = {"en": "Repeats on a custom schedule in the original app. Only the next date was imported.",
            "zh-Hans": "在原来的应用里按自定义规则重复，这里只导入了下一次的日期。",
            "zh-Hant": "在原本的 App 裡依自訂規則重複，這裡只匯入了下一次的日期。"}
# what is compared over there -> what is written here
_FIELDS = {"text": ("text",), "notes": ("notes",), "when": ("due", "time", "repeat"), "priority": ("priority",),
           "url": ("url",), "list": ("list",)}


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def _shape(o: dict) -> str:
    """Changes as soon as the person edits the to-do in any way (but not when it's only moved up or down)."""
    o = diary._clean(o)
    return _hash([o[k] for k in ("text", "who", "status", *diary.DETAILS)])


def _marks(r: dict, home: str) -> dict:
    title = r["title"].strip()
    return {"text": _hash(title), "notes": _hash([title if len(title) > 300 else "", r.get("notes", ""), bool(r.get("custom_repeat"))]),
            "when": _hash([r.get("due", ""), r.get("time", ""), r.get("repeat", "")]), "priority": r.get("priority", 0),
            "url": _hash(r.get("url", "")), "list": _hash(home)}


def _todo(r: dict, target: str, lang: str, now: datetime) -> dict:
    title, notes = r["title"].strip(), r.get("notes", "").strip()
    if len(title) > 300:                                   # nothing is lost: the whole title opens the notes
        title, notes = title[:299] + "…", (title + "\n\n" + notes).strip()
    if r.get("custom_repeat"):
        notes = (notes[:1800] + "\n\n" + _REPEATS.get(lang, _REPEATS["en"])).strip()
    return diary._clean({"text": title, "notes": notes, "due": r.get("due", ""), "time": r.get("time", ""),
                         "priority": r.get("priority", 0), "repeat": r.get("repeat", ""), "url": r.get("url", ""),
                         "list": target, "by": "you", "tidy": True, "added": now.timestamp()})


def _list_for(store, source: dict, made: list) -> str:
    """The app's own default list is our built-in one. Others go to the list with that name, made if needed."""
    if source.get("default"):
        return ""
    name = source["name"].strip()[:60]
    lists = diary.get_lists(store)
    for x in lists:
        if x["name"].casefold() == name.casefold():
            return x["id"]
    if not name or len(lists) >= 100:
        return ""
    made.append(diary.edit_lists(store, "add", {"name": name, "color": diary.LIST_COLORS[len(lists) % len(diary.LIST_COLORS)]})[-1]["id"])
    return made[-1]


def _links(store, source: str) -> dict:
    keys = ("item", "home", "day", "todo", "marks", "mine", "state")
    rows = store.conn.execute(f"SELECT {','.join(keys)} FROM outside_todos WHERE source = ?", (source,)).fetchall()
    return {r[0]: {**dict(zip(keys, r)), "marks": json.loads(r[4])} for r in rows}


class _Days:
    """The to-do lists of the days we touch: read once, written once."""

    def __init__(self, store):
        self.store, self.days, self.dirty = store, {}, set()

    def items(self, day: str) -> list:
        if day not in self.days:
            self.days[day] = diary.loops(self.store, day)
        return self.days[day]

    def find(self, link: dict) -> dict | None:
        """The linked to-do. A repeating one that was ticked here has a new copy for its next date."""
        items = self.items(link["day"])
        o = next((x for x in items if x["id"] == link["todo"]), None)
        while o and o["status"] == "done" and o["repeat"] and link["state"] != "done":
            later = [x for x in items if x["text"] == o["text"] and x["repeat"] == o["repeat"] and x["due"] > o["due"]]
            if not later:
                break
            o = min(later, key=lambda x: x["due"])
        return o

    def remove(self, day: str, todo: str) -> None:
        self.days[day] = [x for x in self.items(day) if x["id"] != todo]
        self.dirty.add(day)

    def save(self) -> None:
        for day in self.dirty:
            diary.set_loops(self.store, day, self.days[day])


def sync_todos(store, source: str, lists: list[dict], done=(), lang: str = "en", now: datetime | None = None,
               made: list | None = None) -> tuple[int, bool]:
    """(how many are new, whether anything changed)"""
    now, made = now or datetime.now(), [] if made is None else made
    links, days = _links(store, source), _Days(store)
    here = {r["id"]: (r, x) for x in lists for r in x["items"] if r["title"].strip()}
    homes = {x["id"] for x in lists}
    done = set(done) - set(here)
    was = {item: json.dumps(link, sort_keys=True) for item, link in links.items()}
    renamed, fresh = [], []
    # some apps give a reminder a new id when it moves to another list: the same words and date = the same one
    lost = {(x["marks"]["text"], x["marks"]["when"]): item for item, x in links.items()
            if item not in here and item not in done and x["state"] != "done"}
    for item, (r, home) in here.items():
        marks, link = _marks(r, home["id"]), links.get(item)
        if link is None:
            old = lost.pop((marks["text"], marks["when"]), None)
            if old is None:
                fresh.append((item, r, home, marks))
                continue
            link = links[item] = {**links.pop(old), "item": item}
            renamed.append(old)
        changed = [k for k in marks if marks[k] != link["marks"].get(k)]
        o = days.find(link)
        reopen = bool(o) and o["status"] == "done" and link["state"] == "done"
        if o and (reopen or changed and o["status"] == "open"):
            untouched = _shape(o) == link["mine"]
            want = _todo(r, _list_for(store, home, made) if "list" in changed else "", lang, now)
            o.update({f: want[f] for k in changed for f in _FIELDS[k]})
            if reopen:                                    # finished there, and open there again
                o.update(status="open", done_at=None, done_by=None, archived=False)
            if untouched:
                link["mine"] = _shape(o)
            days.dirty.add(link["day"])
        link.update(home=home["id"], marks=marks, state="", **({"todo": o["id"]} if o else {}))
    for link in list(links.values()):
        if link["item"] in here:
            continue
        if link["item"] in done:
            if link["state"] in ("", "away"):
                o = days.find(link)
                if o and o["status"] == "open":
                    untouched = _shape(o) == link["mine"]
                    o.update(status="done", done_at=now.timestamp(), done_by="you", archived=False)
                    link["todo"] = o["id"]
                    if untouched:
                        link["mine"] = _shape(o)
                    days.dirty.add(link["day"])
                link["state"] = "done"
        elif link["home"] in homes and link["state"] == "":
            link["state"] = "away"                        # maybe the app is still loading: look again next time
        elif link["home"] in homes and link["state"] == "away":
            o = days.find(link)                           # deleted there. Yours to keep if you worked on it here
            link["state"] = "gone"
            if o and o["status"] == "open" and _shape(o) == link["mine"]:
                days.remove(link["day"], o["id"])
                renamed.append(link["item"])
                del links[link["item"]]
    added = _add(store, days, links, fresh, lang, now, made)
    days.save()
    with store.conn:
        store.conn.executemany("DELETE FROM outside_todos WHERE source = ? AND item = ?", [(source, x) for x in renamed])
        store.conn.executemany(
            "INSERT OR REPLACE INTO outside_todos (source, item, home, day, todo, marks, mine, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(source, x["item"], x["home"], x["day"], x["todo"], json.dumps(x["marks"]), x["mine"], x["state"])
             for x in links.values() if json.dumps(x, sort_keys=True) != was.get(x["item"])])
    _quiet(store, added, now.timestamp())
    return len(added), bool(days.dirty)


def _add(store, days: _Days, links: dict, fresh: list, lang: str, now: datetime, made: list) -> list[tuple[str, dict]]:
    """New ones go to today, and when there are too many for one day, to the days before it."""
    day, added = date(now.year, now.month, now.day), []
    for item, r, home, marks in fresh:
        while len(days.items(day.isoformat())) >= PER_DAY:
            day -= timedelta(days=1)
        d, o = day.isoformat(), _todo(r, _list_for(store, home, made), lang, now)
        days.items(d).append(o)
        days.dirty.add(d)
        links[item] = {"item": item, "home": home["id"], "day": d, "todo": o["id"], "marks": marks, "mine": _shape(o), "state": ""}
        added.append((d, o))
    return added


def _quiet(store, added, now: float) -> None:
    """The other app already told you about the ones that are due. Don't pop them all up again."""
    alerted = json.loads(store.get_meta(diary.ALERTED) or "[]")
    late = [f"{d}/{o['id']}@{o['due']} {o['time']}" for d, o in added if o["due"]
            and 0 <= now - datetime.strptime(f"{o['due']} {o['time'] or '09:00'}", "%Y-%m-%d %H:%M").timestamp() < 86400]
    if late:
        store.set_meta(diary.ALERTED, json.dumps((alerted + late)[-500:]))


def told_there(store, o: dict) -> bool:
    """A reminder that is due pops up from Apple's own app on this Mac. Once is enough, unless its time
    was changed here."""
    if sys.platform != "darwin" or "in_min" in o or "apple" not in connections(store):
        return False
    row = store.conn.execute("SELECT marks FROM outside_todos WHERE source = 'apple' AND state = '' AND day = ? AND todo = ?",
                             (o["day"], o["id"])).fetchone()
    return bool(row) and json.loads(row[0]).get("when") == _hash([o["due"], o["time"], o["repeat"]])


# ---- calendar ------------------------------------------------------------------------------------
def span(now: datetime) -> tuple[datetime, datetime]:
    today = datetime(now.year, now.month, now.day)
    return today - timedelta(days=SPAN), today + timedelta(days=SPAN + 1)


def event(source: str, item: str, title: str, start: datetime, until: datetime, all_day: bool, *, calendar="", color="",
          place="", url="") -> dict:
    """One occurrence, in this computer's time. An all-day one has dates (until = its last day), not hours."""
    if all_day:
        until -= timedelta(seconds=1) if until > start else timedelta(0)     # until midnight = not the next day
        start = datetime(start.year, start.month, start.day)
        until = max(start, datetime(until.year, until.month, until.day))
    key = f"{source}|{item}|{start:%Y-%m-%d}" if all_day else f"{source}|{item}|{int(start.timestamp())}"
    return {"id": hashlib.sha256(key.encode()).hexdigest()[:24], "source": source, "item": item, "calendar": calendar.strip()[:100],
            "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else "", "title": title.strip()[:300],
            "place": " ".join(place.split())[:200], "url": url[:1000] if re.match(r"https?://", url or "", re.I) else "",
            "all_day": int(all_day), "start": start.timestamp(), "until": max(start, until).timestamp(),
            "day": f"{start:%Y-%m-%d}" if all_day else "", "last_day": f"{until:%Y-%m-%d}" if all_day else ""}


def sync_events(store, source: str, events: list[dict], now: datetime | None = None, window: tuple | None = None) -> bool:
    """Make our copy of those days the same as the calendars. What is further back than a year stays."""
    now = now or datetime.now()
    a, b = window or span(now)
    # not the first and the last day: another time zone or midnight could make one look deleted
    a, b = (a + timedelta(days=1)).timestamp(), (b - timedelta(days=1)).timestamp()
    if len(events) > MAX_EVENTS:
        events = sorted(events, key=lambda e: abs(e["start"] - now.timestamp()))[:MAX_EVENTS]
    new = {e["id"]: tuple(e[k] for k in EVENT) for e in events if e["title"]}
    rows = [dict(zip(EVENT, r)) for r in store.conn.execute(f"SELECT {','.join(EVENT)} FROM outside_events WHERE source = ?", (source,))]
    old = {e["id"]: tuple(e.values()) for e in rows}
    write = [row for key, row in new.items() if old.get(key) != row]
    gone = [(e["id"],) for e in rows if e["id"] not in new and e["start"] < b and e["until"] + 86400 * e["all_day"] > a]
    with store.conn:
        store.conn.executemany("DELETE FROM outside_events WHERE id = ?", gone)
        store.conn.executemany(f"INSERT OR REPLACE INTO outside_events ({','.join(EVENT)}) VALUES ({','.join('?' * len(EVENT))})", write)
    return bool(write or gone)


_FOR_PAGE = ("title", "place", "url", "calendar", "color", "all_day", "start", "until", "day", "last_day")


def _for_page(row) -> dict:
    e = dict(zip(_FOR_PAGE, row))
    if e["all_day"]:
        days, clock, end = (e["day"], e["last_day"]), "", ""
    else:
        a, b = datetime.fromtimestamp(e["start"]), datetime.fromtimestamp(e["until"])
        last = b - timedelta(seconds=1) if b > a else b                 # until midnight = not on the next day
        days, clock, end = (f"{a:%Y-%m-%d}", f"{last:%Y-%m-%d}"), f"{a:%H:%M}", f"{b:%H:%M}" if b > a else ""
    return {"title": e["title"], "place": e["place"], "url": e["url"], "calendar": e["calendar"], "color": e["color"],
            "all_day": bool(e["all_day"]), "from": days[0], "to": days[1], "time": clock, "end": end}


def between(store, first: str, last: str) -> list[dict]:
    """Every event that touches the days first..last."""
    a, b = datetime.strptime(first, "%Y-%m-%d"), datetime.strptime(last, "%Y-%m-%d") + timedelta(days=1)
    if not a < b <= a + timedelta(days=100):
        raise ValueError("invalid days")
    with store.lock:
        rows = store.conn.execute(
            f"SELECT {','.join(_FOR_PAGE)} FROM outside_events WHERE (all_day = 0 AND start < ? AND until >= ?)"
            " OR (all_day = 1 AND day <= ? AND last_day >= ?) ORDER BY all_day DESC, start, title",
            (b.timestamp(), a.timestamp(), last, first)).fetchall()
    return [e for e in map(_for_page, rows) if e["to"] >= first]


def search(store, words: str, limit: int = 50, now: float | None = None) -> list[dict]:
    """By title, place or calendar name. The nearest ones to come first, then the latest that passed."""
    like = "%" + re.sub(r"([\\%_])", r"\\\1", words.strip()) + "%"
    now = now or time.time()
    if like == "%%":
        return []
    with store.lock:
        rows = store.conn.execute(
            f"SELECT {','.join(_FOR_PAGE)} FROM outside_events WHERE title LIKE ?1 ESCAPE '\\' OR place LIKE ?1 ESCAPE '\\'"
            " OR calendar LIKE ?1 ESCAPE '\\' ORDER BY until < ?2, ABS(start - ?2) LIMIT ?3", (like, now, limit)).fetchall()
    return [_for_page(r) for r in rows]


# ---- another computer's history joins this one -----------------------------------------------------
def merge(dst, src) -> None:
    """After the to-dos themselves were merged. The same reminder imported on both computers is kept once."""
    if not src.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'outside_todos'").fetchone():
        return
    with dst.conn:
        dst.conn.executemany(f"INSERT OR IGNORE INTO outside_events ({','.join(EVENT)}) VALUES ({','.join('?' * len(EVENT))})",
                             src.conn.execute(f"SELECT {','.join(EVENT)} FROM outside_events").fetchall())
    days = _Days(dst)
    for source in SOURCES:
        here, new = _links(dst, source), []
        for item, link in _links(src, source).items():
            if item not in here:
                new.append((source, item, link["home"], link["day"], link["todo"], json.dumps(link["marks"]), link["mine"], link["state"]))
            elif (link["day"], link["todo"]) != (here[item]["day"], here[item]["todo"]):
                o = next((x for x in days.items(link["day"]) if x["id"] == link["todo"]), None)
                if o and _shape(o) == link["mine"]:
                    days.remove(link["day"], o["id"])
        with dst.conn:
            dst.conn.executemany("INSERT INTO outside_todos (source, item, home, day, todo, marks, mine, state)"
                                 " VALUES (?, ?, ?, ?, ?, ?, ?, ?)", new)
    days.save()
    theirs, ours = connections(src), connections(dst)
    _drop_empty(dst, [x for c in theirs.values() for x in c.get("lists", [])])
    dst.set_meta(CONNECTED, json.dumps({**theirs, **ours}, ensure_ascii=False))


def new_id() -> str:
    return secrets.token_hex(8)
