"""Projects: chats that belong together, with a goal, instructions, files and settings they share.

Everything is in two tables of their own. An older version of the app (on your other computer, or the one a
backup is restored to) doesn't know them. It shows a project's chats among the others and changes nothing here.

projects       one row each. data: name, icon, color, goal, rules (the instructions), how its chats answer unless
               they say otherwise (model, effort, web, records, memory), main (its main chat), ...
project_items  what belongs to one. kind "chat": id is the chat's own, data holds what is set for this chat alone.
               "file", "memory" and "task" have ids of their own. project "": taken out again.
               "job": what a chat still has to do for the main chat (team.py). It belongs to this computer alone.

The later change of a row wins when two computers are merged, also when that change was deleting it ("gone").

What the AI gets with each question of such a chat is in brief(). server/memory_scope.py: project_parts puts that
into words. Longer files it reads through look(), here on this computer.
"""
from __future__ import annotations

import calendar
import functools
import json
import math
import re
import secrets
import time
from datetime import datetime, timedelta

from server import memory_scope as scope

from . import memories, past_chats
from .redact import redact_for_ai

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_items (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    kind TEXT NOT NULL,
    updated REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_project_items ON project_items(project);
""" + "".join(f"""CREATE TRIGGER IF NOT EXISTS changed_{table}_{what.lower()} AFTER {what} ON {table} BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
""" for table in ("projects", "project_items") for what in ("INSERT", "UPDATE", "DELETE"))   # the cloud backup goes up soon

RULES = 16_000             # characters of instructions, for a project and for one chat
NOTIFY = ("all", "need", "off")
# How a chat answers. None: the chat goes with its project, the project with the app.
ANSWERS = {"model": "", "effort": "", "web": True, "records": True, "memory": True}
_TEXT = {"name": 80, "goal": 300, "rules": RULES, "icon": 20, "model": 60, "task": 4000}
_FLAGS = ("web", "records", "memory", "own", "ask_first", "sum_up", "resume", "paused")
PROJECT = {"name": "", "icon": "folder", "color": "#bb8aff", "goal": "", "rules": "", **ANSWERS, "main": "", "main_model": "",
           "own": False, "ask_first": False, "sum_up": True, "resume": True, "notify": "need", "paused": False,
           "pin": 0, "archived": 0}
CHAT = {"rules": "", **dict.fromkeys(ANSWERS), "seen": 0, "done": 0, "failed": 0, "asks": False,
        "part": False, "told": 0}      # the main chat began it, and has heard what came of it
SET = ("rules", *ANSWERS)  # what the user sets for one chat. The rest is how far they are with it
IDLE = 7 * 86400           # a chat nobody has touched for a week is with the finished ones
MAIN = {"en": "Main chat", "zh-Hans": "主对话", "zh-Hant": "主對話"}
STATES = {"ask": ("ask", "yes", "points", "failed"), "new": ("new",), "busy": ("busy", "line")}       # what the list of projects counts


def _alone(f):
    """One thread at a time: all of them share the store's connection. The lock may be held already."""
    @functools.wraps(f)
    def run(store, *args, **more):
        with store.lock:
            return f(store, *args, **more)
    return run


def _checked(changes: dict, known: dict) -> dict:
    """Only what a project (or a chat in one) has, in the form it has it."""
    out = {}
    for key, value in changes.items():
        if key not in known:
            raise ValueError(f"unknown setting: {str(key)[:20]}")
        if value is None and known[key] is None:
            out[key] = None
        elif key in ("model", "main_model"):
            out[key] = str(value or "")[:60]
        elif key == "effort":
            out[key] = value if value in scope.EFFORTS else ""
        elif key == "notify":
            out[key] = value if value in NOTIFY else "need"
        elif key == "color":
            out[key] = value if re.fullmatch(r"#[0-9a-f]{6}", str(value)) else PROJECT["color"]
        elif key in _TEXT:
            text = str(value or "").replace("\0", "").strip()
            out[key] = (text if key in ("rules", "task") else " ".join(text.split()))[:_TEXT[key]]
        elif key in _FLAGS or key in ("asks", "part"):
            out[key] = bool(value)
        else:                                  # when it was pinned, seen, finished, archived, told
            out[key] = time.time() if value is True else float(value or 0)
    return out


def _project(row) -> dict:
    return {**PROJECT, **json.loads(row[3]), "id": row[0], "created": row[1], "updated": row[2]}


@_alone
def get(store, id: str) -> dict | None:
    row = store.conn.execute("SELECT id, created, updated, data FROM projects WHERE id = ?", (id,)).fetchone()
    found = _project(row) if row else {}
    return found if found and not found.get("gone") else None


@_alone
def every(store) -> list[dict]:
    """The pinned ones first, in the order the user gave them, then the one that was changed last."""
    found = [_project(r) for r in store.conn.execute("SELECT id, created, updated, data FROM projects")]
    return sorted((p for p in found if not p.get("gone")), key=lambda p: (not p["pin"], p["pin"] or -p["updated"]))


@_alone
def _save(store, id: str, data: dict) -> None:
    now, words = time.time(), json.dumps(data, ensure_ascii=False)
    with store.conn:                                  # no upsert: the trigger on it couldn't replace its row in meta
        if not store.conn.execute("UPDATE projects SET updated = ?, data = ? WHERE id = ?", (now, words, id)).rowcount:
            store.conn.execute("INSERT INTO projects (id, created, updated, data) VALUES (?, ?, ?, ?)", (id, now, now, words))


def _own(project: dict) -> dict:
    return {k: v for k, v in project.items() if k not in ("id", "created", "updated")}


@_alone
def add(store, given: dict) -> dict:
    data = {**PROJECT, **_checked(given, PROJECT)}
    if not data["name"]:
        raise ValueError("a project needs a name")
    id, data["main"] = new_id(), new_id()
    _save(store, id, data)
    put(store, data["main"], id, "chat")
    return get(store, id)


@_alone
def change(store, id: str, changes: dict) -> dict:
    project = get(store, id)
    if not project:
        raise ValueError("no such project")
    data = {**_own(project), **_checked(changes, PROJECT)}
    if not data["name"]:
        raise ValueError("a project needs a name")
    _save(store, id, data)
    return get(store, id)


@_alone
def remove(store, id: str) -> list[str]:
    """Returns its chats. They are among the others again, unless the caller deletes them."""
    if not get(store, id):
        return []
    chats = [x["id"] for x in items(store, id, "chat")]
    with store.conn:
        store.conn.execute("DELETE FROM project_items WHERE project = ? AND kind = 'job'", (id,))
        store.conn.execute("UPDATE project_items SET project = '', updated = ?, data = '{\"gone\": true}' WHERE project = ?",
                           (time.time(), id))
    _save(store, id, {"gone": True})                  # its words are gone, too. The row tells the other computers
    return chats


# ---- what belongs to a project
def new_id() -> str:
    """Like the page's own: ten letters and digits."""
    return "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(10))


@_alone
def item(store, id: str) -> dict | None:
    row = store.conn.execute("SELECT id, project, kind, updated, data FROM project_items WHERE id = ? AND project <> ''",
                             (id,)).fetchone()
    return _item(row) if row else None


def _item(row) -> dict:
    return {**(CHAT if row[2] == "chat" else {}), **json.loads(row[4]), "id": row[0], "project": row[1], "kind": row[2],
            "updated": row[3]}


@_alone
def items(store, project: str = "", kind: str = "") -> list[dict]:
    """Not those of a project that another computer has deleted meanwhile."""
    there = {p["id"] for p in every(store)}
    return [_item(r) for r in store.conn.execute(
        "SELECT id, project, kind, updated, data FROM project_items WHERE project <> ''"
        + (" AND project = ?" if project else "") + (" AND kind = ?" if kind else ""),
        [x for x in (project, kind) if x]) if r[1] in there]


@_alone
def put(store, id: str, project: str, kind: str, data: dict | None = None) -> None:
    now, words = time.time(), json.dumps(data or {}, ensure_ascii=False)
    with store.conn:
        if not store.conn.execute("UPDATE project_items SET project = ?, kind = ?, updated = ?, data = ? WHERE id = ?",
                                  (project, kind, now, words, id)).rowcount:
            store.conn.execute("INSERT INTO project_items (id, project, kind, updated, data) VALUES (?, ?, ?, ?, ?)",
                               (id, project, kind, now, words))


def _data(found: dict | None) -> dict:
    return {k: v for k, v in (found or {}).items() if k not in ("id", "project", "kind", "updated")}


@_alone
def move(store, chat: str, project: str) -> None:
    """Into a project, or out of it (""). What was set for the chat stays with it in another project."""
    if project and not get(store, project):
        raise ValueError("no such project")
    found = item(store, chat)
    if found and (get(store, found["project"]) or {}).get("main") == chat:
        raise ValueError("the main chat stays")
    if project:
        put(store, chat, project, "chat", {**_data(found), "seen": time.time()})
    elif found:
        leave(store, chat)


@_alone
def leave(store, id: str) -> None:
    """A chat, a file or a task that belongs to no project any more. The row stays, for the other computers."""
    with store.conn:
        store.conn.execute("UPDATE project_items SET project = '', updated = ?, data = '{\"gone\": true}' WHERE id = ?", (time.time(), id))


@_alone
def update(store, id: str, **new) -> None:
    """What the app itself notes about a job or a task, which may be gone by now."""
    if found := item(store, id):
        put(store, id, found["project"], found["kind"], {**_data(found), **new})


@_alone
def erase(store, id: str) -> None:
    """A job that is done. No other computer knows of it."""
    with store.conn:
        store.conn.execute("DELETE FROM project_items WHERE id = ? AND kind = 'job'", (id,))


@_alone
def set_chat(store, chat: str, changes: dict) -> dict:
    found = item(store, chat)
    if not found or found["kind"] != "chat" or not get(store, found["project"]):
        raise ValueError("this chat is not in a project")
    put(store, chat, found["project"], "chat", {**_data(found), **_checked(changes, CHAT)})
    return item(store, chat)


@_alone
def note(store, chat: str, **how) -> None:
    """What the app itself finds out about a chat, which may have left its project meanwhile."""
    found = item(store, chat)
    new = {k: v for k, v in _checked(how, CHAT).items() if found and found["kind"] == "chat" and found[k] != v}
    if new:
        put(store, chat, found["project"], "chat", {**_data(found), **new})


@_alone
def answers(store, chat: str) -> dict | None:
    """How this chat is to answer: what is set for it, else for its project. None: it is in no project."""
    found = item(store, chat) if chat else None
    project = get(store, found["project"]) if found else None
    if not project:
        return None
    out = {key: project[key] if found[key] is None else found[key] for key in ANSWERS}
    if chat == project["main"] and found["model"] is None:
        out["model"] = project["main_model"] or project["model"]
    return {**out, "project": project, "chat": found, "main": chat == project["main"]}


def state(chat: dict, updated: float, busy: bool, now: float | None = None, job: str = "") -> str:
    """Where a chat stands in the list of its project. job: the state of what it has to do for the main chat (team.py)."""
    if busy:
        return "busy"
    if job in ("yes", "line", "points"):
        return job
    idle = max(updated, chat["seen"]) < (now or time.time()) - IDLE
    if chat["asks"] and (job or not idle):     # the main chat waits for what comes of it, however long it takes
        return "ask"
    if chat["done"] >= updated or idle:
        return "done"
    if chat["failed"] >= updated:              # and nothing has happened there since
        return "failed"
    return "new" if updated > chat["seen"] else ""


# ---- files: what every chat of the project can use. An upload is known by its name, size and time, because the
# library numbers them anew when two computers are merged. A note keeps its text here
WHOLE = 2000               # tokens: files as short as this, all of them together, go along with every question
PASSAGE = 600              # characters of a file in one search result
FOUND = 5                  # results: with their names they fit into ask.MAX_RESULT_CHARS


@_alone
def add_file(store, project: str, given: dict) -> str:
    name, text = str(given.get("name", "")).replace("\0", "").strip()[:260], str(given.get("text", "")).strip()[:200_000]
    if not get(store, project) or not (name or text):
        raise ValueError("nothing to add")
    data = {"name": name or " ".join(text.split())[:40], "at": time.time()}
    data |= {"text": text, "size": len(text.encode())} if text else {
        "size": int(given.get("size") or 0), "ts": round(float(given.get("ts") or 0))}
    id = str(given.get("id") or "")
    old = item(store, id) if id else None
    if old and (old["project"] != project or old["kind"] != "file"):
        raise ValueError("no such file")
    put(store, id if old else (id := new_id()), project, "file", {**_data(old), **data})
    return id


def _words(store, file: dict) -> str | None:
    """What a file says. None: it is gone from the library, or not on this computer."""
    from . import uploads
    if "text" in file:
        return file["text"]
    uploads.ensure(store)
    row = store.conn.execute("SELECT text FROM uploads WHERE name = ? AND size = ? AND ABS(ts - ?) < 1 ORDER BY id DESC",
                             (file["name"], file["size"], file["ts"])).fetchone()
    if row:
        return row[0] or ""
    shot = store.conn.execute("SELECT id FROM captures WHERE app = ? AND window_title = ? AND ABS(ts - ?) < 1 ORDER BY id DESC",
                              (uploads.UPLOAD_APP, file["name"][:200], file["ts"])).fetchone()
    return store.capture_text(shot[0]) if shot else None


@_alone
def texts(store, project: str) -> list[tuple[str, str]]:
    """(name, what it says) of its files and notes, the oldest first. Not the ones that are gone."""
    rows = sorted(items(store, project, "file"), key=lambda x: (x["at"], x["id"]))
    return [(x["name"], text.strip()) for x in rows if (text := _words(store, x)) is not None]


def brief(store, how: dict, mask=redact_for_ai, *, team: bool = False) -> dict:
    """What goes along with every question of a chat in a project. how: from answers(). The same project gives the
    same words in each of its chats, so that the AI service finds them in its cache. team: the main chat may give work
    to the others (team.py)."""
    project, room, files = how["project"], WHOLE, texts(store, how["project"]["id"])
    whole = set()
    for i in sorted(range(len(files)), key=lambda i: len(files[i][1])):
        room -= scope.tokens(files[i][0] + files[i][1]) if files[i][1] else 0
        if room >= 0 and files[i][1]:
            whole.add(i)
    return {"id": project["id"], "name": mask(project["name"])[:80], "goal": mask(project["goal"])[:300],
            "rules": mask(project["rules"])[:RULES], "chat": mask(how["chat"]["rules"])[:RULES], "own": project["own"],
            "records": how["records"],
            **({"role": "main" if how["main"] else "part" if how["chat"]["part"] else "", "ask_first": project["ask_first"]}
               if team else {}),
            "memory": [mask(x["text"])[:320] for x in remembered(store, project["id"])],
            "files": [{"name": mask(name)[:120], **({"text": mask(text)} if i in whole else {"size": len(text)})}
                      for i, (name, text) in enumerate(files[-200:], max(0, len(files) - 200))]}


def look(store, project: str, *, query=None, file=None, part=None, mask=redact_for_ai) -> dict:
    """read_project_files: the passages that fit a query, or a file part by part."""
    files, wanted = texts(store, project), " ".join(str(file or "").split()).casefold()
    if wanted:
        named = [f for f in files if wanted == " ".join(mask(f[0]).split()).casefold()] or [
            f for f in files if wanted in " ".join(mask(f[0]).split()).casefold()]
        if not named:
            return {"error": "no file with that name", "files": [mask(name) for name, _ in files][:40]}
        files = named[-1:]
    if not files:
        return {"error": "this project has no files"}
    want = past_chats.pieces(str(query or ""))
    if not want:
        if not wanted:
            return {"error": "say what to look for, or which file to read"}
        name, text = files[0]
        pages = past_chats._pages(mask(text))
        try:
            page = max(1, min(int(part or 1), len(pages)))
        except (TypeError, ValueError):
            page = 1
        return {"file": mask(name), **({"part": page, "of_parts": len(pages)} if len(pages) > 1 else {}), "text": pages[page - 1]}
    passages = [(name, i, piece) for name, text in files for i, piece in enumerate(_passages(text))]
    plain = [past_chats._same_width(name + "\n" + piece) for name, _, piece in passages]
    counts = {w: [past_chats._count(w, text) for text in plain] for w in want}
    rare = {w: weight * math.log(1 + len(plain) / n) + .1 for w, weight in want.items() if (n := sum(map(bool, counts[w])))}
    scores = [sum(points * min(counts[w][i], 4) ** .5 for w, points in rare.items()) for i in range(len(plain))]
    best = max(scores, default=0)
    found = sorted((i for i, score in enumerate(scores) if score and score >= best * .3), key=lambda i: -scores[i])
    if not found:
        return {"results": [], "hint": "Nothing in the files fits. Try other words, or read a file by its name."}
    return {"results": [{"file": mask(passages[i][0]), "text": mask(passages[i][2])} for i in found[:FOUND]],
            **({"total": len(found)} if len(found) > FOUND else {})}


def _passages(text: str) -> list[str]:
    """A text in pieces of about PASSAGE characters that end with a line, if there are lines."""
    out, piece = [], ""
    for line in text.splitlines(keepends=True):
        if len(piece) + len(line) > PASSAGE:
            out.append(piece)
            piece = ""
        while len(line) > PASSAGE:             # one long line: cut it at the end of a sentence, or anywhere
            cut = max(line.rfind(mark, 0, PASSAGE) for mark in "。！？.!? ") + 1 or PASSAGE
            out.append(line[:cut])
            line = line[cut:]
        piece += line
    return [x for x in map(str.strip, [*out, piece]) if x]


# ---- memories: facts that only this project's chats know
@_alone
def remembered(store, project: str) -> list[dict]:
    """Its memories, the oldest first, as far as they fit into a question."""
    out, room = [], 6000
    for x in sorted(items(store, project, "memory"), key=lambda x: (-x["at"], x["id"])):
        room -= len(x["text"])
        if room < 0 or len(out) == 200:
            break
        out.append(x)
    return out[::-1]


@_alone
def memory(store, id: str) -> dict | None:
    """One of them in the form memories.py has, so that a change by the AI is shown and taken back the same way."""
    x = item(store, id) if id else None
    return {"id": id, "text": x["text"], "hash": memories.digest(x["text"]), "kind": "project", "source": "project",
            "source_date": "", "created": x["at"], "pinned": 0, "status": "active",
            "project": x["project"]} if x and x["kind"] == "memory" else None


@_alone
def keeps(store, chat: str) -> str:
    """The project of this chat, if it keeps its memories to itself, else ""."""
    found = item(store, chat) if chat else None
    return found["project"] if found and (get(store, found["project"]) or {}).get("own") else ""


@_alone
def learns(store, chat: str) -> bool:
    """May the AI note down by itself what the user says in this chat?"""
    how = answers(store, chat)
    return not how or how["memory"] or how["project"]["own"]


@_alone
def seen_from(store, chat: str):
    """Which other chats this one may look into: a project with memories of its own keeps its chats to itself, too."""
    home, own = keeps(store, chat), {p["id"] for p in every(store) if p["own"]}
    where = {x["id"]: x["project"] for x in items(store, kind="chat") if x["project"] in own} if own else {}
    return lambda other: where.get(other, "") == home


@_alone
def names(store, chat: str, lang: str):
    """What the user knows other chats as, from this one: a function of the id and the title. The page never shows the
    title of a main chat, and a chat of another project is found in that project only."""
    known = {p["id"]: p for p in every(store)}
    where = {x["id"]: x["project"] for x in items(store, kind="chat")}

    def name(id: str, title: str) -> str:
        project = known.get(where.get(id))
        if project and id == project["main"]:
            title = MAIN.get(lang, MAIN["en"])
        return title if not project or where.get(chat) == project["id"] else f"{project['name'][:40]} · {title}"
    return name


@_alone
def remember(store, project: str, text: str, id: str = "") -> str:
    """Returns its id. id: the one whose words these replace."""
    text, old = " ".join(str(text).split())[:300], item(store, id) if id else None
    if not text or not get(store, project) or old and (old["project"] != project or old["kind"] != "memory"):
        raise ValueError("nothing to remember")
    put(store, id if old else (id := new_id()), project, "memory", {**_data(old), "text": text, "at": time.time()})
    return id


# ---- what it does by itself, at a time of its own (team.py)
# last: since when it waits for its next time. ran: when it was really done
EVERY = ("day", "workday", "week", "month")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@_alone
def set_task(store, project: str, given: dict) -> str:
    id = str(given.get("id") or "")
    old = item(store, id) if id else None
    if not get(store, project) or old and (old["project"] != project or old["kind"] != "task"):
        raise ValueError("no such task")
    data = {"text": "", "every": "week", "day": 1, "at": "09:00", "chat": "", "on": True, "ran": 0,
            **_data(old), **{k: given[k] for k in ("text", "every", "day", "at", "chat", "on") if k in given}}
    data["text"] = str(data["text"]).strip()[:_TEXT["task"]]
    if not data["text"] or data["every"] not in EVERY or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(data["at"])):
        raise ValueError("a task needs words and a time")
    data["day"] = min(31, max(1, int(data["day"] or 1)))
    data["on"], data["chat"] = bool(data["on"]), str(data["chat"])[:40]
    if not old or any(data[k] != old[k] for k in ("every", "day", "at", "on")):
        data["last"] = time.time()             # nothing to make up for: the page shows when it runs next
    put(store, id if old else (id := new_id()), project, "task", data)
    return id


def due(task: dict, after: float) -> float:
    """When it runs next, after that moment, by this computer's clock."""
    start, (hour, minute) = datetime.fromtimestamp(after), map(int, task["at"].split(":"))
    for days in range(63):
        day = start + timedelta(days=days)
        last = calendar.monthrange(day.year, day.month)[1]
        fits = {"day": True, "workday": day.isoweekday() < 6, "week": day.isoweekday() == task["day"],
                "month": day.day == min(task["day"], last)}[task["every"]]
        at = day.replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()
        if fits and at > after:
            return at
    return 0.0


def rhythm(task: dict) -> str:
    """The same for the AI."""
    return {"day": "every day", "workday": "every workday", "week": f"every {WEEKDAYS[(task['day'] - 1) % 7]}",
            "month": f"on day {task['day']} of every month"}[task["every"]] + f" at {task['at']}"


# ---- two computers become one (merge.py)
def merge(dst, src) -> None:
    """Not what a chat still has to do: the other computer does that itself."""
    if not src.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'project_items'").fetchone():
        return
    for table, names in (("projects", "id, created, updated, data"), ("project_items", "id, project, kind, updated, data")):
        marks = ", ".join("?" * len(names.split(", ")))
        with dst.conn:
            for row in src.conn.execute(f"SELECT {names} FROM {table}" + (" WHERE kind <> 'job'" if "kind" in names else "")).fetchall():
                at = row[names.split(", ").index("updated")]
                mine = dst.conn.execute(f"SELECT updated FROM {table} WHERE id = ?", (row[0],)).fetchone()
                if not mine or at > mine[0]:
                    dst.conn.execute(f"INSERT OR REPLACE INTO {table} ({names}) VALUES ({marks})", row)
