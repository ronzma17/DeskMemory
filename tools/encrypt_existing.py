"""One-time move to encrypted storage (week 3, step 3). Stop `record` first!

    python tools/encrypt_existing.py

1. Times a few searches on the OLD (plain) database   -> "before" number
2. Copies the database into an encrypted one (SQLCipher's sqlcipher_export),
   checks every table has the same number of rows, then swaps them and deletes
   the plain file
3. Times the same searches again                       -> "after" number
4. Encrypts every screenshot (x.jpg -> x.jpg.enc) and deletes the plain JPEG

Safe to run again: anything already encrypted is skipped, so if it stops
halfway (closed window, power cut), just run it again.
"""
from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.config import Config  # noqa: E402
from screenmemory.crypto import (db_key_pragma, encrypt_bytes, is_plain_sqlite,  # noqa: E402
                                 load_key)
from screenmemory.store import Store  # noqa: E402

# Common words, so most databases have hits. Only timings are printed, never results.
BENCH_WORDS = ["the", "invoice", "container", "海运", "提单", "2026", "resume", "email"]


def bench(store: Store, rounds: int = 5) -> float:
    """Median search time in ms over BENCH_WORDS x rounds."""
    times = []
    for _ in range(rounds):
        for w in BENCH_WORDS:
            t0 = time.perf_counter()
            store.search(w)
            times.append((time.perf_counter() - t0) * 1000)
    return statistics.median(times)


def _remove_with_sidecars(path: Path) -> None:
    for p in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        p.unlink(missing_ok=True)


def migrate_db(db_path: Path, key: bytes) -> dict:
    """Plain database -> encrypted database at the same path. Returns row counts."""
    plain = Store(db_path, key, allow_plain=True)
    plain.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # everything into the main file
    tables = [t for (t,) in plain.conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    counts = {t: plain.conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}

    new_path = db_path.with_name(db_path.name + ".encrypting")
    _remove_with_sidecars(new_path)  # a leftover from an interrupted run
    key_sql = db_key_pragma(key).split("=", 1)[1].strip()  # the x'...' part
    plain.conn.execute(f"ATTACH DATABASE ? AS enc KEY {key_sql}", (str(new_path),))
    plain.conn.execute("SELECT sqlcipher_export('enc')")  # copies schema + all rows, encrypted
    plain.conn.execute("DETACH DATABASE enc")
    plain.close()

    # Check before deleting anything: open the new file WITH the key, count again.
    check = Store(new_path, key)
    for t, n in counts.items():
        got = check.conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        if got != n:
            check.close()
            raise RuntimeError(f"table {t}: {n} rows before, {got} after; nothing was deleted")
    check.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    check.close()

    old = db_path.with_name(db_path.name + ".plain-old")
    _remove_with_sidecars(old)
    db_path.replace(old)
    _remove_with_sidecars(db_path)  # its -wal/-shm, if any
    new_path.replace(db_path)
    Path(f"{new_path}-wal").unlink(missing_ok=True)
    Path(f"{new_path}-shm").unlink(missing_ok=True)
    _remove_with_sidecars(old)  # the plain copy is gone only after the swap worked
    return counts


def encrypt_images(store: Store, data_dir: Path, batch: int = 200) -> tuple[int, int, int]:
    """x.jpg -> x.jpg.enc for every screenshot in the database. (done, missing, bytes)

    Order matters for crash safety, per batch: write the .enc files, commit the
    database (now pointing at them), and only THEN delete the plain .jpg files.
    A crash at any moment leaves every screenshot readable one way or the other.
    """
    rows = store.conn.execute(
        "SELECT id, image_path FROM captures WHERE image_path NOT LIKE '%.enc'"
        " AND image_path != ''").fetchall()
    done = missing = size = 0
    for start in range(0, len(rows), batch):
        to_delete = []
        for cid, rel in rows[start:start + batch]:
            src = data_dir / rel
            if not src.exists():
                missing += 1
                continue
            data = src.read_bytes()
            dst = src.with_name(src.name + ".enc")
            tmp = dst.with_name(dst.name + ".tmp")
            tmp.write_bytes(encrypt_bytes(store.key, data))
            tmp.replace(dst)
            store.conn.execute("UPDATE captures SET image_path = ? WHERE id = ?",
                               (rel + ".enc", cid))
            to_delete.append(src)
            size += len(data)
            done += 1
        store.conn.commit()
        for src in to_delete:
            src.unlink()
        print(f"  {min(start + batch, len(rows)):,}/{len(rows):,} screenshots", end="\r")
    if rows:
        print()
    return done, missing, size


def main() -> int:
    cfg = Config()
    print("Make sure `record` is NOT running (Ctrl+C it first).\n")
    key = load_key(cfg.data_dir)
    print(f"Key: {cfg.data_dir / 'key.dpapi'} (protected by your Windows account)")

    if is_plain_sqlite(cfg.db_path):
        store = Store(cfg.db_path, key, allow_plain=True)
        before = bench(store)
        store.close()
        print(f"Search before: median {before:.1f} ms")
        t0 = time.perf_counter()
        counts = migrate_db(cfg.db_path, key)
        print(f"Database encrypted in {time.perf_counter() - t0:.1f} s "
              f"({sum(counts.values()):,} rows in {len(counts)} tables, all counts match)")
    else:
        before = None
        print("Database is already encrypted.")

    store = Store(cfg.db_path, key)
    after = bench(store)
    print(f"Search after:  median {after:.1f} ms"
          + (f"  ({100 * (after - before) / before:+.0f}%)" if before else ""))

    t0 = time.perf_counter()
    done, missing, size = encrypt_images(store, cfg.data_dir)
    secs = time.perf_counter() - t0
    print(f"Screenshots encrypted: {done:,} ({size / 1e6:,.0f} MB) in {secs:.1f} s"
          + (f", {done / secs:.0f}/s" if done and secs else "")
          + (f"; {missing} already missing on disk" if missing else ""))
    left = [p for p in cfg.shots_dir.rglob("*.jpg")] if cfg.shots_dir.exists() else []
    print(f"Plain .jpg files left in shots: {len(left)}")
    store.close()
    print("\nNote: deleted plain files can linger in free disk space until overwritten;"
          " BitLocker (full-disk encryption) covers that.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
