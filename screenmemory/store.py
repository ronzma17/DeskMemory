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
import sqlite3
from dataclasses import dataclass
from pathlib import Path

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


class Store:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.executescript(SCHEMA)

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

    def _index_text(self, capture_id: int, text: str, window_title: str | None) -> None:
        # The window title is treated as one more line, so it's searchable too.
        for line in split_lines(f"{window_title or ''}\n{text}"):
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
    def search(self, query: str, limit: int = 20) -> list[Hit]:
        """Find sightings of `query`, newest first."""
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
            ORDER BY c.ts, m.line_id
            """).fetchall()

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
