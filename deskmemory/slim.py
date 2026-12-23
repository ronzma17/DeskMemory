"""Histories from before 12-22 get the smaller layout, in the background (links.py, store.WORDS).

The old tables stay in charge until the end. The packs and a second word index grow next to them, a
fraction of a second at a time, while triggers carry over what is deleted or added meanwhile, also by
an older version. When both are complete and agree with the old tables, one transaction swaps them.
Interrupted anywhere, it goes on from where it was. Not a character of text is touched.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from pathlib import Path
from random import Random

from . import jobs, links, retention
from .store import WORDS, tidy_blocks

PACKED = "slim_packed"      # meta: every screenshot below this one is in a pack
INDEXED = "slim_indexed"    # meta: every line up to this one is in the new word index
STALE = "slim_stale"        # meta: packed screenshots were linked again (Store.rebuild_text of an older version)
FAILED = "slim_failed"      # meta: how often the new tables didn't agree with the old ones at the end
_TRIES = 2
_LINES = 5_000              # indexed in one step, about 0.1 s

_DONE = "(SELECT CAST(value AS INTEGER) FROM meta WHERE key = '{}')"
_BESIDE = (
    *links.PACKS,
    WORDS.format("lines_fts2"),
    "CREATE TABLE IF NOT EXISTS links_gone (capture_id INTEGER PRIMARY KEY)",
    "CREATE TRIGGER IF NOT EXISTS slim_shot_gone AFTER DELETE ON captures BEGIN"
    " INSERT OR IGNORE INTO links_gone VALUES (OLD.id); END",
    f"CREATE TRIGGER IF NOT EXISTS slim_link_new AFTER INSERT ON capture_lines WHEN NEW.capture_id < {_DONE.format(PACKED)}"
    f" BEGIN INSERT OR REPLACE INTO meta (key, value) VALUES ('{STALE}', '1'); END",
    # The number of a line that is gone can be given to another one, if it was the highest.
    f"CREATE TRIGGER IF NOT EXISTS slim_line_new AFTER INSERT ON lines WHEN NEW.id <= {_DONE.format(INDEXED)} BEGIN"
    " INSERT INTO lines_fts2 (rowid, text) VALUES (NEW.id, NEW.text); END",
    "CREATE TRIGGER IF NOT EXISTS slim_line_gone AFTER DELETE ON lines BEGIN"
    " DELETE FROM line_packs WHERE line_id = OLD.id;"
    " INSERT INTO lines_fts2 (lines_fts2, rowid, text) SELECT 'delete', OLD.id, OLD.text"
    f" WHERE OLD.id <= {_DONE.format(INDEXED)}; END")
_TRIGGERS = ("slim_shot_gone", "slim_link_new", "slim_line_new", "slim_line_gone")


class Mismatch(ValueError):
    """The new tables say something else than the old ones. Those stay."""


def due(store) -> bool:
    if store.links.state() is not None:
        return store.get_meta(retention.COMPACT_OWED) == "1"     # there was no room for that
    return not store.has_legacy_table() and int(store.get_meta(FAILED) or 0) < _TRIES


def run(store, data_dir: Path, *, seconds: float = 600, stop=None, quiet=None) -> bool:
    """Go on for up to `seconds`. True: done, and the file is smaller. quiet: held around the last part,
    some seconds in which nobody else can write (the recorder pauses)."""
    began = time.monotonic()
    more = converting = store.links.state() is None
    while more:
        now = time.monotonic()
        if now - began > seconds or stop and stop():
            return False
        with jobs.step() as mine:
            if not mine:
                return False
            room = jobs.free_bytes(data_dir)
            if room is not None and room < jobs.SPARE:
                return False
            more = step(store)
        time.sleep(max(.02, time.monotonic() - now))         # half the time is for whoever else wants to write
    if stop and stop():
        return False
    with jobs.heavy("upkeep"):
        if not converting:
            return retention.compact_if_room(store, data_dir, quiet)
        with (quiet() if quiet else nullcontext()):
            try:
                swap(store)
            except Mismatch:
                with store.conn:
                    drop(store.conn)
                    _note(store.conn, FAILED, int(store.get_meta(FAILED) or 0) + 1)
                raise
            store.set_meta(retention.COMPACT_OWED, "1")
            return retention.compact_if_room(store, data_dir)


def step(store) -> bool:
    """One small piece of it, in a transaction of its own. False: everything is there, only swap() is left."""
    with store.conn:
        store.conn.execute("BEGIN IMMEDIATE")
        if store.get_meta(STALE):
            drop(store.conn)
        if store.get_meta(PACKED) is None:
            for sql in _BESIDE:
                store.conn.execute(sql)
            tidy_blocks(store.conn, "lines_fts2")
            _note(store.conn, PACKED, 0)
            _note(store.conn, INDEXED, 0)
            return True
        return _pack(store) or _index(store)


def _note(conn, key: str, value: int) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value)))


def _pack(store) -> bool:
    """The next 256 screenshots. False: there are fewer left, and those stay rows for now."""
    conn, size = store.conn, links.SIZE
    # Past a deleted stretch at once, but not past links whose screenshot is gone: _compare() counts those too.
    (first,) = conn.execute("SELECT min(capture_id) FROM capture_lines INDEXED BY idx_capture_lines_capture"
                            " WHERE capture_id >= ?", (int(store.get_meta(PACKED)),)).fetchone()
    (top,) = conn.execute("SELECT max(id) FROM captures").fetchone()
    if first is None or top is None or (number := first // size) * size + size > top + 1:
        return False
    store.links.write(number, conn.execute(
        "SELECT line_id, capture_id FROM capture_lines INDEXED BY idx_capture_lines_capture"
        " WHERE capture_id >= ? AND capture_id < ?", (number * size, (number + 1) * size)))
    _note(conn, PACKED, (number + 1) * size)
    return True


def _index(store) -> bool:
    """The next few thousand lines. False: there are none left."""
    done = int(store.get_meta(INDEXED))
    (last,) = store.conn.execute("SELECT max(id) FROM (SELECT id FROM lines WHERE id > ? ORDER BY id LIMIT ?)",
                                 (done, _LINES)).fetchone()
    if last is None:
        return False
    store.conn.execute("INSERT INTO lines_fts2 (rowid, text) SELECT id, text FROM lines WHERE id > ? AND id <= ?",
                       (done, last))
    _note(store.conn, INDEXED, last)
    return True


def swap(store) -> None:
    conn = store.conn
    # Don't write zeros over all of the old tables. Their text is still there, and compacting follows.
    (secure,) = conn.execute("PRAGMA secure_delete").fetchone()
    conn.execute("PRAGMA secure_delete = 0")
    try:
        _swap(store, conn)
    finally:
        conn.execute(f"PRAGMA secure_delete = {secure}")


def _swap(store, conn) -> None:
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if store.get_meta(STALE):
            raise Mismatch("Packed screenshots were linked again")
        start = int(store.get_meta(PACKED))
        store.links.punch([i for (i,) in conn.execute("SELECT capture_id FROM links_gone WHERE capture_id < ?", (start,))])
        _compare(conn, start, int(store.get_meta(INDEXED)))
        while _index(store):                            # what came in since the last step
            pass
        for sql in links.ROWS:
            conn.execute(sql)
        conn.execute("INSERT INTO links (capture_id, line_id) SELECT capture_id, line_id FROM capture_lines"
                     " INDEXED BY idx_capture_lines_capture WHERE capture_id >= ? ORDER BY capture_id, line_id", (start,))
        for sql in (*(f"DROP TRIGGER {name}" for name in _TRIGGERS),
                    "DROP TABLE links_gone", "DROP TABLE capture_lines", "DROP TABLE lines_fts",
                    "ALTER TABLE lines_fts2 RENAME TO lines_fts", links.GATE):
            conn.execute(sql)
        conn.execute("DELETE FROM meta WHERE key IN (?, ?, ?)", (PACKED, INDEXED, FAILED))
        store.links.set_start(start)


def _compare(conn, start: int, indexed: int) -> None:
    """Every pack was read back and compared when it was made. This is about what changed since."""
    old = conn.execute("SELECT count(*), ifnull(sum(line_id), 0) FROM capture_lines INDEXED BY idx_capture_lines_capture"
                       " WHERE capture_id < ?", (start,)).fetchone()
    packs = [links.Pack.load(0, data).count() for (data,) in conn.execute("SELECT data FROM link_packs")]
    new = tuple(map(sum, zip((0, 0), *packs)))
    if old != new:
        raise Mismatch(f"{old} links became {new}")
    (old,) = conn.execute("SELECT count(*) FROM lines WHERE id <= ?", (indexed,)).fetchone()
    new = _rows_in(conn, "lines_fts2")
    if old != new:
        raise Mismatch(f"{old} lines became {new} in the word index")
    pick = Random(old)
    for _ in range(200 if indexed else 0):
        line, text = conn.execute("SELECT id, text FROM lines WHERE id >= ? ORDER BY id LIMIT 1",
                                  (pick.randint(1, indexed),)).fetchone() or (None, "")
        if line is None or line > indexed or len(text) < 3:
            continue
        at = pick.randrange(len(text) - 2)
        three = '"' + text[at:at + 3].replace('"', '""') + '"'
        if "\0" not in three and not conn.execute(
                "SELECT 1 FROM lines_fts2 WHERE lines_fts2 MATCH ? AND rowid = ?", (three, line)).fetchone():
            raise Mismatch(f"line {line} isn't in the word index")


def _rows_in(conn, index: str) -> int:
    """How many rows FTS5 says it holds: the first number (a varint) of its record 1."""
    (block,) = conn.execute(f"SELECT block FROM {index}_data WHERE id = 1").fetchone()
    n = 0
    for byte in block:
        n = n << 7 | byte & 127
        if byte < 128:
            break
    return n


def drop(conn) -> None:
    """Forget what was prepared: it doesn't fit any more, or everything is deleted. The caller commits."""
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    if conn.execute("SELECT 1 FROM meta WHERE key = ?", (PACKED,)).fetchone() is None:
        return
    for sql in (*(f"DROP TRIGGER {name}" for name in _TRIGGERS),
                "DROP TABLE links_gone", "DROP TABLE lines_fts2", "DROP TABLE link_packs", "DROP TABLE line_packs"):
        conn.execute(sql)
    conn.execute("DELETE FROM meta WHERE key IN (?, ?, ?)", (PACKED, INDEXED, STALE))
