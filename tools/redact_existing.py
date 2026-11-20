"""Apply content redaction to everything recorded BEFORE it existed.

    python tools/redact_existing.py

Stop `record` first. Re-indexes all screen text (card numbers, keys and codes
become [CARD] / [SECRET] / [CODE]), cleans browser history URLs and titles,
then compacts the database so the old text is physically gone.

Note: screenshots saved before this still show the original pixels. They are
deleted by the 7-day expiry (week 4), or delete old folders in shots\\ by hand.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.config import Config  # noqa: E402
from screenmemory.store import Store  # noqa: E402


def tag_counts(store: Store) -> dict[str, int]:
    return {tag: store.conn.execute("SELECT COUNT(*) FROM lines WHERE text LIKE ?",
                                    (f"%{tag}%",)).fetchone()[0]
            for tag in ("[CARD]", "[SECRET]", "[CODE]")}


def main() -> None:
    store = Store(Config().db_path)
    t0 = time.perf_counter()
    before = store.stats()["unique_lines"]
    n = store.rebuild_text()       # goes through _index_text, which now redacts
    web = store.reredact_web()
    store.compact()
    print(f"Re-indexed {n} screenshots in {time.perf_counter() - t0:.1f} s "
          f"(unique lines {before} -> {store.stats()['unique_lines']})")
    print("Lines now containing: " + ", ".join(f"{k} {v}" for k, v in tag_counts(store).items()))
    print(f"Browser history rows cleaned: {web}")
    print("Database compacted: the original text is physically gone.")
    store.close()


if __name__ == "__main__":
    main()
