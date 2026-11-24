"""Summarize a recording session with NUMBERS ONLY (no screen text is printed).

    python tools/day_report.py                 # everything recorded
    python tools/day_report.py 2026-11-09      # just one day

Safe to paste the output anywhere: it shows counts, sizes, timings and
app names, never OCR text or window titles.
"""
from __future__ import annotations

import os
import statistics
import sys
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screenmemory.config import Config  # noqa: E402
from screenmemory.store import Store  # noqa: E402

GAP_MIN = 10        # report gaps longer than this many minutes
RECENT_FRAMES = 30  # line counts as "repeat" if seen in the last N captures


def pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def main() -> None:
    cfg = Config()
    day = sys.argv[1] if len(sys.argv) > 1 else None
    store = Store(cfg.db_path)
    if store.has_legacy_table():
        sys.exit("Old database format. Run `python tools/migrate_v2.py` first.")
    caps = store.conn.execute(
        "SELECT id, ts, image_path, app, ocr_ms FROM captures ORDER BY ts").fetchall()
    rows = [(*c, store.capture_text(c[0])) for c in caps]
    st = store.stats()
    fev = store.conn.execute("SELECT ts, kind FROM file_events").fetchall()
    runs = store.conn.execute(
        "SELECT started, seen, kept, skipped_same, skipped_blank, skipped_privacy,"
        " cpu_sec, wall_sec, peak_rss, masked FROM runs").fetchall()
    store.close()
    if day:
        rows = [r for r in rows if datetime.fromtimestamp(r[1]).strftime("%Y-%m-%d") == day]
    if not rows:
        print("No captures found.")
        return

    first, last = datetime.fromtimestamp(rows[0][1]), datetime.fromtimestamp(rows[-1][1])
    hours = (rows[-1][1] - rows[0][1]) / 3600
    print(f"Range:            {first:%Y-%m-%d %H:%M} -> {last:%Y-%m-%d %H:%M} ({hours:.1f} h)")
    print(f"Captures kept:    {len(rows)}  (~{len(rows) / max(hours, 1e-9):.0f} per hour)")

    # --- storage -------------------------------------------------------------
    img_bytes = 0
    for r in rows:
        p = cfg.data_dir / r[2]
        if r[2] and p.exists():  # '' = screenshot removed by the keep rules
            img_bytes += p.stat().st_size
    db_bytes = cfg.db_path.stat().st_size if cfg.db_path.exists() else 0
    print(f"Screenshots:      {img_bytes / 1e6:.0f} MB  ({img_bytes / len(rows) / 1e3:.0f} KB each)")
    print(f"Database (all):   {db_bytes / 1e6:.1f} MB")

    # --- OCR speed -------------------------------------------------------------
    ocr = sorted(r[4] for r in rows if r[4] is not None)
    if ocr:
        p95 = ocr[int(0.95 * (len(ocr) - 1))]
        print(f"OCR time:         median {statistics.median(ocr):.0f} ms, "
              f"p95 {p95:.0f} ms, max {ocr[-1]:.0f} ms")
        slow = sum(1 for x in ocr if x > cfg.interval_sec * 1000)
        print(f"OCR > interval:   {slow} captures took longer than {cfg.interval_sec:.0f}s")

    # --- text & duplication ------------------------------------------------------
    total_chars = sum(len(r[5]) for r in rows)
    recent: deque[set[str]] = deque(maxlen=RECENT_FRAMES)
    all_lines = repeat_recent = repeat_ever = 0
    chars_lines = chars_repeat_recent = 0
    seen_ever: set[str] = set()
    for r in rows:
        lines = [ln.strip() for ln in r[5].splitlines() if ln.strip()]
        window = set().union(*recent) if recent else set()
        for ln in lines:
            all_lines += 1
            chars_lines += len(ln)
            if ln in window:
                repeat_recent += 1
                chars_repeat_recent += len(ln)
            if ln in seen_ever:
                repeat_ever += 1
        seen_ever.update(lines)
        recent.append(set(lines))
    print(f"OCR text:         {total_chars / 1e6:.2f} M chars if stored per screenshot "
          f"({total_chars / len(rows):.0f} each)")
    print(f"Stored (all days): {st['unique_chars'] / 1e6:.2f} M chars in {st['unique_lines']} unique lines"
          f" + {st['links']} links")
    print(f"Repeated lines:   {pct(repeat_recent, all_lines)} already seen in last "
          f"{RECENT_FRAMES} captures ({pct(chars_repeat_recent, chars_lines)} of chars); "
          f"{pct(repeat_ever, all_lines)} seen at any earlier time")

    # --- apps ----------------------------------------------------------------
    apps = Counter((r[3] or "(unknown)") for r in rows)
    print("\nTop apps (by captures kept):")
    for app, n in apps.most_common(10):
        print(f"  {app:<28} {n:5d}  {pct(n, len(rows))}")

    # --- activity by hour ------------------------------------------------------
    by_hour = Counter(datetime.fromtimestamp(r[1]).strftime("%m-%d %H:00") for r in rows)
    print("\nCaptures per hour:")
    for h in sorted(by_hour):
        print(f"  {h}  {by_hour[h]:4d}  {'#' * (by_hour[h] // 10)}")

    # --- gaps (idle, locked, asleep) ------------------------------------------
    gaps = [(rows[i - 1][1], rows[i][1]) for i in range(1, len(rows))
            if rows[i][1] - rows[i - 1][1] > GAP_MIN * 60]
    print(f"\nGaps > {GAP_MIN} min with nothing kept: {len(gaps)}")
    for a, b in gaps[:15]:
        print(f"  {datetime.fromtimestamp(a):%H:%M} -> {datetime.fromtimestamp(b):%H:%M}"
              f"  ({(b - a) / 60:.0f} min)")

    # --- recorder runs (saved every minute since week 3) --------------------------
    if day:
        runs = [r for r in runs if datetime.fromtimestamp(r[0]).strftime("%Y-%m-%d") == day]
    if runs:
        seen, kept, same, blank, priv = (sum(r[i] for r in runs) for i in range(1, 6))
        cpu, wall = sum(r[6] for r in runs), sum(r[7] for r in runs)
        cores = os.cpu_count() or 1
        print(f"\nRecorder runs: {len(runs)}, {wall / 3600:.1f} h")
        print(f"  frames seen {seen}, kept {kept}, same as before {same} ({pct(same, seen)}),"
              f" blank {blank}")
        print(f"  not captured for privacy: {priv} checks; partly blacked out:"
              f" {sum(r[9] or 0 for r in runs)} screenshots")
        print(f"  avg CPU {100 * cpu / wall / cores if wall else 0:.1f}% of {cores} cores,"
              f" peak memory {max(r[8] for r in runs) / 1e6:.0f} MB")

    # --- file activity (counts only, no names) ----------------------------------
    if day:
        fev = [f for f in fev if datetime.fromtimestamp(f[0]).strftime("%Y-%m-%d") == day]
    by_kind = Counter(k for _, k in fev)
    print(f"\nFile events: {len(fev)}  " +
          "  ".join(f"{k} {n}" for k, n in sorted(by_kind.items())))


if __name__ == "__main__":
    main()
