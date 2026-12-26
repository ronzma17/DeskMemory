"""SQLite storage with line-level de-duplication and a full-text index.

The same lines show up on screen again and again (measured: 83-91% of lines
repeat within 30 screenshots), so instead of storing each screenshot's full
text we store:

    lines          every DISTINCT line of text, once
    links          which lines appeared in which screenshot (links.py)
    lines_fts      a trigram full-text index over `lines`

Trigram indexes every 3-character slice, so substring search works for
Chinese (no spaces between words) and for IDs like "CMAU1234567".
Two-character words (most Chinese words) are found as the start of a slice,
plus a small index of how lines end. Other queries shorter than 3 characters
look through the newest screenshots first, then read every line.
"""
from __future__ import annotations

import hashlib
import heapq
import json
import math
import os
import threading
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date
from itertools import compress, islice
from pathlib import Path
from typing import Callable, Iterable

import sqlcipher3  # SQLite with encryption built in; same API as the sqlite3 module

from . import links, memories, outside, projects
from .crypto import db_key_pragma, is_plain_sqlite, load_key
from .redact import redact
from .textnorm import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (
    id           INTEGER PRIMARY KEY,
    ts           REAL    NOT NULL,      -- unix time, seconds
    image_path   TEXT    NOT NULL,      -- relative to data_dir
    dhash        TEXT    NOT NULL,
    app          TEXT,
    window_title TEXT,
    width        INTEGER,
    height       INTEGER,
    ocr_ms       REAL
);
CREATE INDEX IF NOT EXISTS idx_captures_ts ON captures(ts);
CREATE TABLE IF NOT EXISTS shot_refs (child INTEGER PRIMARY KEY, base INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS shot_refs_anchor ON shot_refs(base);
CREATE TABLE IF NOT EXISTS shot_hashes (cid INTEGER PRIMARY KEY, digest BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS shot_hashes_hint ON shot_hashes(digest);

-- Every distinct line, stored once. `h` is a 64-bit fingerprint of the text,
-- used to find an existing line quickly (indexing 8 bytes is far cheaper than
-- indexing the whole text, which would store every line a second time).
CREATE TABLE IF NOT EXISTS lines (
    id   INTEGER PRIMARY KEY,
    h    INTEGER NOT NULL,
    text TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lines_h ON lines(h);

-- 12-21: the end of the email or chat on a screenshot: who with, and the last messages with their
-- side (talks.py). Kept for three weeks. The trigger removes it with its screenshot, whichever way
-- that is deleted.
CREATE TABLE IF NOT EXISTS talks (capture_id INTEGER PRIMARY KEY, data TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS talk_forgotten AFTER DELETE ON captures BEGIN
    DELETE FROM talks WHERE capture_id = OLD.id; END;

-- File activity (week 2). Metadata only, never file contents.
CREATE TABLE IF NOT EXISTS file_events (
    id          INTEGER PRIMARY KEY,
    ts          REAL    NOT NULL,     -- when it happened (snapshot: when we scanned)
    kind        TEXT    NOT NULL,     -- created / modified / moved / deleted / snapshot
    path        TEXT    NOT NULL,     -- where it is (moved: the NEW location)
    src_path    TEXT,                 -- moved: where it came from
    is_dir      INTEGER NOT NULL DEFAULT 0,
    size        INTEGER,
    mtime       REAL,                 -- snapshot: file's last-modified time
    search_text TEXT    NOT NULL      -- normalized names, for full-text search
);
CREATE INDEX IF NOT EXISTS idx_file_events_ts   ON file_events(ts);
CREATE INDEX IF NOT EXISTS idx_file_events_path ON file_events(path);
CREATE INDEX IF NOT EXISTS idx_file_events_src  ON file_events(src_path);
CREATE VIRTUAL TABLE IF NOT EXISTS file_events_fts
    USING fts5(search_text, content = 'file_events', content_rowid = 'id', tokenize = 'trigram');

-- Browser history (week 2). URLs are stored WITHOUT query strings (see browser.py).
CREATE TABLE IF NOT EXISTS web_visits (
    id          INTEGER PRIMARY KEY,
    ts          REAL    NOT NULL,
    browser     TEXT    NOT NULL,
    url         TEXT    NOT NULL,
    title       TEXT,
    domain      TEXT,
    duration    REAL,
    search_text TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_web_visits_ts  ON web_visits(ts);
CREATE INDEX IF NOT EXISTS idx_web_visits_url ON web_visits(url);
CREATE VIRTUAL TABLE IF NOT EXISTS web_visits_fts
    USING fts5(search_text, content = 'web_visits', content_rowid = 'id', tokenize = 'trigram');

CREATE TABLE IF NOT EXISTS web_downloads (
    id          INTEGER PRIMARY KEY,
    ts          REAL    NOT NULL,
    browser     TEXT    NOT NULL,
    target_path TEXT    NOT NULL,     -- where the file was saved
    url         TEXT,                 -- where it came from
    page_url    TEXT,                 -- the page you were on
    size        INTEGER
);
CREATE INDEX IF NOT EXISTS idx_web_downloads_path ON web_downloads(target_path);

-- One row per `record` run, updated every minute, so the numbers survive a hard shutdown.
CREATE TABLE IF NOT EXISTS runs (
    id              INTEGER PRIMARY KEY,
    started         REAL NOT NULL,
    updated         REAL NOT NULL,
    seen            INTEGER DEFAULT 0,   -- screenshots taken
    kept            INTEGER DEFAULT 0,   -- saved + OCR'd
    skipped_same    INTEGER DEFAULT 0,   -- dHash: looked the same as the last kept one
    skipped_blank   INTEGER DEFAULT 0,   -- almost one solid color
    skipped_privacy INTEGER DEFAULT 0,   -- excluded app / title / private window / lock screen
    skipped_self    INTEGER DEFAULT 0,   -- DeskMemory's own window / terminal (selfscreen.py)
    masked          INTEGER DEFAULT 0,   -- saved, but an excluded window was blacked out
    redacted        INTEGER DEFAULT 0,   -- card numbers / secrets / codes replaced
    cpu_sec         REAL DEFAULT 0,
    wall_sec        REAL DEFAULT 0,
    peak_rss        INTEGER DEFAULT 0
);

-- Small key/value settings, e.g. "has the first-run snapshot been done?"
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- When recording was paused (tray menu). end NULL = still paused. File activity and
-- browser history from inside a pause are not saved, even if they arrive later
-- (browser history is imported every 5 minutes, after the fact).
CREATE TABLE IF NOT EXISTS pauses (start REAL NOT NULL, "end" REAL);

-- Conversations with the AI (12-04), kept so the Chats page can list and reopen them.
-- Same encrypted database as everything else. turns = JSON list of question + answer.
CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT, created REAL, updated REAL, turns TEXT);

-- 12-10: when something the user made or changed last changed (chats, favorites, to-dos,
-- notes, reports, pins; a screenshot deleted), so the cloud backup goes up within 3 hours
-- even when no new screenshot came in. Triggers: no writer can forget it.
CREATE TRIGGER IF NOT EXISTS changed_chat_add AFTER INSERT ON chats BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
CREATE TRIGGER IF NOT EXISTS changed_chat_edit AFTER UPDATE ON chats BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
CREATE TRIGGER IF NOT EXISTS changed_chat_del AFTER DELETE ON chats BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
CREATE TRIGGER IF NOT EXISTS changed_capture_del AFTER DELETE ON captures BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
CREATE TRIGGER IF NOT EXISTS changed_meta AFTER INSERT ON meta
    WHEN NEW.key IN ('favs', 'favs_items', 'favs_order', 'notes', 'todo_lists', 'dismissed-loops', 'pinned_chats',
                     'day_pins', 'kept_shots', 'lib_pins')
      OR NEW.key LIKE 'loops:%' OR NEW.key LIKE 'diary:%'
BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
""" + memories.SCHEMA + outside.SCHEMA + projects.SCHEMA

# The word index of the screen text. content='lines': it reads the text from `lines` instead of
# keeping its own copy. columnsize: we never rank by length. detail=none (12-22): it knows on which
# lines three characters stand in a row, not where, which is half the size. threes() asks for several
# of a longer query, and then the text has to be looked at.
WORDS = ("CREATE VIRTUAL TABLE IF NOT EXISTS {} USING fts5(text, content = 'lines', content_rowid = 'id',"
         " tokenize = 'trigram', columnsize = 0, detail = none)")

# Histories from before 12-22, until slim.py has converted them: a row for "line 42 was on screenshot
# 16", in both orders, and a word index with places.
OLDER = """
CREATE TABLE IF NOT EXISTS capture_lines (
    line_id    INTEGER NOT NULL,
    capture_id INTEGER NOT NULL,
    PRIMARY KEY (line_id, capture_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_capture_lines_capture ON capture_lines(capture_id);
CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts
    USING fts5(text, content = 'lines', content_rowid = 'id', tokenize = 'trigram', columnsize = 0);
"""

EPISODE_GAP_SEC = 10 * 60  # maximum span of a sighting within one app and local day


@dataclass
class MatchImage:
    """An alternate image whose capture also contains this sighting's search term."""
    id: int
    ts: float
    image_path: str
    window_title: str


def _image_rank(path: str) -> int:
    if not path:
        return 0
    if ".preview." in path:
        return 2 if ".detail.preview." in path else 1
    return 3  # kept screenshot (including a retained key frame)


@dataclass
class Hit:
    """One "sighting": a run of screenshots that showed the matching text."""
    id: int                 # latest matching screenshot in this sighting
    ts: float               # when it first appeared
    image_path: str
    app: str
    window_title: str
    snippet: str
    last_ts: float = 0.0    # last screenshot in this sighting that still showed it
    frames: int = 1         # how many screenshots showed it
    match_image: MatchImage | None = None  # never replace the newest capture's id/text


def line_hash(text: str) -> int:
    """Stable 64-bit fingerprint. (Python's built-in hash() changes every run.)"""
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)  # SQLite integers are signed


def redact_capture(title: str, text: str):
    """Treat a title and its OCR as one reading. A labelled secret in either
    must also mask unlabelled repetitions in the other, including the title column."""
    raw = (title or "").replace("\n", " ") + "\n" + (text or "")
    cleaned, counts = redact(raw)
    safe_title, _, safe_text = cleaned.partition("\n")
    return safe_title, safe_text, counts


def _safe_url(url: str) -> str:
    """An openable URL must not contain a credential or a sensitive search query."""
    from urllib.parse import unquote_plus, urlsplit
    from .browser import clean_url
    try:
        cleaned = clean_url(url or "")
        if urlsplit(cleaned).username is not None or redact(unquote_plus(cleaned))[1]:
            return ""
        return cleaned
    except ValueError:
        return ""


def split_lines(text: str) -> list[str]:
    """Normalized, non-empty, unique lines, in first-seen order."""
    seen: dict[str, None] = {}
    for line in normalize(text).splitlines():
        line = line.strip()
        if line:
            seen.setdefault(line)
    return list(seen)


@dataclass
class FileTrail:
    """Everything we know about one file, following it through renames and moves."""
    name: str
    events: list[tuple] = field(default_factory=list)  # (ts, kind, path, src_path, size)
    current_path: str | None = None  # where it should be now (None: deleted / unknown)
    exists: bool = False             # is it really there right now?
    note: str = ""
    downloaded_from: tuple | None = None  # (ts, url, page_url) if a browser download


@dataclass
class WebHit:
    """One web page (same URL), with how often and when it was visited."""
    url: str
    title: str
    domain: str
    browser: str
    first_ts: float
    last_ts: float
    visits: int
    total_sec: float


def _search_text(path: str, src_path: str | None = None) -> str:
    """What we index for a file: its name and its folder's name (and old name if renamed)."""
    p = Path(path)
    parts = [p.name, p.parent.name]
    if src_path and Path(src_path).name != p.name:
        parts.append(Path(src_path).name)
    return normalize(" / ".join(parts))


def norm_path(path: str | None) -> str | None:
    """Same spelling for the same file: Chrome writes 'd:\\...', Windows events 'D:\\...'."""
    if path and len(path) > 1 and path[1] == ":":
        return path[0].upper() + path[1:]
    return path


def _under(path: str, folder: str) -> bool:
    folder = folder.rstrip("\\/")
    return path.startswith(folder) and path[len(folder):len(folder) + 1] in ("\\", "/")


# Ordinary SQLite rowids are reused after deleting the last row. Bookmarks, links
# in chats and pack names must never start pointing at a different capture/file.
# Keep the highest retired id without rewriting large existing tables. Compute
# the next id *inside* INSERT so a second writer cannot claim it in between.
def next_id_sql(table: str) -> str:
    assert table in ("uploads", "captures")
    return (f"max(coalesce((SELECT max(id) FROM {table}), 0), "
            f"coalesce((SELECT CAST(value AS INTEGER) FROM meta WHERE key='retired:{table}'), 0)) + 1")


# Two-character words. Every trigram that STARTS with one is in the trigram index, with its
# rows, so that finds the word anywhere but at the end of a text. The last two characters,
# if one of them is Chinese, Japanese or Korean, get a small index of their own. Partial:
# Latin text costs nothing. About 0.7% of a long history.
_CJK_FROM = "\u2e80"
_SEARCHED = {"lines": "text", "file_events": "search_text", "web_visits": "search_text"}


def _tail_index(table: str) -> str:
    col = _SEARCHED[table]
    return (f"CREATE INDEX IF NOT EXISTS idx_{table}_tail ON {table}(substr({col}, -2) COLLATE NOCASE)"
            f" WHERE {_ends_in_cjk(col)}")


def _ends_in_cjk(col: str) -> str:
    return f"max(substr({col}, -2, 1), substr({col}, -1)) >= '{_CJK_FROM}'"


# Ways to put matches in time order. Following the links of the matching lines costs about 1 us each,
# wherever in the history they are. Looking at the text of screenshots, newest first, costs 10-20 us
# each, found or not, and can stop early. A pack (links.py) costs 1-10 ms for 256 of them. So: follow
# a few links at once, look for frequent words on the newest screenshots, and gather every matching
# line only for what is older than that.
_MANY_LINES = 4_000
_FEW_LINKS = 5_000
_SOME_LINKS = 60_000
_RECENT_FRAMES = 1_000
_RECENT_PACKS = 4

CACHE_MB = 64  # see Store.__init__
_LINE_BATCH = 128  # Bound temporary mappings and SQL parameter counts, even on large imports.


class Store:
    def __init__(self, db_path: Path | str, key: bytes | None = None, *,
                 allow_plain: bool = False, threads: bool = False) -> None:
        # Safe mode on? The recorder / browser watcher set this from settings.json.
        # True by default so tools that clean OLD data (redact_existing) always redact.
        self.redact_enabled = True
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        plain = is_plain_sqlite(self.db_path)
        if plain and not allow_plain:  # allow_plain: only tools/encrypt_existing.py
            raise RuntimeError(
                f"{self.db_path} is not encrypted yet (made before week 3, step 3).\n"
                "Stop `record`, then run once:  python tools/encrypt_existing.py")
        # The master key (also used for screenshots). key.dpapi sits next to the database.
        self.key = key if key is not None else load_key(self.db_path.parent)
        # timeout: if another connection is writing, wait up to 10 s instead of failing.
        # threads=True: the web UI shares ONE connection between request threads (it
        # keeps the 64 MB cache warm); it then takes self.lock around every use.
        self._attach(sqlcipher3.connect(str(self.db_path), timeout=30, check_same_thread=not threads))
        try:
            self._open(plain)
        except BaseException:          # 12-26: Windows can't move or replace a file that is still open
            self.conn.close()
            raise

    def _open(self, plain: bool) -> None:
        self.todo_changed = threading.Event()
        # The key MUST be the first thing said to the database, before any read.
        if not plain:
            self.conn.execute(db_key_pragma(self.key))
        self.conn.execute("PRAGMA busy_timeout = 30000")
        # Keep up to 64 MB of (decrypted) pages in memory. SQLCipher's default (~8 MB)
        # was too small: pages fell out and were decrypted again and again.
        # Measured 2026-11-24 on a 113 MB database (tools/bench_search.py):
        #   default 121 ms, 16 MB 77 ms, 64 MB 73 ms, 256 MB 72 ms; memory +13 MB.
        # It's an upper limit, not a reservation: memory is only used as pages are read.
        self.conn.execute(f"PRAGMA cache_size = -{CACHE_MB * 1024}")  # negative = KB
        # WAL lets the screen recorder and the file watcher (two threads, two
        # connections) write to the same database without "database is locked".
        fresh = not self.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'captures'").fetchone()
        self.conn.execute("PRAGMA journal_mode=WAL")
        if fresh:
            # In one go. Forty small commits would each wait for the disk.
            new = ";".join((*links.NEW, WORDS.format("lines_fts")))
            self.conn.executescript(f"BEGIN IMMEDIATE;{SCHEMA};{new};COMMIT;")
            with self.conn:
                tidy_blocks(self.conn, "lines_fts")
            self.index_word_ends()  # older histories get it from the recorder's background upkeep
        else:
            self.conn.executescript(SCHEMA)
            if self.links.state() is None and not self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE name = 'lines_fts'").fetchone():
                self.conn.executescript(OLDER)
        # Columns added after a table already existed: CREATE TABLE IF NOT EXISTS
        # won't add them to an old table, so add them by hand.
        run_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(runs)")}
        for col in ("masked", "redacted", "skipped_self"):
            if col not in run_cols:
                self.conn.execute(f"ALTER TABLE runs ADD COLUMN {col} INTEGER DEFAULT 0")
        memories.upgrade(self.conn)

        self._repair_history()

    def _attach(self, conn) -> None:
        """What reading a history needs, whoever opened it (phone_records.py has its own way)."""
        self.conn = conn
        self.lock = threading.RLock()
        self.links = links.Links(conn, self.lock)
        conn.create_function("folded", 1, _folded, deterministic=True)

    def index_word_ends(self) -> bool:
        """Add the indexes for two-character words to a history that predates them. Takes a
        second or two per gigabyte and blocks other writers meanwhile, so opening a profile
        never does it. Search works without them, by reading every line. True: built now."""
        if self.has_word_ends():
            return False
        for table in _SEARCHED:
            with self.conn:
                self.conn.execute(_tail_index(table))
        return True

    def has_word_ends(self) -> bool:
        return self.conn.execute("SELECT count(*) FROM sqlite_master WHERE type = 'index' AND name IN ("
                                 + ",".join("?" for _ in _SEARCHED) + ")",
                                 [f"idx_{table}_tail" for table in _SEARCHED]).fetchone()[0] == len(_SEARCHED)

    def _containing(self, query: str, table: str) -> tuple[str, tuple, bool]:
        """(SQL, its arguments, indexed): ids, as `lid`, of the rows whose text contains the
        normalized query. indexed: without reading every row. Some ids may come twice."""
        if len(query) >= 3 and table == "lines":
            if len(query) == 3:
                return "SELECT rowid AS lid FROM lines_fts WHERE lines_fts MATCH ?", (threes(query),), True
            test, like = says(query)
            return ("SELECT l.id AS lid FROM lines_fts f CROSS JOIN lines l ON l.id = f.rowid"
                    f" WHERE f.lines_fts MATCH ? AND {test}", (threes(query), like), True)
        if len(query) >= 3:
            return (f"SELECT rowid AS lid FROM {table}_fts WHERE {table}_fts MATCH ?",
                    ('"' + query.replace('"', '""') + '"',), True)
        col = _SEARCHED[table]
        if len(query) == 2 and max(query) >= _CJK_FROM and _caseless(query):
            sql = (f"SELECT doc AS lid FROM temp.{table}_terms WHERE term >= ? AND term <= ?"
                   f" UNION ALL SELECT id FROM {table} INDEXED BY idx_{table}_tail"
                   f" WHERE substr({col}, -2) = ? COLLATE NOCASE AND {_ends_in_cjk(col)}")
            args = (query.lower(), query.lower() + "\U0010ffff", query)
            try:
                self.conn.execute(word_list(table))
                self.conn.execute(sql + " LIMIT 0", args)
                return sql, args, True
            except sqlcipher3.Error:
                pass  # this history has no index of word ends yet
        return f"SELECT id AS lid FROM {table} WHERE {col} LIKE ? ESCAPE '\\'", (_like(query),), False

    def _repair_history(self) -> None:
        """One upgrade for old installs: retention used to leave stale FTS postings."""
        marker = "history_repaired_v1"
        if self.get_meta(marker):
            return
        with self.conn:
            # Serialise upgrades from the recorder, file writer and UI connections.
            if not self.conn.execute("INSERT OR IGNORE INTO meta VALUES (?, '1')", (marker,)).rowcount:
                return
            for fts in ("file_events_fts", "web_visits_fts"):
                self.conn.execute(f"INSERT INTO {fts} ({fts}) VALUES ('rebuild')")
            self.prune_references()

    def retire_ids(self, table: str) -> None:
        """Called in the transaction removing rows. Preserve the old high-water mark."""
        assert table in ("uploads", "captures")
        key = "retired:" + table
        self.conn.execute(
            f"INSERT OR REPLACE INTO meta (key, value) SELECT ?, max(id) FROM {table} "
            "HAVING max(id) > coalesce((SELECT CAST(value AS INTEGER) FROM meta WHERE key=?), 0)",
            (key, key))

    def prune_references(self) -> None:
        """Prune only orphaned references, in the caller's transaction. set_meta would commit."""
        def alive(cid, table="captures"):
            if not isinstance(cid, (int, str)):
                return False
            return self.conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (str(cid),)).fetchone() is not None

        def keep(key, item):
            if key.startswith("shot:"):
                return alive(key[5:])
            if key.startswith("sess:") and "start" in item and "end" in item:
                return self.conn.execute("SELECT 1 FROM captures WHERE ts BETWEEN ? AND ? LIMIT 1",
                                         (item["start"], item["end"])).fetchone() is not None
            return True

        def read(key):
            try:
                data = json.loads(self.get_meta(key) or "{}")
            except ValueError:
                return {}
            return data if isinstance(data, dict) else {}

        def save(key, old, new):
            if new != old:
                self.conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                                  (key, json.dumps(new, ensure_ascii=False)))

        for name in ("favs", "kept_shots"):
            data = read(name)
            save(name, data, {k: v for k, v in data.items() if alive(k)})
        for name in ("notes", "favs_items"):
            data = read(name)
            save(name, data, {k: v for k, v in data.items() if isinstance(v, dict) and keep(k, v)})

        items = read("favs_items")
        order = read("favs_order")
        save("favs_order", order, {
            k: [x for x in keys if isinstance(x, str) and (x in items if x.startswith("sess:") else keep(x, {}))]
            for k, keys in order.items() if isinstance(keys, list)
        })
        days = read("day_pins")
        save("day_pins", days, {
            k: [v for v in pins if isinstance(v, dict) and
                (v.get("kind") not in ("shot", "sess") or alive(v.get("id")))]
            for k, pins in days.items() if isinstance(pins, list)
        })
        pins = read("lib_pins")
        if pins:
            has_uploads = self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='uploads'").fetchone()
            save("lib_pins", pins, {
                k: [i for i in ids if (alive(i) if k == "picture" else has_uploads and alive(i, "uploads"))]
                for k, ids in pins.items() if isinstance(ids, list)
            })

    def close(self) -> None:
        with self.lock:                        # not under the hands of a thread that is still reading
            self.conn.close()

    # ---------------------------------------------------------------- writing
    def add(self, *, ts: float, image_path: str, dhash: str, app: str,
            window_title: str, size: tuple[int, int], text: str,
            ocr_ms: float | None = None, before_commit: Callable[[], None] | None = None,
            smart_media=None) -> int:
        if self.redact_enabled:
            window_title, text, _ = redact_capture(window_title, text)
        with self.conn:  # one transaction: everything is written, or nothing
            cur = self.conn.execute(
                "INSERT INTO captures (id, ts, image_path, dhash, app, window_title,"
                f" width, height, ocr_ms) VALUES ({next_id_sql('captures')}, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, image_path, dhash, app, window_title, size[0], size[1], ocr_ms),
            )
            capture_id = cur.lastrowid
            self._index_text(capture_id, text, window_title)
            if smart_media is not None and image_path:
                smart_media.register(capture_id, image_path)
            elif image_path and image_path.endswith(".dmd.enc"):
                from . import delta
                delta.register_existing(self, capture_id, image_path)
            if before_commit:
                before_commit()  # cancel atomically if privacy changed during a slow write
        self.pack_links()
        return capture_id

    def pack_links(self) -> None:
        """After every 256th screenshot. That is saved already: whatever goes wrong here is tried
        again with the next one, and until then its links stay as they are."""
        with self.lock:
            try:
                while self.links.due():
                    self.links.pack_one()
            except (sqlcipher3.Error, ValueError) as e:
                print(f"[store] links not packed yet: {type(e).__name__}")

    def add_copied(self, *, ts: float, image_path: str, dhash: str, app: str, window_title: str,
                   size: tuple[int, int], lines: list[str], ocr_ms: float | None = None) -> int:
        """12-11: a screenshot copied from another memory (merge): its lines are already
        normalized and cleaned, and the caller commits (in batches: one commit per screenshot
        is most of a merge's time on Windows), then calls pack_links()."""
        if self.redact_enabled:
            window_title, text, _ = redact_capture(window_title, "\n".join(lines))
            lines = text.splitlines()
        cur = self.conn.execute(
            "INSERT INTO captures (id, ts, image_path, dhash, app, window_title,"
            f" width, height, ocr_ms) VALUES ({next_id_sql('captures')}, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, image_path, dhash, app, window_title, size[0], size[1], ocr_ms),
        )
        self._link_lines(cur.lastrowid, list(dict.fromkeys(x for x in lines if x)))
        return cur.lastrowid

    def _index_text(self, capture_id: int, text: str, window_title: str | None) -> None:
        # Safe mode: sensitive content (card numbers, keys, codes) is replaced HERE, at
        # the only door into the text index, so nothing slips past if a caller forgets.
        # The window title is treated as one more line, so it's searchable too.
        raw = f"{window_title or ''}\n{text}"
        if self.redact_enabled:
            raw = redact(raw)[0]
        self._link_lines(capture_id, split_lines(raw))

    def _link_lines(self, capture_id: int, lines: list[str]) -> None:
        """Link unique cleaned lines in the caller's write transaction.

        Re-read each batch from the database. Caching IDs across captures
        would let a deletion on another connection leave stale matches.
        """
        table = self.links.table()
        for start in range(0, len(lines), _LINE_BATCH):
            batch = lines[start:start + _LINE_BATCH]
            hashes = [line_hash(t) for t in batch]
            marks = ",".join("?" for _ in batch)
            known = {}
            for h, text, lid in self.conn.execute(
                    f"SELECT h, text, id FROM lines WHERE h IN ({marks})", hashes):
                known.setdefault((h, text), lid)
            ids = []
            # Resolve collisions by exact text and give new lines IDs in
            # first-seen order, independent of SQL result ordering.
            for h, text in zip(hashes, batch):
                lid = known.get((h, text))
                if lid is None:
                    lid = self.conn.execute(
                        "INSERT INTO lines (h, text) VALUES (?, ?)", (h, text)).lastrowid
                    self.conn.execute("INSERT INTO lines_fts (rowid, text) VALUES (?, ?)", (lid, text))
                ids.append(lid)
            # Parameter 1 is the common capture ID. No text is interpolated.
            values = ",".join("(?1,?)" for _ in ids)
            self.conn.execute(
                f"INSERT OR IGNORE INTO {table} (capture_id, line_id) VALUES {values}",
                (capture_id, *ids))

    # ---------------------------------------------------------------- reading
    def search(self, query: str, limit: int = 20, since: float | None = None,
               until: float | None = None, *, line_ids: tuple[int, ...] | None = None,
               group_episodes: bool = True) -> list[Hit]:
        """Find sightings, newest first. line_ids is for internally verified OCR token matches.
        A comparison can request individual frames to distinguish nearby documents.
        """
        query = normalize(query).strip()  # same rules as stored text
        if not query or limit <= 0:
            return []

        lo = since if since is not None else float("-inf")
        hi = until if until is not None else float("inf")
        if lo >= hi or line_ids is not None and not line_ids:
            return []
        # Keep lookups of line IDs, captures and snippets on the same snapshot.
        # Cleanup on a second connection can delete a line between queries.
        with self.links.moment():
            return self._sightings(self.newest(query, lo, hi, line_ids), query, limit, group_episodes)

    def newest(self, query: str, lo: float, hi: float, line_ids: tuple[int, ...] | None = None):
        """(id, ts, app, the first line with the normalized query, image_path, window_title) of every
        screenshot in [lo, hi) that shows it, newest first. Read it inside links.moment()."""
        wanted = _Wanted(self, query, line_ids)
        if wanted.few == []:
            return
        state, packs = self.links.state(), []
        if state is not None:
            packs = [(last, number) for number, _, first, last in self.links.contents() if first < hi and last >= lo]
            if packs and wanted.few is not None:
                wanted.groups = self.links.groups(wanted.few)
                packs = [x for x in packs if x[1] // links.GROUP in wanted.groups]
        loose = self._loose(wanted, state and state[0], lo, hi)
        if not packs:
            yield from loose
            return
        if len(packs) <= 4 * _RECENT_PACKS:      # one day, or a short history
            wanted.patience = len(packs)
        rows = heapq.merge(loose, *(self._packed(wanted, number, last, lo, hi) for last, number in packs),
                           key=lambda row: (row[1], row[0]), reverse=True)
        try:
            yield from (row for row in rows if row[3])
        finally:
            rows.close()
            loose.close()

    def _packed(self, wanted, number, last, lo, hi):
        # Its turn comes when everything newer is through. Until then it stays closed.
        yield math.inf, last, "", 0, "", ""
        if wanted.groups is not None and number // links.GROUP not in wanted.groups:
            return
        pack = self.links.pack(number)
        first = pack.first_of(wanted.places(pack.ids))
        for cid, ts, app, path, title in self.conn.execute(
                "SELECT c.id, c.ts, c.app, c.image_path, c.window_title FROM json_each(?) CROSS JOIN captures c"
                " ON c.id = value WHERE c.ts >= ? AND c.ts < ? ORDER BY c.ts DESC, c.id DESC",
                (json.dumps(list(first)), lo, hi)).fetchall():
            yield cid, ts, app, first[cid], path, title

    def _loose(self, wanted, start, lo, hi):
        """The same for the screenshots that aren't packed. start: the first of them, None: a history
        from before packs, however long."""
        table = self.links.table()
        if wanted.few is not None:
            few = json.dumps(wanted.few)
            if start is not None or wanted.test is None or self._count_links(few, _FEW_LINKS + 1) <= _FEW_LINKS:
                yield from self._linked(table, few, lo, hi)
                return
        recent = lo
        if start is None and self._recent_from(lo, hi, 4 * wanted.frames) > lo:
            recent = self._recent_from(lo, hi, wanted.frames)
        yield from self._seen(wanted, table, start or 0, recent, hi)
        if recent > lo:
            every = json.dumps(wanted.every())
            if self._count_links(every, _SOME_LINKS) < _SOME_LINKS:
                yield from self._linked(table, every, lo, recent)
            else:
                yield from self._seen(wanted, table, 0, lo, recent)

    def _seen(self, wanted, table, start, lo, hi):
        """By the text of each screenshot, newest first."""
        # The unpacked ones may be older than the packed ones (a merge): find them by id, then sort.
        rows = self._rows(f"SELECT id, ts, app, image_path, window_title FROM captures"
                          f" {'NOT INDEXED' if start else 'INDEXED BY idx_captures_ts'}"
                          " WHERE id >= ? AND ts >= ? AND ts < ? ORDER BY ts DESC, id DESC", (start, lo, hi))
        try:
            while part := list(islice(rows, 32)):
                first = dict(self.conn.execute(
                    f"SELECT value, (SELECT x.line_id FROM {table} x CROSS JOIN lines l ON l.id = x.line_id"
                    f" WHERE x.capture_id = value AND {wanted.test} ORDER BY x.line_id LIMIT 1) FROM json_each(?)",
                    (wanted.like, json.dumps([row[0] for row in part]))))
                for cid, ts, app, path, title in part:
                    if first[cid] is not None:
                        yield cid, ts, app, first[cid], path, title
        finally:
            rows.close()

    def _linked(self, table, lids, lo, hi):
        """By the links of these lines (a JSON list), however old they are."""
        return self._rows(
            "SELECT c.id, c.ts, c.app, m.lid, c.image_path, c.window_title FROM"
            f" (SELECT capture_id AS cid, min(line_id) AS lid FROM {table}"
            "  WHERE line_id IN (SELECT value FROM json_each(?)) GROUP BY capture_id) m"
            " CROSS JOIN captures c ON c.id = m.cid WHERE c.ts >= ? AND c.ts < ? ORDER BY c.ts DESC, c.id DESC",
            (lids, lo, hi))

    def _count_links(self, lids, limit):
        return self.conn.execute("SELECT count(*) FROM (SELECT 1 FROM capture_lines WHERE line_id IN"
                                 " (SELECT value FROM json_each(?)) LIMIT ?)", (lids, limit)).fetchone()[0]

    def _recent_from(self, lo, hi, frames):
        """Start of the newest `frames` screenshots in [lo, hi). lo: there are no more than that."""
        row = self.conn.execute("SELECT ts FROM captures INDEXED BY idx_captures_ts WHERE ts >= ? AND ts < ?"
                                " ORDER BY ts DESC LIMIT 1 OFFSET ?", (lo, hi, frames)).fetchone()
        # Every screenshot of that same instant belongs to the older part.
        return lo if row is None else max(lo, math.nextafter(row[0], math.inf))

    def _rows(self, sql, args):
        rows = self.conn.execute(sql, args)
        try:
            yield from rows
        finally:
            rows.close()

    def _sightings(self, frames, query, limit, group_episodes) -> list[Hit]:
        """Build groups newest-first. The latest match owns the text and id.
        An older matching image can improve its illustration, never its identity."""
        hits: list[Hit] = []
        line_for_hit = []
        hit = last_day = best = None
        crosses_midnight = want_image = False
        try:
            for cid, ts, app, lid, path, title in frames:
                app = app or ""
                if (group_episodes and hit is not None and hit.app == app and hit.last_ts - ts <= EPISODE_GAP_SEC
                        and (not crosses_midnight or date.fromtimestamp(ts) == last_day)):
                    hit.ts = ts
                    hit.frames += 1
                    if want_image and path:
                        title = title or ""
                        rank = (_image_rank(path), title == hit.window_title)
                        if rank > best:
                            best = rank
                            want_image = best < (3, True)
                            hit.match_image = MatchImage(cid, ts, path, title)
                    continue
                if len(hits) == limit:
                    break
                # Most ten-minute groups fit in one local day. Check each
                # member's local date only when this window spans midnight.
                # Negative timestamps may be unsupported on Windows.
                last_day = date.fromtimestamp(ts)
                crosses_midnight = (ts < EPISODE_GAP_SEC or
                                    date.fromtimestamp(ts - EPISODE_GAP_SEC) != last_day)
                title = title or ""
                best = (_image_rank(path), True)
                want_image = best < (3, True)
                hit = Hit(cid, ts, path, app, title, "", ts, 1)
                hits.append(hit)
                line_for_hit.append(lid)
        finally:
            frames.close()  # ends its query before the caller's read transaction ends
        # Only fetch the selected OCR lines. Batch them instead of querying
        # once per group or retransmitting long lines for every matching frame.
        for start in range(0, len(hits), 500):
            ids = line_for_hit[start:start + 500]
            slots = ",".join("?" for _ in ids)
            texts = dict(self.conn.execute(f"SELECT id, text FROM lines WHERE id IN ({slots})", ids))
            for i, lid in enumerate(ids, start):
                hits[i].snippet = make_snippet(texts[lid], query)
        return hits

    def capture_text(self, capture_id: int) -> str:
        """Rebuild a screenshot's text (lines in first-ever-seen order)."""
        return "\n".join(text for _, text in self.links.texts((capture_id,))[capture_id])

    def get(self, capture_id: int) -> tuple[float, str] | None:
        return self.conn.execute(
            "SELECT ts, image_path FROM captures WHERE id = ?", (capture_id,)
        ).fetchone()

    def stats(self) -> dict:
        n, first, last, avg_ocr = self.conn.execute(
            "SELECT COUNT(*), MIN(ts), MAX(ts), AVG(ocr_ms) FROM captures").fetchone()
        n_lines, line_chars = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM lines").fetchone()
        return {"captures": n, "first_ts": first, "last_ts": last, "avg_ocr_ms": avg_ocr,
                "unique_lines": n_lines, "unique_chars": line_chars}

    # ------------------------------------------------------------ file events
    def add_file_events(self, events: Iterable, batch: int = 500) -> int:
        """Save FileEvents (see files.py). Returns how many were saved.
        Prepares each batch outside the write transaction so walking disk and
        normalizing text never hold the SQLite write lock."""
        n = 0
        rows: list[tuple] = []

        def flush() -> None:
            nonlocal n
            if not rows:
                return
            with self.conn:
                for row in rows:
                    row_id = self.conn.execute(
                        "INSERT INTO file_events (ts, kind, path, src_path, is_dir, size, mtime,"
                        " search_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row,
                    ).lastrowid
                    self.conn.execute(
                        "INSERT INTO file_events_fts (rowid, search_text) VALUES (?, ?)",
                        (row_id, row[7]))
                    n += 1
            rows.clear()

        for ev in events:
            if self.in_pause(ev.ts):
                continue
            # A redacted path could open an unrelated file. Omit the whole event instead.
            if self.redact_enabled and any(redact(path)[1] for path in (ev.path, ev.src_path) if path):
                continue
            rows.append((ev.ts, ev.kind, norm_path(ev.path), norm_path(ev.src_path), int(ev.is_dir),
                         ev.size, ev.mtime, _search_text(ev.path, ev.src_path)))
            if len(rows) >= batch:
                flush()
        flush()
        return n

    def find_files(self, query: str, limit: int = 10) -> list[FileTrail]:
        """Answer "where did that file go?" for files whose name matches `query`.

        Looks in file events AND browser downloads (a file downloaded while the
        recorder wasn't running still has a download record).
        """
        query = normalize(query).strip()
        if not query:
            return []
        q = query.lower()
        downloads = [(target, ts) for ts, target in self.conn.execute("SELECT ts, target_path FROM web_downloads")
                     if q in normalize(target.replace("\\", "/").rstrip("/").rpartition("/")[2]).lower()]
        source, args, _ = self._containing(query, "file_events")
        # Files with real activity (download, rename, move...) first, newest first;
        # files we only know from the first-run snapshot after them. SQLite sorts:
        # a short word can match most of a disk, and only the first few are shown.
        seeds = self.conn.execute(
            "SELECT path FROM (SELECT path, CASE WHEN kind != 'snapshot' THEN ts END AS real, ts FROM file_events"
            f" WHERE id IN ({source}) AND is_dir = 0"
            " UNION ALL SELECT json_extract(value, '$[0]'), json_extract(value, '$[1]'), json_extract(value, '$[1]') FROM json_each(?))"
            " GROUP BY path ORDER BY MAX(real) IS NULL, MAX(real) DESC, MAX(ts) DESC, path", (*args, json.dumps(downloads)))
        trails: list[FileTrail] = []
        covered: set[str] = set()
        try:
            for seed, in seeds:
                if len(trails) >= limit:
                    break
                if seed not in covered:
                    paths = self._connected_paths(seed)
                    covered |= paths
                    trails.append(self._build_trail(paths))
        finally:
            seeds.close()
        return trails

    def _connected_paths(self, seed: str, cap: int = 100) -> set[str]:
        """All paths linked to `seed` by moves/renames, in both directions."""
        seen, todo = {seed}, [seed]
        while todo and len(seen) < cap:
            p = todo.pop()
            for path, src in self.conn.execute(
                    "SELECT path, src_path FROM file_events WHERE kind = 'moved' AND is_dir = 0"
                    " AND (path = ? OR src_path = ?)", (p, p)):
                for q in (path, src):
                    if q and q not in seen:
                        seen.add(q)
                        todo.append(q)
        return seen

    def _build_trail(self, paths: set[str]) -> FileTrail:
        marks = ",".join("?" * len(paths))
        events = self.conn.execute(
            f"SELECT ts, kind, path, src_path, size FROM file_events WHERE is_dir = 0"
            f" AND (path IN ({marks}) OR src_path IN ({marks})) ORDER BY ts, id",
            [*paths, *paths]).fetchall()
        # Browser downloads become a "downloaded" step (the URL goes in the src slot).
        downloads = self.conn.execute(
            f"SELECT ts, 'downloaded', target_path, url, size FROM web_downloads"
            f" WHERE target_path IN ({marks})", list(paths)).fetchall()
        # A download and the file watcher's "created" describe the same moment: keep one.
        dl_paths = {d[2] for d in downloads}
        events = [e for e in events if not (e[1] == "created" and e[2] in dl_paths)]
        events = sorted(events + downloads, key=lambda e: e[0])
        last_ts, last_kind, last_path = events[-1][0], events[-1][1], events[-1][2]
        trail = FileTrail(name=Path(last_path).name, events=events)
        current = None if last_kind == "deleted" else last_path

        # A whole FOLDER may have been moved/renamed/deleted afterwards.
        for kind, folder, new_folder in self.conn.execute(
                "SELECT kind, src_path, path FROM file_events WHERE is_dir = 1 AND ts > ?"
                " ORDER BY ts", (last_ts,)):
            if current is None:
                break
            if kind == "moved" and folder and _under(current, folder):
                current = new_folder + current[len(folder.rstrip("\\/")):]
                trail.note = "its folder was moved or renamed"
            elif kind == "deleted" and _under(current, new_folder):
                current = None
                trail.note = "its folder was deleted (or moved outside the watched folders)"

        trail.current_path = current
        # Was this file a browser download? Match on any path in its history.
        trail.downloaded_from = self.conn.execute(
            f"SELECT ts, url, page_url FROM web_downloads WHERE target_path IN ({marks})"
            " ORDER BY ts LIMIT 1", list(paths)).fetchone()
        trail.exists = bool(current) and os.path.exists(current)
        if current and not trail.exists and not trail.note:
            trail.note = "not found there now (moved while DeskMemory wasn't running?)"
        return trail

    # ---------------------------------------------------------- browser history
    def add_web_visits(self, visits: Iterable, batch: int = 500) -> int:
        """Save browser visits in small write batches so a first-run import of tens
        of thousands of visits never locks out the recorder or file watcher."""
        from .browser import page_text_for_search
        n = 0
        rows: list[tuple] = []

        def flush() -> None:
            nonlocal n
            if not rows:
                return
            with self.conn:
                for row in rows:
                    row_id = self.conn.execute(
                        "INSERT INTO web_visits (ts, browser, url, title, domain, duration, search_text)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?)", row).lastrowid
                    self.conn.execute(
                        "INSERT INTO web_visits_fts (rowid, search_text) VALUES (?, ?)",
                        (row_id, row[6]))
                    n += 1
            rows.clear()

        for v in visits:
            if self.in_pause(v.ts):
                continue
            title, url = v.title, v.url
            if self.redact_enabled:
                title = redact(title or "")[0]
                url = _safe_url(url)
                if not url:
                    continue
            rows.append((v.ts, v.browser, url, title, v.domain, v.duration,
                         normalize(page_text_for_search(title, url))))
            if len(rows) >= batch:
                flush()
        flush()
        return n

    def add_web_downloads(self, downloads: Iterable, batch: int = 500) -> int:
        n = 0
        rows: list[tuple] = []

        def flush() -> None:
            nonlocal n
            if not rows:
                return
            with self.conn:
                for row in rows:
                    self.conn.execute(
                        "INSERT INTO web_downloads (ts, browser, target_path, url, page_url, size)"
                        " VALUES (?, ?, ?, ?, ?, ?)", row)
                    n += 1
            rows.clear()

        for d in downloads:
            if self.in_pause(d.ts):
                continue
            url, page = d.url, d.page_url
            if self.redact_enabled:
                if redact(d.target_path or "")[1]:
                    continue
                url, page = _safe_url(url), _safe_url(page)
            rows.append((d.ts, d.browser, norm_path(d.target_path), url, page, d.size))
            if len(rows) >= batch:
                flush()
        flush()
        return n

    def search_web(self, query: str, limit: int = 15) -> list[WebHit]:
        """Pages whose title / site / path match, one row per URL, latest first."""
        from .browser import url_to_query
        query = normalize(url_to_query(query)).strip()
        if not query:
            return []
        source, args, _ = self._containing(query, "web_visits")
        rows = self.conn.execute(
            f"""SELECT url, MAX(title), MAX(domain), MAX(browser), MIN(ts), MAX(ts),
                       COUNT(*), COALESCE(SUM(duration), 0)
                FROM web_visits WHERE id IN ({source})
                GROUP BY url ORDER BY MAX(ts) DESC LIMIT ?""", (*args, limit)).fetchall()
        return [WebHit(*r) for r in rows]

    def delete_noise_web_visits(self) -> int:
        """Remove login-redirect pages imported before the noise filter existed."""
        from .browser import is_noise_page
        rows = self.conn.execute("SELECT id, url, title, search_text FROM web_visits").fetchall()
        bad = [(i, st) for i, url, title, st in rows if is_noise_page(url, title or "")]
        with self.conn:
            for row_id, st in bad:
                # External-content FTS: tell the index the row is going away.
                self.conn.execute("INSERT INTO web_visits_fts (web_visits_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM web_visits WHERE id = ?", (row_id,))
        return len(bad)

    def clean_web_downloads(self) -> int:
        """Fix rows saved by older versions: strip file contents from data: URLs,
        and spell drive letters the same way. Returns how many rows changed."""
        from .browser import clean_url
        changed = 0
        with self.conn:
            for row_id, target, url, page in self.conn.execute(
                    "SELECT id, target_path, url, page_url FROM web_downloads").fetchall():
                new = (norm_path(target), clean_url(url or ""), clean_url(page or ""))
                if new != (target, url or "", page or ""):
                    self.conn.execute("UPDATE web_downloads SET target_path = ?, url = ?,"
                                      " page_url = ? WHERE id = ?", (*new, row_id))
                    changed += 1
        return changed

    # ------------------------------------------------------------- run stats
    def start_run(self, ts: float) -> int:
        with self.conn:
            return self.conn.execute(
                "INSERT INTO runs (started, updated) VALUES (?, ?)", (ts, ts)).lastrowid

    def update_run(self, run_id: int, **fields) -> None:
        # Only columns the table has: a new counter without its column must cost us
        # that one number, not stop the recorder (it did, 12-04: skipped_self).
        known = {r[1] for r in self.conn.execute("PRAGMA table_info(runs)")}
        fields = {k: v for k, v in fields.items() if k in known}
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.conn:
            self.conn.execute(f"UPDATE runs SET {cols} WHERE id = ?", (*fields.values(), run_id))

    # ------------------------------------------------------- forgetting things
    def delete_captures(self, capture_ids: list[int]) -> list[str]:
        """Delete screenshots completely: their rows, their links, and any line of text
        that no other screenshot uses. Returns image paths (relative) to delete from disk."""
        if not capture_ids:
            return []
        with self.conn:
            self.conn.execute("CREATE TEMP TABLE IF NOT EXISTS _del (id INTEGER PRIMARY KEY)")
            self.conn.execute("DELETE FROM _del")
            self.conn.executemany("INSERT OR IGNORE INTO _del VALUES (?)", [(i,) for i in capture_ids])
            self.retire_ids("captures")
            paths = [p for (p,) in self.conn.execute(
                "SELECT image_path FROM captures WHERE id IN (SELECT id FROM _del)")]
            from . import delta
            delta.forgetting(self)
            alone = self.links.forget(i for (i,) in self.conn.execute("SELECT id FROM _del").fetchall())
            self.conn.execute("DELETE FROM captures WHERE id IN (SELECT id FROM _del)")
            if self.has_legacy_table():
                self.conn.execute("DELETE FROM captures_fts WHERE rowid IN (SELECT id FROM _del)")
            self.prune_references()
            # Lines that now belong to no screenshot at all are removed too
            # (otherwise their text would still be searchable).
            for line_id, text in self.conn.execute("SELECT l.id, l.text FROM json_each(?) CROSS JOIN lines l"
                                                   " ON l.id = value", (json.dumps(alone),)).fetchall():
                self.conn.execute("INSERT INTO lines_fts (lines_fts, rowid, text) VALUES ('delete', ?, ?)",
                                  (line_id, text))
                self.conn.execute("DELETE FROM lines WHERE id = ?", (line_id,))
        return paths

    def captures_between(self, start: float, end: float) -> list[int]:
        return [i for (i,) in self.conn.execute(
            "SELECT id FROM captures WHERE ts >= ? AND ts < ?", (start, end))]

    def delete_activity_between(self, start: float, end: float) -> int:
        """File activity and browser history in [start, end) (12-09: "delete these hours")."""
        n = 0
        with self.conn:
            for table, fts in (("file_events", "file_events_fts"), ("web_visits", "web_visits_fts")):
                self.conn.execute(f"INSERT INTO {fts} ({fts}, rowid, search_text) "
                                  f"SELECT 'delete', id, search_text FROM {table} WHERE ts >= ? AND ts < ?",
                                  (start, end))
                n += self.conn.execute(f"DELETE FROM {table} WHERE ts >= ? AND ts < ?", (start, end)).rowcount
            n += self.conn.execute("DELETE FROM web_downloads WHERE ts >= ? AND ts < ?", (start, end)).rowcount
        return n

    def delete_everything(self) -> list[str]:
        """Every recording (screens, text, files, browser history, day notes, chats, projects, what the AI remembers) and import.
        Settings, sign-in and the app's own flags stay. Returns image paths to delete."""
        from . import slim
        with self.conn:
            self.retire_ids("captures")
            slim.drop(self.conn)
            self.links.clear()
            if self.conn.execute("PRAGMA table_info(cloud_files)").fetchone():
                self.conn.execute("DELETE FROM cloud_files")
            self.conn.execute("DELETE FROM meta WHERE key IN ('cloud_packs_retired', 'cloud_db_at')")
            paths = [p for (p,) in self.conn.execute("SELECT image_path FROM captures WHERE image_path != ''")]
            if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='uploads'").fetchone():
                self.retire_ids("uploads")
                paths.extend(p for (p,) in self.conn.execute("SELECT rel FROM uploads WHERE rel != ''"))
                self.conn.execute("DELETE FROM uploads")
                self.conn.execute("INSERT INTO uploads_fts (uploads_fts) VALUES ('delete-all')")
            for t in ("shot_refs", "shot_hashes", "captures", "lines", "file_events", "web_visits",
                      "web_downloads", "runs", "pauses", "chats", "projects", "project_items", "memories", "outside_events",
                      "outside_todos"):
                self.conn.execute(f"DELETE FROM {t}")
            if self.has_legacy_table():
                self.conn.execute("DELETE FROM captures_fts")
            for fts in ("lines_fts", "file_events_fts", "web_visits_fts"):
                self.conn.execute(f"INSERT INTO {fts} ({fts}) VALUES ('delete-all')")
            self.conn.execute("DELETE FROM meta WHERE key LIKE 'diary:%' OR key LIKE 'loops:%'"
                              " OR key IN ('memory_queue', 'memory_days', 'memory_old', 'dismissed-loops', 'found-log', 'loops_checked_at', 'todo_lists', 'todo_when',"
                              " 'todo_when_cursor', 'todo_alerted', 'notes', 'favs', 'favs_items', 'favs_order',"
                              " 'kept_shots', 'day_pins', 'lib_pins', 'pinned_chats', 'notices', 'storage_metrics_v1', 'outside')")
        return paths

    def captures_of_app(self, app: str) -> list[int]:
        return [i for (i,) in self.conn.execute(
            "SELECT id FROM captures WHERE LOWER(app) = LOWER(?)", (app,))]

    def captures_with_title_word(self, word: str) -> list[int]:
        from .privacy import contains_word
        return [i for i, t in self.conn.execute("SELECT id, window_title FROM captures")
                if t and contains_word(t, word)]

    def file_rows_under(self, folder: str) -> tuple[list, list]:
        """Match either end of a move and downloads saved inside the folder."""
        from .privacy import in_folder
        rows = [(i, st) for i, path, src, st in self.conn.execute(
            "SELECT id, path, src_path, search_text FROM file_events")
            if in_folder(path, [folder]) or (src and in_folder(src, [folder]))]
        downloads = [i for i, target in self.conn.execute("SELECT id, target_path FROM web_downloads")
                     if target and in_folder(target, [folder])]
        return rows, downloads

    def delete_file_events_under(self, folder: str) -> int:
        return self._delete_file_rows(*self.file_rows_under(folder))

    def file_rows_named(self, word: str) -> tuple[list, list]:
        """12-09: file events and downloads whose file NAME contains `word` (any case)."""
        from .privacy import name_excluded
        ev = [(i, st) for i, path, src, st, is_dir in self.conn.execute(
            "SELECT id, path, src_path, search_text, is_dir FROM file_events")
            if not is_dir and (name_excluded(path, [word]) or name_excluded(src, [word]))]
        dl = [i for i, target in self.conn.execute("SELECT id, target_path FROM web_downloads")
              if name_excluded(target, [word])]
        return ev, dl

    def delete_files_named(self, word: str) -> int:
        """Forget file activity and downloads of files whose name contains `word`."""
        return self._delete_file_rows(*self.file_rows_named(word))

    def _delete_file_rows(self, ev, dl) -> int:
        with self.conn:
            for row_id, st in ev:
                self.conn.execute("INSERT INTO file_events_fts (file_events_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM file_events WHERE id = ?", (row_id,))
            for row_id in dl:
                self.conn.execute("DELETE FROM web_downloads WHERE id = ?", (row_id,))
        return len(ev) + len(dl)

    def web_rows_by_domains(self, domains: list[str]) -> tuple[list, list]:
        """Match visits and either saved source of a download, once per row."""
        from urllib.parse import urlsplit
        rules = {d.lower().rstrip(".") for d in domains if d.rstrip(".")}

        def hit(d: str) -> bool:
            d = (d or "").lower().rstrip(".")
            return d in rules or any(d.endswith("." + rule) for rule in rules)

        def source(url):
            if not url:
                return False
            try:
                return hit(urlsplit(url[5:] if url.lower().startswith("blob:") else url).hostname)
            except ValueError:
                return False  # A malformed URL cannot establish a match for deletion.

        visits = [(i, st) for i, dom, st in self.conn.execute(
            "SELECT id, domain, search_text FROM web_visits") if hit(dom)]
        downloads = [i for i, url, page in self.conn.execute(
            "SELECT id, url, page_url FROM web_downloads")
            if source(url) or source(page)]
        return visits, downloads

    def delete_web_by_domains(self, domains: list[str]) -> int:
        """Forget visits and downloads for these sites (and their sub-domains)."""
        visits, downloads = self.web_rows_by_domains(domains)
        with self.conn:
            for row_id, st in visits:
                self.conn.execute("INSERT INTO web_visits_fts (web_visits_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM web_visits WHERE id = ?", (row_id,))
            self.conn.executemany("DELETE FROM web_downloads WHERE id = ?", [(i,) for i in downloads])
        return len(visits) + len(downloads)

    def reredact_web(self) -> int:
        """Apply today's URL/title cleaning to browser history saved earlier."""
        from .browser import page_text_for_search
        changed = 0
        rows = self.conn.execute("SELECT id, url, title, search_text FROM web_visits").fetchall()
        with self.conn:
            for row_id, url, title, st in rows:
                new_url, new_title = _safe_url(url), redact(title or "")[0]
                if (new_url, new_title) == (url, title or ""):
                    continue
                new_st = normalize(page_text_for_search(new_title, new_url))
                self.conn.execute("INSERT INTO web_visits_fts (web_visits_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("UPDATE web_visits SET url = ?, title = ?, search_text = ?"
                                  " WHERE id = ?", (new_url, new_title, new_st, row_id))
                self.conn.execute("INSERT INTO web_visits_fts (rowid, search_text) VALUES (?, ?)",
                                  (row_id, new_st))
                changed += 1
        return changed

    def compact(self) -> None:
        """Physically remove deleted data from the file (see the data: URL bug, 11-12)."""
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # ---- pauses ----------------------------------------------------------------------
    def pause_start(self, ts: float) -> None:
        with self.conn:
            if not self.conn.execute('SELECT 1 FROM pauses WHERE "end" IS NULL').fetchone():
                self.conn.execute("INSERT INTO pauses (start) VALUES (?)", (ts,))

    def pause_end(self, ts: float) -> None:
        with self.conn:
            self.conn.execute('UPDATE pauses SET "end" = ? WHERE "end" IS NULL', (ts,))

    def in_pause(self, ts: float | None) -> bool:
        if ts is None:
            return False
        return self.conn.execute(
            'SELECT 1 FROM pauses WHERE start <= ? AND ("end" IS NULL OR "end" >= ?) LIMIT 1',
            (ts, ts)).fetchone() is not None

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        todo = key.startswith("loops:") or key == "todo_lists"
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
            if todo:
                # This counter survives an immediate exit and also covers other
                # Store connections. The event is just a low-latency wake-up.
                self.conn.execute("INSERT INTO meta(key,value) VALUES ('todo-generation','1') "
                                  "ON CONFLICT(key) DO UPDATE SET value=value+1")
        if todo:
            self.todo_changed.set()

    # ------------------------------------------------------------ maintenance
    def has_legacy_table(self) -> bool:
        """True if this database still has the v1 per-screenshot text table."""
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'captures_fts'").fetchone() is not None

    def migrate_legacy(self) -> int:
        """Move v1 text (one blob per screenshot) into the v2 tables. Returns count."""
        rows = self.conn.execute(
            "SELECT rowid, text, window_title FROM captures_fts").fetchall()
        with self.conn:
            for capture_id, text, title in rows:
                if self.redact_enabled:
                    title, text, _ = redact_capture(title, text)
                    self.conn.execute("UPDATE captures SET window_title=? WHERE id=?", (title, capture_id))
                self._index_text(capture_id, text or "", title)
            self.conn.execute("DROP TABLE captures_fts")
        return len(rows)

    def rebuild_text(self) -> int:
        """Re-normalize every line (run after changing textnorm.py)."""
        ids = [cid for (cid,) in self.conn.execute("SELECT id FROM captures ORDER BY id")]
        texts = [(cid, self.capture_text(cid)) for cid in ids]
        from . import slim
        with self.conn:
            slim.drop(self.conn)
            self.links.clear()
            self.conn.execute("DELETE FROM lines")
            self.conn.execute("INSERT INTO lines_fts (lines_fts) VALUES ('delete-all')")
            for cid, text in texts:
                if self.redact_enabled:
                    title = self.conn.execute("SELECT window_title FROM captures WHERE id=?", (cid,)).fetchone()[0]
                    safe, text, _ = redact_capture(title, text)
                    if safe != title:
                        self.conn.execute("UPDATE captures SET window_title=? WHERE id=?", (safe, cid))
                self._index_text(cid, text, None)  # title is already one of the lines
        self.pack_links()
        return len(texts)


def threes(text: str) -> str:
    """What to ask lines_fts for (MATCH): lines that have every three characters in a row that this
    text has. Not necessarily next to each other: see WORDS. Of a longer text it asks for six, spread
    over it. More of them would find hardly fewer wrong lines and take longer (12-22)."""
    last = len(text) - 3
    starts = range(last + 1) if last < 6 else (round(k * last / 5) for k in range(6))
    quoted = dict.fromkeys('"' + text[i:i + 3].replace('"', '""') + '"' for i in starts)
    return "(" + " AND ".join(quoted) + ")"


class _Wanted:
    """The lines that contain a query, gathered no further than a search needs."""

    def __init__(self, store: Store, query: str, line_ids: tuple[int, ...] | None) -> None:
        self.conn, self.links = store.conn, store.links
        self.few: list[int] | None = None       # all of them, if they aren't many
        self.flags: bytearray | None = None     # one byte per line, 1: it is one of them. Gathered at last
        self.groups = None                      # of packs that may show them, if known
        self.test = self.like = None            # the same question for the text of one line, `l`
        self.patience = _RECENT_PACKS           # so many packs are asked line by line before that
        self.frames = _RECENT_FRAMES            # so many screenshots, in a history without packs
        if line_ids is not None:
            # A substring search would reintroduce longer or embedded codes
            # already rejected when verifying the candidate's token boundaries.
            self.few = sorted(set(line_ids))
            return
        self.source, self.args, indexed = store._containing(query, "lines")
        self.test, self.like = says(query)
        if indexed:
            rows = self.conn.execute(f"SELECT lid FROM ({self.source}) LIMIT {_MANY_LINES}", self.args).fetchall()
            if len(rows) < _MANY_LINES:
                # That is all of them. (Counted like this: a word that is on a line twice comes twice.)
                self.few = sorted({x for (x,) in rows})
        else:
            # Reading every line costs as much as looking at (lines / 85) screenshots directly.
            # Try a quarter of that first.
            some = self._top() // 340
            self.frames, self.patience = max(self.frames, some), max(self.patience, some // links.SIZE)

    def _top(self) -> int:
        return self.conn.execute("SELECT max(id) FROM lines").fetchone()[0] or 0

    def every(self) -> list[int]:
        if self.few is not None:
            return self.few
        if self.flags is None:
            self.flags = bytearray(self._top() + 1)
            for (line,) in self.conn.execute(self.source, self.args):
                self.flags[line] = 1
        return list(compress(range(len(self.flags)), self.flags))

    def places(self, ids: list[int]) -> list[int]:
        """Where they are in this list, the lines of a pack in order."""
        if self.few is not None:
            if len(self.few) * 8 > len(ids):
                few = set(self.few)
                return [k for k, line in enumerate(ids) if line in few]
            at = ((bisect_left(ids, line), line) for line in self.few)
            return [k for k, line in at if k < len(ids) and ids[k] == line]
        if self.flags is None:
            if self.patience > 0:
                self.patience -= 1
                return [k for (k,) in self.conn.execute(
                    f"SELECT key FROM json_each(?) CROSS JOIN lines l ON l.id = value WHERE {self.test}",
                    (json.dumps(ids), self.like))]
            every = self.every()
            if len(every) < _SOME_LINKS:
                self.groups = self.links.groups(every)
        self.flags.extend(bytes(max(0, ids[-1] + 1 - len(self.flags))))     # a link to a line that is gone
        return list(compress(range(len(ids)), map(self.flags.__getitem__, ids)))


def word_list(table: str) -> str:
    """A view of the trigram index's own word list. Per connection, holds no data."""
    return (f"CREATE VIRTUAL TABLE IF NOT EXISTS temp.{table}_terms"
            f" USING fts5vocab('main', '{table}_fts', 'instance')")


def tidy_blocks(conn, index: str) -> None:
    """Keep the blocks of a new word index within a 4 KiB page after SQLCipher's reserve and SQLite's
    cell overhead. Never rewrite an existing one on startup."""
    if int(conn.execute("PRAGMA page_size").fetchone()[0]) == 4096:     # SQLCipher answers "4096"
        conn.execute(f"INSERT INTO {index}({index}, rank) VALUES('pgsz', 3968)")


def says(query: str) -> tuple[str, str]:
    """(SQL, its argument): the text of line `l` contains the query, the way the index sees it."""
    if len(query) < 3 or _caseless(query):
        return "l.text LIKE ? ESCAPE '\\'", _like(query)
    return "folded(l.text) LIKE ? ESCAPE '\\'", _like(_folded(query))


def _folded(text: str) -> str:
    """Without upper and lower case in any language. One character stays one, as in the index."""
    folded = text.casefold()
    if len(folded) == len(text):
        return folded
    return "".join(next((x for x in (c.casefold(), c.lower()) if len(x) == 1), c) for c in text)


def _like(query: str) -> str:
    return "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _caseless(query: str) -> bool:
    """LIKE and the trigram index agree on every line: LIKE only ignores the case of a-z."""
    return all(c.isascii() or c.lower() == c.upper() for c in query)


def make_snippet(text: str, query: str, width: int = 30) -> str:
    i = text.lower().find(query.lower())
    if i < 0:
        return text[: width * 2].replace("\n", " ")
    start, end = max(0, i - width), i + len(query)
    s = text[start:i] + "[" + text[i:end] + "]" + text[end:end + width]
    return ("…" if start else "") + s.replace("\n", " ") + ("…" if end + width < len(text) else "")
