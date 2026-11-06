"""Re-apply the current text normalization to everything already recorded.

Run this after changing screenmemory/textnorm.py, so old rows follow the
same rules as new ones. Safe to run more than once. Stop `record` first.

    python tools/renormalize.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.config import Config  # noqa: E402
from screenmemory.store import Store  # noqa: E402
from screenmemory.textnorm import normalize  # noqa: E402


def main() -> None:
    store = Store(Config().db_path)
    rows = store.conn.execute(
        "SELECT rowid, text, window_title FROM captures_fts").fetchall()
    changed = 0
    with store.conn:  # one transaction: all rows or none
        for rowid, text, title in rows:
            new_text, new_title = normalize(text), normalize(title or "")
            if (new_text, new_title) != (text, title):
                store.conn.execute(
                    "UPDATE captures_fts SET text = ?, window_title = ? WHERE rowid = ?",
                    (new_text, new_title, rowid))
                changed += 1
    store.close()
    print(f"Checked {len(rows)} captures, updated {changed}.")


if __name__ == "__main__":
    main()
