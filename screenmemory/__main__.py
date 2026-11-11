"""Command line entry point.

    python -m screenmemory record [--minutes 30] [--interval 5]
    python -m screenmemory search CMAU1234567
    python -m screenmemory show 42
    python -m screenmemory stats
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime

from .config import Config
from .store import Store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="screenmemory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="start capturing the screen")
    p_rec.add_argument("--interval", type=float, help="seconds between screenshots")
    p_rec.add_argument("--monitor", type=int, help="1 = primary, 0 = all monitors")
    p_rec.add_argument("--minutes", type=float, help="stop after N minutes")

    p_search = sub.add_parser("search", help="full-text search")
    p_search.add_argument("query", nargs="+")
    p_search.add_argument("-n", "--limit", type=int, default=20)

    p_show = sub.add_parser("show", help="open the screenshot for a result id")
    p_show.add_argument("id", type=int)

    sub.add_parser("stats", help="how much has been recorded")

    args = parser.parse_args(argv)
    cfg = Config()

    if args.cmd == "record":
        from .recorder import record  # imported here: needs Windows-only packages
        if args.interval:
            cfg.interval_sec = args.interval
        if args.monitor is not None:
            cfg.monitor = args.monitor
        record(cfg, minutes=args.minutes)
        return 0

    store = Store(cfg.db_path)
    if store.has_legacy_table():
        print("Note: this database still uses the old format. "
              "Run `python tools/migrate_v2.py` once (stop `record` first).\n")
    try:
        if args.cmd == "search":
            query = " ".join(args.query)
            t0 = time.perf_counter()
            hits = store.search(query, args.limit)
            ms = (time.perf_counter() - t0) * 1000
            for h in hits:
                start = datetime.fromtimestamp(h.ts)
                when = f"{start:%m-%d %H:%M}"
                if h.frames > 1:  # one sighting spread over several screenshots
                    end = datetime.fromtimestamp(h.last_ts)
                    if f"{end:%H:%M}" != f"{start:%H:%M}":  # skip "16:15-16:15"
                        when += f"-{end:%H:%M}"
                    when += f" ({h.frames} shots)"
                print(f"#{h.id:<6} {when}  {h.app}  {h.window_title[:40]}")
                print(f"         {h.snippet.replace(chr(10), ' ')}")
            print(f"\n{len(hits)} sighting(s) in {ms:.1f} ms")
        elif args.cmd == "show":
            row = store.get(args.id)
            if not row:
                print("No such id.")
                return 1
            path = cfg.data_dir / row[1]
            print(path)
            if sys.platform == "win32":
                os.startfile(path)  # opens with the default image viewer
        elif args.cmd == "stats":
            s = store.stats()
            size_mb = cfg.db_path.stat().st_size / 1e6 if cfg.db_path.exists() else 0
            shots_mb = sum(f.stat().st_size for f in cfg.shots_dir.rglob("*.jpg")) / 1e6 \
                if cfg.shots_dir.exists() else 0
            print(f"Captures:     {s['captures']}")
            if s["first_ts"]:
                print(f"From:         {datetime.fromtimestamp(s['first_ts'])}")
                print(f"To:           {datetime.fromtimestamp(s['last_ts'])}")
                print(f"Avg OCR time: {s['avg_ocr_ms']:.0f} ms")
            print(f"Unique lines: {s['unique_lines']} ({s['unique_chars'] / 1e6:.2f} M chars), "
                  f"{s['links']} line-to-screenshot links")
            print(f"Database:     {size_mb:.1f} MB")
            print(f"Screenshots:  {shots_mb:.1f} MB")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
