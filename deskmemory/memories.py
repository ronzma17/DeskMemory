"""What the AI should remember about you: one sentence per row, in the encrypted database.

kind        me | preference | person | project | other
source      chat | manual | diary | import:chatgpt | import:claude | import:gemini | import:other
source_ref  where it was said, if known: the chat's id, or the day of a daily summary
source_date the day the other AI noted it (YYYY-MM-DD), "" if it didn't say. `created` is when it
            came in here, so an old fact is never mistaken for a new one.
import_id   the same for everything brought in at once, so one import can be taken back
status      active | pending (waits for your yes) | deleted (its words are gone, only the hash stays, so it
            isn't learned again and your other computers delete theirs)
hash        of the normalized words: the same sentence is kept once
cues        words you may say when it matters, written by the AI: "sweet, dessert, sugar" for diabetes. For
            recall.py; never shown. "-": the AI had none
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from datetime import datetime

from . import redact

KINDS = ("me", "preference", "person", "project", "other")
SOURCES = ("chat", "manual", "diary", "import:chatgpt", "import:claude", "import:gemini", "import:other")
MAX_TEXT = 300
MAX_CUES = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'other',
    source TEXT NOT NULL DEFAULT 'manual',
    source_ref TEXT NOT NULL DEFAULT '',
    source_date TEXT NOT NULL DEFAULT '',
    import_id TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    hash TEXT NOT NULL UNIQUE,
    cues TEXT NOT NULL DEFAULT ''
);
""" + "".join(f"""CREATE TRIGGER IF NOT EXISTS changed_memory_{what.lower()} AFTER {what} ON memories BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
""" for what in ("INSERT", "UPDATE", "DELETE"))       # so the cloud backup goes up soon, as for chats
COLUMNS = ("id", "text", "kind", "source", "source_ref", "source_date", "import_id",
           "created", "updated", "pinned", "status", "hash", "cues")
_INSERT = f"INSERT OR IGNORE INTO memories ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})"


def upgrade(conn) -> None:
    """Databases that met an earlier build of the import window have no cues yet."""
    if "cues" not in {r[1] for r in conn.execute("PRAGMA table_info(memories)")}:
        conn.execute("ALTER TABLE memories ADD COLUMN cues TEXT NOT NULL DEFAULT ''")


def digest(text: str) -> str:
    """The same for the same words: no case, spaces or punctuation."""
    words = re.sub(r"[\W_]+", "", str(text).casefold()) or str(text)
    return hashlib.sha256(words.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def day(value) -> str:
    """YYYY-MM-DD. A month alone counts as its first day. Anything else: ""."""
    value = str(value or "").strip()
    for form in ("%Y-%m-%d", "%Y-%m"):
        try:
            return datetime.strptime(value, form).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


# Numbers of documents: next to their name, or a kind that gives itself away. A date is not one
# ("护照 2027-05-01 到期").
_DOCUMENT = re.compile(
    r"(?:身份证|身份證|证件|證件|护照|護照|驾照|駕照|驾驶证|駕駛證|社保|社会保险|社會保險|税号|稅號|通行证|通行證|签证号|簽證號|"
    r"\b(?:ssn|itin|ein|social security|passport|driver'?s? licen[cs]e|national id|tax id))"
    r"(?:[ ]?(?:号码?|號碼?|编号|編號|number|no\.?|card|#))*[ ]?(?:是|为|為|is|[:：#])?[ ]?"
    r"(?P<value>(?!(?:19|20)\d\d-\d|(?:19|20)\d{6}(?!\w))(?=[a-z-]{0,3}\d[\d-]{4})[a-z0-9][a-z0-9-]{5,19})(?![\w-])", re.I)
_BARE_NUMBER = re.compile(
    r"(?<![\w-])(?P<value>\d{6}(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])\d{3}[\dx]|\d{3}-\d\d-\d{4})(?![\w-])", re.I)


_PASSWORD = re.compile(r"(?:密码|密碼|口令|password|passcode|passphrase|\bpin(?: code)?|\bpwd)[ ]?(?:是|为|為|改成|改为|改為|设成|設成|is|[:：=])[ ]?"
                       r"(?P<value>(?!\[)(?=[^\s,，。;；]*[a-z0-9]{4})[^\s,，。;；]{4,})", re.I)      # redact.py knows "password: x" only
_TAKEN_OUT = re.compile("|".join(re.escape(tag) for tag in (*redact.TAGS.values(), "[ID]")))


def clean(text) -> tuple[str, int]:
    """One line without passwords, codes, and the numbers of cards and documents. (text, how many were taken out)"""
    line = redact.redact(" ".join(str(text or "").replace("\0", " ").split()))[0]
    for pattern, tag in ((_DOCUMENT, "[ID]"), (_BARE_NUMBER, "[ID]"), (_PASSWORD, "[SECRET]")):
        line = pattern.sub(lambda m: m[0][:m.start("value") - m.start()] + tag, line)
    return line[:MAX_TEXT].strip(), len(_TAKEN_OUT.findall(line))


def clean_cues(value) -> str:
    """Up to 14 short ones, separated by commas."""
    if not isinstance(value, (list, tuple)):
        value = re.split(r"[,，、;；\n]+", str(value or ""))
    found = [" ".join(str(x).split())[:24] for x in value if isinstance(x, str)]
    line = ", ".join(list(dict.fromkeys(x for x in found if x))[:14])
    return "" if redact.redact(line)[1] else line[:MAX_CUES]


def known(store, texts) -> set[str]:
    """The digests of those that are here already."""
    have = {h for (h,) in store.conn.execute("SELECT hash FROM memories WHERE status != 'deleted'")}
    return have & {digest(x) for x in texts}


def _row(item: dict, source: str, import_id: str, now: float) -> tuple | None:
    text, _ = clean(item.get("text"))
    if not text:
        return None
    return (secrets.token_hex(8), text, item.get("kind") if item.get("kind") in KINDS else "other", source,
            str(item.get("source_ref") or "")[:300], day(item.get("source_date")), import_id, now, now, 0,
            "pending" if item.get("status") == "pending" else "active", digest(text), clean_cues(item.get("cues")))


def add_many(store, items, source: str, import_id: str = "", now: float | None = None) -> int:
    """Save the ones that aren't here yet. Returns how many were added."""
    if source not in SOURCES:
        raise ValueError("unknown source")
    now = now or time.time()
    added = 0
    with store.lock, store.conn:
        for item in items:
            row = _row(item, source, import_id, now)
            if not row:
                continue
            # one you deleted comes back only because you chose it again
            store.conn.execute("DELETE FROM memories WHERE hash = ? AND status = 'deleted'", (digest(row[1]),))
            added += store.conn.execute(_INSERT, row).rowcount
    return added


def _one(store, where: str, value) -> dict | None:
    row = store.conn.execute(f"SELECT {','.join(COLUMNS)} FROM memories WHERE {where} = ?", (value,)).fetchone()
    return dict(zip(COLUMNS, row)) if row else None


def get(store, id: str) -> dict | None:
    with store.lock:
        row = _one(store, "id", str(id))
    return row if row and row["status"] != "deleted" else None


def add(store, text, kind: str = "other", source: str = "manual", *, chosen: bool = True, **more) -> tuple[dict | None, bool]:
    """(the memory, whether it is new). `chosen`: the user asked for exactly this, so it may also bring back
    one they had deleted; otherwise a deleted one stays away and this returns (None, False)."""
    if source not in SOURCES:
        raise ValueError("unknown source")
    row = _row({"text": text, "kind": kind, **more}, source, "", time.time())
    if not row:
        return None, False
    with store.lock, store.conn:
        have = _one(store, "hash", digest(row[1]))
        if have and have["status"] == "deleted":
            if not chosen:
                return None, False
            store.conn.execute("DELETE FROM memories WHERE id = ?", (have["id"],))
        elif have:
            if chosen and have["status"] == "pending":
                store.conn.execute("UPDATE memories SET status = 'active', updated = ? WHERE id = ?", (time.time(), have["id"]))
            return _one(store, "id", have["id"]), False
        store.conn.execute(_INSERT, row)
    return dict(zip(COLUMNS, row)), True


def change(store, id: str, *, text=None, kind=None, cues=None, pinned=None, status=None, source=None,
           source_date=None, source_ref=None) -> dict | None:
    """Change one in place. Returns it as it is now; None if it is gone or nothing is left of the text.
    When the new words are those of another memory, that one stays and this one goes."""
    with store.lock, store.conn:
        row = _one(store, "id", str(id))
        if not row or row["status"] == "deleted":
            return None
        new = dict(row)
        if text is not None:
            new["text"] = clean(text)[0]
            if not new["text"]:
                return None
            new["hash"] = digest(new["text"])
            if new["hash"] != row["hash"]:
                new["cues"] = ""                   # they belonged to the old words
        if kind in KINDS:
            new["kind"] = kind
        if cues is not None:
            new["cues"] = "-" if cues == "-" else clean_cues(cues)
        if pinned is not None:
            new["pinned"] = int(bool(pinned))
        if status in ("active", "pending"):
            new["status"] = status
        if source in SOURCES:
            new["source"] = source
        if source_date is not None:
            new["source_date"] = day(source_date)
        if source_ref is not None:
            new["source_ref"] = str(source_ref)[:300]
        if any(new[k] != row[k] for k in ("text", "kind", "pinned", "status")):
            new["updated"] = time.time()           # not for cues alone: the list is sorted by this
        if new["hash"] != row["hash"]:
            twin = _one(store, "hash", new["hash"])
            if twin and twin["status"] != "deleted":
                _forget(store, [row["id"]])
                return twin
            if twin:
                store.conn.execute("DELETE FROM memories WHERE id = ?", (twin["id"],))
        store.conn.execute(f"UPDATE memories SET {','.join(k + ' = ?' for k in COLUMNS[1:])} WHERE id = ?",
                           [new[k] for k in COLUMNS[1:]] + [new["id"]])
        return new


def _forget(store, ids) -> int:
    store.conn.execute("PRAGMA secure_delete = ON")            # deleted text is overwritten
    return sum(store.conn.execute("UPDATE memories SET status = 'deleted', text = '', cues = '', source_ref = '', pinned = 0,"
                                  " updated = ? WHERE id = ? AND status != 'deleted'", (time.time(), str(i))).rowcount for i in ids)


def withdraw(conn, source: str, ref: str) -> None:
    """Where these came from was deleted: the ones that still wait for a yes go with it."""
    conn.execute("DELETE FROM memories WHERE source = ? AND source_ref = ? AND status = 'pending'", (source, ref))


def remove(store, ids) -> int:
    """Delete these. Their words go at once."""
    with store.lock, store.conn:
        return _forget(store, ids)


def clear(store) -> int:
    with store.lock, store.conn:
        return _forget(store, [i for (i,) in store.conn.execute("SELECT id FROM memories WHERE status != 'deleted'")])


def put_back(store, row: dict) -> bool:
    """Undo: this memory as it was, unless the same sentence came back in the meantime."""
    with store.lock, store.conn:
        twin = _one(store, "hash", row["hash"])
        if twin and twin["id"] != row["id"] and twin["status"] != "deleted":
            return False
        store.conn.execute("DELETE FROM memories WHERE id = ? OR hash = ?", (row["id"], row["hash"]))
        return bool(store.conn.execute(_INSERT, [{**row, "updated": time.time()}[k] for k in COLUMNS]).rowcount)


def rows(store, status: str = "active") -> list[dict]:
    with store.lock:
        found = store.conn.execute(f"SELECT {','.join(COLUMNS)} FROM memories WHERE status = ?"
                                   " ORDER BY pinned DESC, updated DESC, rowid", (status,)).fetchall()
    return [dict(zip(COLUMNS, r)) for r in found]


def count(store, status: str = "active") -> int:
    with store.lock:
        return store.conn.execute("SELECT COUNT(*) FROM memories WHERE status = ?", (status,)).fetchone()[0]


PREFS = "memory_prefs"
DEFAULTS = {"use": True, "learn": True, "diary": False}      # in answers; from chats (Max); from daily summaries (Max)


def _saved_prefs(store) -> dict:
    try:
        saved = json.loads(store.get_meta(PREFS) or "{}")
    except ValueError:
        saved = {}
    return {k: bool(saved.get(k, v)) for k, v in DEFAULTS.items()}


def prefs(store) -> dict:
    """Turned off as a whole ("use"), nothing is noted down either; the other two come back with it."""
    saved = _saved_prefs(store)
    return {k: v and saved["use"] for k, v in saved.items()}


def set_prefs(store, changes: dict) -> dict:
    store.set_meta(PREFS, json.dumps({**_saved_prefs(store), **{k: bool(v) for k, v in changes.items() if k in DEFAULTS}}))
    return prefs(store)


def undo(store, import_id: str) -> int:
    """Take one import back, as if it had never come in."""
    if not import_id:
        return 0
    with store.lock, store.conn:
        return store.conn.execute("DELETE FROM memories WHERE import_id = ?", (import_id,)).rowcount


def merge(dst, src) -> None:
    """Another computer's memories join this one's. The later change of the same memory or sentence wins,
    also when that change was deleting it."""
    if not src.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'memories'").fetchone():
        return
    if choices := src.get_meta(PREFS):
        dst.set_meta(PREFS, choices)               # made on this computer: they win, as for the page's
    here = {r[1] for r in src.conn.execute("PRAGMA table_info(memories)")}
    names = [c for c in COLUMNS if c in here]
    with dst.conn:
        for values in src.conn.execute(f"SELECT {','.join(names)} FROM memories").fetchall():
            theirs = {**dict.fromkeys(COLUMNS, ""), **dict(zip(names, values))}
            mine = _one(dst, "id", theirs["id"])
            twin = _one(dst, "hash", theirs["hash"])
            if twin and (not mine or twin["id"] != mine["id"]):
                if mine and theirs["updated"] > mine["updated"]:       # changed there into one we have
                    dst.conn.execute("DELETE FROM memories WHERE id = ?", (mine["id"],))
                if theirs["updated"] <= twin["updated"] or theirs["status"] == twin["status"]:
                    continue
                theirs["id"], mine = twin["id"], twin
            if not mine:
                dst.conn.execute(_INSERT, [theirs[k] for k in COLUMNS])
            elif theirs["updated"] > mine["updated"]:
                dst.conn.execute(f"UPDATE memories SET {','.join(k + ' = ?' for k in COLUMNS[1:])} WHERE id = ?",
                                 [theirs[k] for k in COLUMNS[1:]] + [theirs["id"]])
