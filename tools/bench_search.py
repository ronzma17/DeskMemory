"""How fast is search, and does a bigger memory cache win back what encryption cost?

    python tools/bench_search.py

SQLCipher decrypts every database page it reads (4 KB each). Pages it keeps in
its own cache stay decrypted, so a second search touching them is free. The
default cache is small (about 8 MB); this tries bigger ones and prints, for each:

    first   the first round of searches (cold: pages must be read and decrypted)
    again   later rounds (warm: what you feel when searching several times)
    memory  how much RAM the process uses afterwards

Only timings and sizes are printed, never what was found. Safe while `record`
runs (it only reads).
"""
from __future__ import annotations

import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psutil  # noqa: E402

from screenmemory.config import Config  # noqa: E402
from screenmemory.store import Store  # noqa: E402

WORDS = ["the", "invoice", "container", "海运", "提单", "2026", "resume", "email",
         "CMAU", "booking", "customs", "payment"]
ROUNDS = 5
CACHES_MB = [None, 16, 64, 256]  # None = SQLCipher's default (~8 MB)


def run(cfg: Config, cache_mb: int | None) -> tuple[float, float, float]:
    store = Store(cfg.db_path)  # (Store itself now sets 64 MB, see store.py)
    # Set the size to test; "default" = this SQLCipher build's own -8000 (8 MB).
    store.conn.execute(f"PRAGMA cache_size = -{cache_mb * 1024}" if cache_mb
                       else "PRAGMA cache_size = -8000")
    first, again = [], []
    for r in range(ROUNDS):
        for w in WORDS:
            t0 = time.perf_counter()
            store.search(w)
            (first if r == 0 else again).append((time.perf_counter() - t0) * 1000)
    rss = psutil.Process(os.getpid()).memory_info().rss / 1e6
    store.close()
    return statistics.median(first), statistics.median(again), rss


def main() -> int:
    cfg = Config()
    if sys.argv[1:2] == ["--one"]:  # child process: one setting, print one line
        mb = int(sys.argv[2]) or None
        first, again, rss = run(cfg, mb)
        label = "default" if mb is None else f"{mb} MB"
        print(f"{label:>10}  {first:7.1f} ms  {again:7.1f} ms  {rss:6.0f} MB", flush=True)
        return 0
    import subprocess
    size = cfg.db_path.stat().st_size / 1e6
    print(f"Database: {size:,.0f} MB, {len(WORDS)} words x {ROUNDS} rounds per setting\n")
    print(f"{'cache':>10}  {'first':>9}  {'again':>9}  {'memory':>8}")
    for mb in CACHES_MB:
        # A fresh process per setting: clean memory numbers, and no cache carried over.
        subprocess.run([sys.executable, __file__, "--one", str(mb or 0)], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
