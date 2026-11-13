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
from pathlib import Path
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

    p_where = sub.add_parser("where", help="where did a file go? (search file names)")
    p_where.add_argument("query", nargs="+")
    p_where.add_argument("-n", "--limit", type=int, default=10)

    sub.add_parser("snapshot", help="re-scan watched folders for existing files")

    p_web = sub.add_parser("web", help="search browser history (titles, sites, paths)")
    p_web.add_argument("query", nargs="+")
    p_web.add_argument("-n", "--limit", type=int, default=15)

    sub.add_parser("import-browser", help="import Chrome/Edge history now")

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
            web = store.search_web(query, limit=5)
            if web:
                print("\nAlso in browser history:")
                print_web(web)
        elif args.cmd == "where":
            print_where(store, " ".join(args.query), args.limit)
        elif args.cmd == "snapshot":
            from .files import default_watch_roots, snapshot
            roots = [Path(r) for r in cfg.watch_roots] or default_watch_roots()
            t0 = time.perf_counter()
            n = store.add_file_events(snapshot(roots))
            store.set_meta("snapshot_done", str(time.time()))
            print(f"Indexed {n} files in {time.perf_counter() - t0:.1f} s from:")
            for r in roots:
                print(f"  {r}")
        elif args.cmd == "web":
            t0 = time.perf_counter()
            hits = store.search_web(" ".join(args.query), args.limit)
            print_web(hits)
            print(f"\n{len(hits)} page(s) in {(time.perf_counter() - t0) * 1000:.1f} ms")
        elif args.cmd == "import-browser":
            from .browser import find_profiles, import_all
            for b, p, h in find_profiles():
                print(f"  {b}/{p}: {h}")
            t0 = time.perf_counter()
            v, d = import_all(store)
            print(f"Imported {v} visits and {d} downloads in {time.perf_counter() - t0:.1f} s")
            # Clean up rows saved by older versions of this code.
            removed = store.delete_noise_web_visits()
            if removed:
                print(f"Removed {removed} login-redirect pages")
            fixed = store.clean_web_downloads()
            if fixed:
                print(f"Cleaned {fixed} download records (file contents in data: URLs, drive letters)")
            if removed or fixed:
                # Deleted/overwritten data stays in free pages of the file until VACUUM.
                store.conn.execute("VACUUM")
                # WAL mode: push everything from the -wal file into the main file and empty it.
                store.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                print("Compacted the database (old data physically removed)")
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
                if s["avg_ocr_ms"] is not None:
                    print(f"Avg OCR time: {s['avg_ocr_ms']:.0f} ms")
            print(f"Unique lines: {s['unique_lines']} ({s['unique_chars'] / 1e6:.2f} M chars), "
                  f"{s['links']} line-to-screenshot links")
            (n_files,) = store.conn.execute("SELECT COUNT(*) FROM file_events").fetchone()
            print(f"File events:  {n_files}")
            (n_web,) = store.conn.execute("SELECT COUNT(*) FROM web_visits").fetchone()
            print(f"Web visits:   {n_web}")
            print(f"Database:     {size_mb:.1f} MB")
            print(f"Screenshots:  {shots_mb:.1f} MB")
    finally:
        store.close()
    return 0


def print_web(hits) -> None:
    for w in hits:
        first, last = datetime.fromtimestamp(w.first_ts), datetime.fromtimestamp(w.last_ts)
        when = f"{last:%m-%d %H:%M}"
        if w.visits > 1:
            when += f"  ({w.visits} visits since {first:%m-%d})"
        print(f"  {when}  {w.domain}  {w.title[:60]}")
        print(f"         {w.url[:110]}")


KIND_LABEL = {"created": "created ", "modified": "modified", "moved": "moved   ",
              "deleted": "deleted ", "snapshot": "existed ", "downloaded": "download"}


def print_where(store: Store, query: str, limit: int) -> None:
    t0 = time.perf_counter()
    trails = store.find_files(query, limit)
    for t in trails:
        print(f"\n{t.name}")
        for ts, kind, path, src, size in t.events:
            when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
            if kind == "downloaded":
                print(f"  {when}  {KIND_LABEL[kind]}  {path}")
                if src:
                    print(f"                     from {src}")
            elif kind == "moved":
                same_folder = src and Path(src).parent == Path(path).parent
                what = (f"renamed from {Path(src).name}" if same_folder
                        else f"{src}\n                          -> {path}")
                print(f"  {when}  {KIND_LABEL[kind]}  {what}")
            else:
                print(f"  {when}  {KIND_LABEL[kind]}  {path}")
        if t.downloaded_from:
            _, url, page = t.downloaded_from
            if page and page != url:
                print(f"                     while on page {page}")
        if t.current_path and t.exists:
            print(f"  NOW: {t.current_path}  (file is there)")
        elif t.current_path:
            print(f"  NOW: probably {t.current_path} - {t.note}")
        else:
            print(f"  NOW: gone - {t.note or 'it was deleted'}")

    # The file's name may also have been on screen (an attachment, a download bar...).
    seen = store.search(query, limit=3)
    if seen:
        print("\nAlso seen on screen:")
        for h in seen:
            print(f"  #{h.id:<6} {datetime.fromtimestamp(h.ts):%m-%d %H:%M}  {h.app}  "
                  f"{h.snippet.replace(chr(10), ' ')[:70]}")
    ms = (time.perf_counter() - t0) * 1000
    if not trails and not seen:
        print("Nothing found.")
    print(f"\n{len(trails)} file(s) in {ms:.1f} ms")


if __name__ == "__main__":
    raise SystemExit(main())
