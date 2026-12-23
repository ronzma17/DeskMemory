"""One-time upgrade of the database to schema v2 (line-level de-duplication).

    python tools/migrate_v2.py

Stop `record` first. Makes a backup copy, moves the text into the new tables,
drops the old table, compacts the file, and prints the size before and after.
"""
from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deskmemory.config import Config  # noqa: E402
from deskmemory.store import Store  # noqa: E402


def main() -> None:
    db = Config().db_path
    if not db.exists():
        sys.exit(f"No database at {db}")

    store = Store(db)
    if not store.has_legacy_table():
        store.close()
        print("Already on schema v2, nothing to do.")
        return
    store.close()

    backup = db.with_name("deskmemory.v1-backup.db")
    shutil.copy2(db, backup)  # copy2 also keeps the file's timestamps
    before = db.stat().st_size
    print(f"Backup saved: {backup}")

    t0 = time.perf_counter()
    store = Store(db)
    n = store.migrate_legacy()
    s = store.stats()
    # VACUUM rewrites the file without the space the old table used.
    # (Deleting rows only marks pages free; the file doesn't shrink by itself.)
    store.conn.execute("VACUUM")
    store.close()
    after = db.stat().st_size

    print(f"Migrated {n} screenshots in {time.perf_counter() - t0:.1f} s")
    print(f"Unique lines: {s['unique_lines']}  ({s['unique_chars'] / 1e6:.2f} M chars)")
    print(f"Line-to-screenshot links: {store.links.count()}")
    print(f"Database size: {before / 1e6:.1f} MB -> {after / 1e6:.1f} MB "
          f"({100 * (1 - after / before):.0f}% smaller)")
    print("\nIf searches look right, you can delete the backup file later.")


if __name__ == "__main__":
    main()
