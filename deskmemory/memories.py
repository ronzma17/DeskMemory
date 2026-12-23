"""What the AI should remember about you: one sentence per row, in the encrypted database.

kind        me | preference | person | project | other
source      chat | manual | import:chatgpt | import:claude | import:gemini | import:other
source_ref  where it was said, if known
source_date the day the other AI noted it (YYYY-MM-DD), "" if it didn't say. `created` is when it
            came in here, so an old fact is never mistaken for a new one.
import_id   the same for everything brought in at once, so one import can be taken back
status      active | pending | deleted
hash        of the normalized words: the same sentence is kept once
"""
from __future__ import annotations

import hashlib
import re
import secrets
import time
from datetime import datetime

from . import redact

KINDS = ("me", "preference", "person", "project", "other")
SOURCES = ("chat", "manual", "import:chatgpt", "import:claude", "import:gemini", "import:other")
MAX_TEXT = 300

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
    hash TEXT NOT NULL UNIQUE
);
""" + "".join(f"""CREATE TRIGGER IF NOT EXISTS changed_memory_{what.lower()} AFTER {what} ON memories BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
""" for what in ("INSERT", "UPDATE", "DELETE"))       # so the cloud backup goes up soon, as for chats
COLUMNS = ("id", "text", "kind", "source", "source_ref", "source_date", "import_id",
           "created", "updated", "pinned", "status", "hash")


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


def clean(text) -> tuple[str, int]:
    """One line without card numbers, keys and codes. (text, how many were taken out)"""
    line = " ".join(str(text or "").replace("\0", " ").split())
    line, found = redact.redact(line)
    return line[:MAX_TEXT].strip(), sum(found.values())


def known(store, texts) -> set[str]:
    """The digests of those that are here already."""
    have = {h for (h,) in store.conn.execute("SELECT hash FROM memories WHERE status != 'deleted'")}
    return have & {digest(x) for x in texts}


def add_many(store, items, source: str, import_id: str = "", now: float | None = None) -> int:
    """Save the ones that aren't here yet. Returns how many were added."""
    if source not in SOURCES:
        raise ValueError("unknown source")
    now = now or time.time()
    added = 0
    with store.lock, store.conn:
        for item in items:
            text, _ = clean(item.get("text"))
            if not text:
                continue
            row = (secrets.token_hex(8), text, item.get("kind") if item.get("kind") in KINDS else "other", source,
                   str(item.get("source_ref") or "")[:300], day(item.get("source_date")), import_id, now, now, 0,
                   "active", digest(text))
            # one you deleted comes back only because you chose it again
            store.conn.execute("DELETE FROM memories WHERE hash = ? AND status = 'deleted'", (row[-1],))
            added += store.conn.execute(
                f"INSERT OR IGNORE INTO memories ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})",
                row).rowcount
    return added


def rows(store, status: str = "active") -> list[dict]:
    with store.lock:
        found = store.conn.execute(f"SELECT {','.join(COLUMNS)} FROM memories WHERE status = ?"
                                   " ORDER BY pinned DESC, updated DESC, rowid", (status,)).fetchall()
    return [dict(zip(COLUMNS, r)) for r in found]


def undo(store, import_id: str) -> int:
    """Take one import back, as if it had never come in."""
    if not import_id:
        return 0
    with store.lock, store.conn:
        return store.conn.execute("DELETE FROM memories WHERE import_id = ?", (import_id,)).rowcount


def merge(dst, src) -> None:
    """Another computer's memories join this one's. This computer's copy of the same sentence wins."""
    if not src.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'memories'").fetchone():
        return
    with dst.conn:
        dst.conn.executemany(
            f"INSERT OR IGNORE INTO memories ({','.join(COLUMNS)}) VALUES ({','.join('?' * len(COLUMNS))})",
            src.conn.execute(f"SELECT {','.join(COLUMNS)} FROM memories").fetchall())
