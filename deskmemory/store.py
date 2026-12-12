"""SQLite storage with line-level de-duplication and a full-text index.

Schema v2 (2026-11-10). The same lines show up on screen again and again
(measured: 83-91% of lines repeat within 30 screenshots), so instead of
storing each screenshot's full text we store:

    lines          every DISTINCT line of text, once
    capture_lines  which lines appeared in which screenshot (two integers)
    lines_fts      a trigram full-text index over `lines`

Trigram indexes every 3-character slice, so substring search works for
Chinese (no spaces between words) and for IDs like "CMAU1234567".
Queries shorter than 3 characters fall back to a LIKE scan.
"""
from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import sqlcipher3  # SQLite with encryption built in; same API as the sqlite3 module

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

-- Every distinct line, stored once. `h` is a 64-bit fingerprint of the text,
-- used to find an existing line quickly (indexing 8 bytes is far cheaper than
-- indexing the whole text, which would store every line a second time).
CREATE TABLE IF NOT EXISTS lines (
    id   INTEGER PRIMARY KEY,
    h    INTEGER NOT NULL,
    text TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lines_h ON lines(h);

-- "Line 42 was on screenshot 16." WITHOUT ROWID: the primary key IS the row,
-- so each row is just two integers.
CREATE TABLE IF NOT EXISTS capture_lines (
    line_id    INTEGER NOT NULL,
    capture_id INTEGER NOT NULL,
    PRIMARY KEY (line_id, capture_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_capture_lines_capture ON capture_lines(capture_id);

-- content='lines': the index reads text from `lines` instead of keeping its own copy.
CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts
    USING fts5(text, content = 'lines', content_rowid = 'id', tokenize = 'trigram');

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
"""

EPISODE_GAP_SEC = 10 * 60  # sightings closer than this are merged into one


@dataclass
class Hit:
    """One "sighting": a run of screenshots that showed the matching text."""
    id: int                 # first screenshot of the sighting (use with `show`)
    ts: float               # when it first appeared
    image_path: str
    app: str
    window_title: str
    snippet: str
    last_ts: float = 0.0    # last screenshot in this sighting that still showed it
    frames: int = 1         # how many screenshots showed it


def line_hash(text: str) -> int:
    """Stable 64-bit fingerprint. (Python's built-in hash() changes every run.)"""
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)  # SQLite integers are signed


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


CACHE_MB = 64  # see Store.__init__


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
        self.conn = sqlcipher3.connect(str(self.db_path), timeout=30,
                                       check_same_thread=not threads)
        self.lock = threading.RLock()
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
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        # Columns added after a table already existed: CREATE TABLE IF NOT EXISTS
        # won't add them to an old table, so add them by hand.
        run_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(runs)")}
        for col in ("masked", "redacted", "skipped_self"):
            if col not in run_cols:
                self.conn.execute(f"ALTER TABLE runs ADD COLUMN {col} INTEGER DEFAULT 0")

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- writing
    def add(self, *, ts: float, image_path: str, dhash: str, app: str,
            window_title: str, size: tuple[int, int], text: str,
            ocr_ms: float | None = None) -> int:
        with self.conn:  # one transaction: everything is written, or nothing
            cur = self.conn.execute(
                "INSERT INTO captures (ts, image_path, dhash, app, window_title,"
                " width, height, ocr_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, image_path, dhash, app, window_title, size[0], size[1], ocr_ms),
            )
            capture_id = cur.lastrowid
            self._index_text(capture_id, text, window_title)
        return capture_id

    def add_copied(self, *, ts: float, image_path: str, dhash: str, app: str, window_title: str,
                   size: tuple[int, int], lines: list[str], ocr_ms: float | None = None) -> int:
        """12-11: a screenshot copied from another memory (merge): its lines are already
        normalized and cleaned, and the caller commits (in batches: one commit per screenshot
        is most of a merge's time on Windows)."""
        cur = self.conn.execute(
            "INSERT INTO captures (ts, image_path, dhash, app, window_title,"
            " width, height, ocr_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, image_path, dhash, app, window_title, size[0], size[1], ocr_ms),
        )
        for line in dict.fromkeys(x for x in lines if x):
            self.conn.execute(
                "INSERT OR IGNORE INTO capture_lines (line_id, capture_id) VALUES (?, ?)",
                (self._line_id(line), cur.lastrowid),
            )
        return cur.lastrowid

    def _index_text(self, capture_id: int, text: str, window_title: str | None) -> None:
        # Safe mode: sensitive content (card numbers, keys, codes) is replaced HERE, at
        # the only door into the text index, so nothing slips past if a caller forgets.
        # The window title is treated as one more line, so it's searchable too.
        raw = f"{window_title or ''}\n{text}"
        if self.redact_enabled:
            raw = redact(raw)[0]
        for line in split_lines(raw):
            self.conn.execute(
                "INSERT OR IGNORE INTO capture_lines (line_id, capture_id) VALUES (?, ?)",
                (self._line_id(line), capture_id),
            )

    def _line_id(self, line: str) -> int:
        """Return the id of this exact line, inserting it the first time we see it."""
        h = line_hash(line)
        for line_id, existing in self.conn.execute(
                "SELECT id, text FROM lines WHERE h = ?", (h,)):
            if existing == line:  # same fingerprint AND same text
                return line_id
        line_id = self.conn.execute(
            "INSERT INTO lines (h, text) VALUES (?, ?)", (h, line)).lastrowid
        # External-content FTS tables must be told about new rows explicitly.
        self.conn.execute("INSERT INTO lines_fts (rowid, text) VALUES (?, ?)", (line_id, line))
        return line_id

    # ---------------------------------------------------------------- reading
    def search(self, query: str, limit: int = 20, since: float | None = None,
               until: float | None = None) -> list[Hit]:
        """Find sightings of `query`, newest first; optionally only since <= time < until."""
        query = normalize(query).strip()  # same rules as stored text
        if not query:
            return []

        # Step 1: which distinct lines contain the query?
        if len(query) >= 3:
            phrase = '"' + query.replace('"', '""') + '"'  # phrase search
            matches = self.conn.execute(
                "SELECT rowid, snippet(lines_fts, 0, '[', ']', '…', 64)"
                " FROM lines_fts WHERE lines_fts MATCH ?", (phrase,)).fetchall()
        else:
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            matches = [(line_id, make_snippet(text, query)) for line_id, text in
                       self.conn.execute("SELECT id, text FROM lines WHERE text LIKE ? ESCAPE '\\'",
                                         (like,))]
        if not matches:
            return []

        # Step 2: which screenshots showed those lines? A temp table holds the
        # matched ids (could be thousands, too many for an IN (...) list).
        # Writing the temp table opens a transaction by itself; left open, it pins this
        # connection to an old snapshot and its next write fails with "database is locked"
        # once the recorder has saved a screenshot (12-10: the day summary, after the AI call).
        opened = not self.conn.in_transaction
        try:
            self.conn.execute("CREATE TEMP TABLE IF NOT EXISTS _matched"
                              " (line_id INTEGER PRIMARY KEY, snippet TEXT)")
            self.conn.execute("DELETE FROM _matched")
            self.conn.executemany("INSERT OR IGNORE INTO _matched VALUES (?, ?)", matches)
            rows = self.conn.execute(
                """
                SELECT c.id, c.ts, c.image_path, c.app, c.window_title, m.snippet
                FROM _matched m
                JOIN capture_lines cl ON cl.line_id = m.line_id
                JOIN captures c       ON c.id = cl.capture_id
                WHERE c.ts >= ? AND c.ts < ?
                ORDER BY c.ts, m.line_id
                """, (since if since is not None else float("-inf"),
                      until if until is not None else float("inf"))).fetchall()
        finally:
            if opened and self.conn.in_transaction:
                self.conn.commit()

        # Step 3: merge screenshots that are close in time into one sighting.
        hits: list[Hit] = []
        last_id = None
        for cid, ts, path, app, title, snip in rows:
            if cid == last_id:  # same screenshot matched two lines
                continue
            last_id = cid
            if hits and ts - hits[-1].last_ts <= EPISODE_GAP_SEC:
                hits[-1].last_ts = ts
                hits[-1].frames += 1
            else:
                hits.append(Hit(cid, ts, path, app or "", title or "", snip, ts, 1))
        return hits[::-1][:limit]

    def capture_text(self, capture_id: int) -> str:
        """Rebuild a screenshot's text (lines in first-ever-seen order)."""
        return "\n".join(t for (t,) in self.conn.execute(
            "SELECT l.text FROM capture_lines cl JOIN lines l ON l.id = cl.line_id"
            " WHERE cl.capture_id = ? ORDER BY l.id", (capture_id,)))

    def get(self, capture_id: int) -> tuple[float, str] | None:
        return self.conn.execute(
            "SELECT ts, image_path FROM captures WHERE id = ?", (capture_id,)
        ).fetchone()

    def stats(self) -> dict:
        n, first, last, avg_ocr = self.conn.execute(
            "SELECT COUNT(*), MIN(ts), MAX(ts), AVG(ocr_ms) FROM captures").fetchone()
        n_lines, line_chars = self.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM lines").fetchone()
        (n_links,) = self.conn.execute("SELECT COUNT(*) FROM capture_lines").fetchone()
        return {"captures": n, "first_ts": first, "last_ts": last, "avg_ocr_ms": avg_ocr,
                "unique_lines": n_lines, "unique_chars": line_chars, "links": n_links}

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
        if len(query) >= 3:
            phrase = '"' + query.replace('"', '""') + '"'
            ids = [r for (r,) in self.conn.execute(
                "SELECT rowid FROM file_events_fts WHERE file_events_fts MATCH ?", (phrase,))]
        else:
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            ids = [r for (r,) in self.conn.execute(
                "SELECT id FROM file_events WHERE search_text LIKE ? ESCAPE '\\'", (like,))]

        # path -> (time of the latest REAL event, or None if we only saw it in the
        #          snapshot; time of the latest event of any kind)
        seeds: dict[str, tuple[float | None, float]] = {}
        if ids:
            for path, real_ts, any_ts in self.conn.execute(
                    f"SELECT path, MAX(CASE WHEN kind != 'snapshot' THEN ts END), MAX(ts)"
                    f" FROM file_events WHERE id IN ({','.join('?' * len(ids))}) AND is_dir = 0"
                    f" GROUP BY path", ids):
                seeds[path] = (real_ts, any_ts)
        q = query.lower()
        for ts, target in self.conn.execute("SELECT ts, target_path FROM web_downloads"):
            if q in normalize(Path(target.replace("\\", "/")).name).lower():
                real, latest = seeds.get(target, (None, 0.0))
                seeds[target] = (max(real or 0.0, ts), max(latest, ts))
        if not seeds:
            return []

        # Files with real activity (download, rename, move...) first, newest first;
        # files we only know from the first-run snapshot after them.
        order = sorted(seeds, key=lambda p: (seeds[p][0] is None,
                                             -(seeds[p][0] or 0.0), -seeds[p][1]))
        trails: list[FileTrail] = []
        covered: set[str] = set()
        for seed in order:
            if seed in covered:
                continue
            paths = self._connected_paths(seed)
            covered |= paths
            trails.append(self._build_trail(paths))
            if len(trails) >= limit:
                break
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
            if self.redact_enabled:
                v.title = redact(v.title or "")[0]
            rows.append((v.ts, v.browser, v.url, v.title, v.domain, v.duration,
                         normalize(page_text_for_search(v.title, v.url))))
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
            rows.append((d.ts, d.browser, norm_path(d.target_path), d.url, d.page_url, d.size))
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
        if len(query) >= 3:
            phrase = '"' + query.replace('"', '""') + '"'
            where, arg = ("id IN (SELECT rowid FROM web_visits_fts WHERE web_visits_fts MATCH ?)",
                          phrase)
        else:
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where, arg = "search_text LIKE ? ESCAPE '\\'", like
        rows = self.conn.execute(
            f"""SELECT url, MAX(title), MAX(domain), MAX(browser), MIN(ts), MAX(ts),
                       COUNT(*), COALESCE(SUM(duration), 0)
                FROM web_visits WHERE {where}
                GROUP BY url ORDER BY MAX(ts) DESC LIMIT ?""", (arg, limit)).fetchall()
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
            paths = [p for (p,) in self.conn.execute(
                "SELECT image_path FROM captures WHERE id IN (SELECT id FROM _del)")]
            touched = [l for (l,) in self.conn.execute(
                "SELECT DISTINCT line_id FROM capture_lines WHERE capture_id IN (SELECT id FROM _del)")]
            self.conn.execute("DELETE FROM capture_lines WHERE capture_id IN (SELECT id FROM _del)")
            self.conn.execute("DELETE FROM captures WHERE id IN (SELECT id FROM _del)")
            # Lines that now belong to no screenshot at all are removed too
            # (otherwise their text would still be searchable).
            for line_id in touched:
                if self.conn.execute("SELECT 1 FROM capture_lines WHERE line_id = ? LIMIT 1",
                                     (line_id,)).fetchone():
                    continue
                (text,) = self.conn.execute("SELECT text FROM lines WHERE id = ?", (line_id,)).fetchone()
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
                rows = self.conn.execute(f"SELECT id, search_text FROM {table} WHERE ts >= ? AND ts < ?",
                                         (start, end)).fetchall()
                for row_id, st in rows:
                    self.conn.execute(f"INSERT INTO {fts} ({fts}, rowid, search_text) VALUES ('delete', ?, ?)",
                                      (row_id, st))
                self.conn.execute(f"DELETE FROM {table} WHERE ts >= ? AND ts < ?", (start, end))
                n += len(rows)
            n += self.conn.execute("DELETE FROM web_downloads WHERE ts >= ? AND ts < ?", (start, end)).rowcount
        return n

    def delete_everything(self) -> list[str]:
        """Every recording (screens, text, files, browser history, day notes, chats).
        Settings, sign-in and the app's own flags stay. Returns image paths to delete."""
        paths = [p for (p,) in self.conn.execute("SELECT image_path FROM captures WHERE image_path != ''")]
        with self.conn:
            for t in ("capture_lines", "captures", "lines", "file_events", "web_visits",
                      "web_downloads", "runs", "pauses", "chats"):
                self.conn.execute(f"DELETE FROM {t}")
            for fts in ("lines_fts", "file_events_fts", "web_visits_fts"):
                self.conn.execute(f"INSERT INTO {fts} ({fts}) VALUES ('delete-all')")
            self.conn.execute("DELETE FROM meta WHERE key LIKE 'diary:%' OR key LIKE 'loops:%'"
                              " OR key IN ('dismissed-loops', 'loops_checked_at')")
        return paths

    def captures_of_app(self, app: str) -> list[int]:
        return [i for (i,) in self.conn.execute(
            "SELECT id FROM captures WHERE LOWER(app) = LOWER(?)", (app,))]

    def captures_with_title_word(self, word: str) -> list[int]:
        from .privacy import contains_word
        return [i for i, t in self.conn.execute("SELECT id, window_title FROM captures")
                if t and contains_word(t, word)]

    def delete_file_events_under(self, folder: str) -> int:
        """Forget file activity inside `folder` (the folder itself included)."""
        from .privacy import in_folder
        rows = [(i, st) for i, path, src, st in self.conn.execute(
            "SELECT id, path, src_path, search_text FROM file_events")
            if in_folder(path, [folder]) or (src and in_folder(src, [folder]))]
        with self.conn:
            for row_id, st in rows:
                self.conn.execute("INSERT INTO file_events_fts (file_events_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM file_events WHERE id = ?", (row_id,))
        return len(rows)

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
        ev, dl = self.file_rows_named(word)
        with self.conn:
            for row_id, st in ev:
                self.conn.execute("INSERT INTO file_events_fts (file_events_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM file_events WHERE id = ?", (row_id,))
            for row_id in dl:
                self.conn.execute("DELETE FROM web_downloads WHERE id = ?", (row_id,))
        return len(ev) + len(dl)

    def delete_web_by_domains(self, domains: list[str]) -> int:
        """Forget visits and downloads for these sites (and their sub-domains)."""
        from .browser import domain_of

        def hit(d: str) -> bool:
            d = (d or "").lower()
            return any(d == x.lower() or d.endswith("." + x.lower()) for x in domains)

        visits = [(i, st) for i, dom, st in self.conn.execute(
            "SELECT id, domain, search_text FROM web_visits") if hit(dom)]
        downloads = [i for i, url, page in self.conn.execute(
            "SELECT id, url, page_url FROM web_downloads")
            if hit(domain_of(url or "")) or hit(domain_of(page or ""))]
        with self.conn:
            for row_id, st in visits:
                self.conn.execute("INSERT INTO web_visits_fts (web_visits_fts, rowid, search_text)"
                                  " VALUES ('delete', ?, ?)", (row_id, st))
                self.conn.execute("DELETE FROM web_visits WHERE id = ?", (row_id,))
            self.conn.executemany("DELETE FROM web_downloads WHERE id = ?", [(i,) for i in downloads])
        return len(visits) + len(downloads)

    def reredact_web(self) -> int:
        """Apply today's URL/title cleaning to browser history saved earlier."""
        from .browser import clean_url, page_text_for_search
        changed = 0
        rows = self.conn.execute("SELECT id, url, title, search_text FROM web_visits").fetchall()
        with self.conn:
            for row_id, url, title, st in rows:
                new_url, new_title = clean_url(url), redact(title or "")[0]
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
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))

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
                self._index_text(capture_id, text or "", title)
            self.conn.execute("DROP TABLE captures_fts")
        return len(rows)

    def rebuild_text(self) -> int:
        """Re-normalize every line (run after changing textnorm.py)."""
        ids = [cid for (cid,) in self.conn.execute("SELECT id FROM captures ORDER BY id")]
        texts = [(cid, self.capture_text(cid)) for cid in ids]
        with self.conn:
            self.conn.execute("DELETE FROM capture_lines")
            self.conn.execute("DELETE FROM lines")
            self.conn.execute("INSERT INTO lines_fts (lines_fts) VALUES ('delete-all')")
            for cid, text in texts:
                self._index_text(cid, text, None)  # title is already one of the lines
        return len(texts)


def make_snippet(text: str, query: str, width: int = 30) -> str:
    i = text.lower().find(query.lower())
    if i < 0:
        return text[: width * 2].replace("\n", " ")
    start, end = max(0, i - width), i + len(query)
    s = text[start:i] + "[" + text[i:end] + "]" + text[end:end + width]
    return ("…" if start else "") + s.replace("\n", " ") + ("…" if end + width < len(text) else "")
