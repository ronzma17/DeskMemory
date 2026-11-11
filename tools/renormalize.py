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


def main() -> None:
    store = Store(Config().db_path)
    if store.has_legacy_table():
        sys.exit("Old database format. Run `python tools/migrate_v2.py` instead.")
    before = store.stats()["unique_lines"]
    n = store.rebuild_text()
    after = store.stats()["unique_lines"]
    store.close()
    print(f"Re-indexed {n} screenshots. Unique lines: {before} -> {after}")


if __name__ == "__main__":
    main()
