"""SQLite storage with an FTS5 full-text index.

We use FTS5's `trigram` tokenizer: it indexes every 3-character slice of the
text. That makes substring search work for Chinese (which has no spaces
between words) and for IDs like container numbers ("CMAU1234567").
Queries shorter than 3 characters fall back to a plain LIKE scan.
"""
from __future__ import annotations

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
CREATE VIRTUAL TABLE IF NOT EXISTS captures_fts
    USING fts5(text, window_title, tokenize = 'trigram');
"""


@dataclass
class Hit:
    id: int
    ts: float
    image_path: str
    app: str
    window_title: str
    snippet: str


class Store:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def add(self, *, ts: float, image_path: str, dhash: str, app: str,
            window_title: str, size: tuple[int, int], text: str,
            ocr_ms: float | None = None) -> int:
        with self.conn:  # one transaction: both rows are written, or neither
            cur = self.conn.execute(
                "INSERT INTO captures (ts, image_path, dhash, app, window_title,"
                " width, height, ocr_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, image_path, dhash, app, window_title, size[0], size[1], ocr_ms),
            )
            capture_id = cur.lastrowid
            # Same id in both tables, so we can JOIN them later.
            self.conn.execute(
                "INSERT INTO captures_fts (rowid, text, window_title) VALUES (?, ?, ?)",
                # Index the normalized form; the raw title stays in `captures`.
                (capture_id, normalize(text), normalize(window_title or "")),
            )
        return capture_id

    def search(self, query: str, limit: int = 20) -> list[Hit]:
        # Same rules as the stored OCR text, so "铁+玻璃" matches "铁 + 玻璃".
        query = normalize(query).strip()
        if not query:
            return []
        if len(query) >= 3:
            # Wrap in double quotes = phrase search; escape any quotes inside.
            phrase = '"' + query.replace('"', '""') + '"'
            rows = self.conn.execute(
                """
                SELECT c.id, c.ts, c.image_path, c.app, c.window_title,
                       snippet(captures_fts, 0, '[', ']', '…', 64)
                FROM captures_fts
                JOIN captures c ON c.id = captures_fts.rowid
                WHERE captures_fts MATCH ?
                ORDER BY c.ts DESC
                LIMIT ?
                """,
                (phrase, limit),
            ).fetchall()
            return [Hit(*r) for r in rows]

        # Short query: trigram can't help, scan with LIKE and build our own snippet.
        rows = self.conn.execute(
            """
            SELECT c.id, c.ts, c.image_path, c.app, c.window_title, f.text
            FROM captures_fts f
            JOIN captures c ON c.id = f.rowid
            WHERE f.text LIKE ? OR f.window_title LIKE ?
            ORDER BY c.ts DESC
            LIMIT ?
            """,
            (f"%{query}%", f"%{query}%", limit),
        ).fetchall()
        return [Hit(*r[:5], make_snippet(r[5], query)) for r in rows]

    def get(self, capture_id: int) -> tuple[float, str] | None:
        return self.conn.execute(
            "SELECT ts, image_path FROM captures WHERE id = ?", (capture_id,)
        ).fetchone()

    def stats(self) -> dict:
        n, first, last, avg_ocr = self.conn.execute(
            "SELECT COUNT(*), MIN(ts), MAX(ts), AVG(ocr_ms) FROM captures"
        ).fetchone()
        return {"captures": n, "first_ts": first, "last_ts": last, "avg_ocr_ms": avg_ocr}


def make_snippet(text: str, query: str, width: int = 30) -> str:
    i = text.lower().find(query.lower())
    if i < 0:
        return text[: width * 2].replace("\n", " ")
    start, end = max(0, i - width), i + len(query)
    s = text[start:i] + "[" + text[i:end] + "]" + text[end:end + width]
    return ("…" if start else "") + s.replace("\n", " ") + "…"
