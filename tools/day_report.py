"""Summarize a recording session with NUMBERS ONLY (no screen text is printed).

    python tools/day_report.py                 # everything recorded
    python tools/day_report.py 2026-11-09      # just one day

Safe to paste the output anywhere: it shows counts, sizes, timings and
app names, never OCR text or window titles. The search times come from words
picked out of your own history. The words themselves are never shown.
"""
from __future__ import annotations

import os
import random
import statistics
import sys
import time
from bisect import bisect_left
from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deskmemory import budget, diary, storage_metrics, talks  # noqa: E402
from deskmemory.config import Config  # noqa: E402
from deskmemory.store import Store  # noqa: E402

GAP_MIN = 10        # report gaps longer than this many minutes
RECENT_FRAMES = 30  # line counts as "repeat" if seen in the last N captures


def pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def percentile(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[int(q * (len(values) - 1))]


FULL = ("every pixel", "a small change", "same as an earlier one", "text exact, photo compressed", "compressed")


def picture_kind(rel: str) -> str:
    """What a record's picture is. The file name says so."""
    if not rel:
        return "text only"
    if ".thumb." in rel or ".preview." in rel:
        return "key picture" if ".thumb." in rel else "preview"
    if ".reuse." in rel:
        return "same as an earlier one"
    for ending, kind in ((".dmd.enc", "a small change"), (".webp.enc", "every pixel"), (".bands.dmr.enc", "every pixel"),
                         (".dmr.enc", "text exact, photo compressed")):
        if rel.endswith(ending):
            return kind
    return "compressed"


def smart_storage(rows, data_dir: Path, counters: list[dict]) -> list[str]:
    """rows: (id, time, picture, app, ...) of one or more days, oldest first."""
    kinds = Counter(picture_kind(r[2]) for r in rows)
    full = sum(kinds[k] for k in FULL)
    out = ["Smart storage:",
           f"  full-size pictures: {full} of {len(rows)} ({pct(full, len(rows))}): "
           + ", ".join(f"{kinds[k]} {k}" for k in FULL if kinds[k]),
           "  the others: " + (", ".join(f"{n} {k}" for k, n in kinds.most_common() if k not in FULL) or "none")]
    last = [r for r in rows if r[1] > rows[-1][1] - 3600]
    out.append(f"  last hour: {sum(picture_kind(r[2]) in FULL for r in last)} of {len(last)} at full size")
    quarters = {int(r[1] // 900): False for r in rows}
    for r in rows:
        quarters[int(r[1] // 900)] |= picture_kind(r[2]) in FULL
    out.append(f"  quarter hours with a full-size picture: {sum(quarters.values())} of {len(quarters)}")
    times = [b[1] for a, b in zip(rows, rows[1:]) if a[3] != b[3] and b[1] - a[1] < 60]
    busiest = max((bisect_left(times, t + 600) - i for i, t in enumerate(times)), default=0)
    out.append(f"  changes of app: {len(times)}, at most {busiest} in ten minutes")
    days = sorted({datetime.fromtimestamp(r[1]).date() for r in rows})
    for d in days[-14:]:
        line = f"  {d}: {budget._day_bytes(data_dir, d) / 1e6:.1f} MB of recent pictures"
        c = next((c for c in counters if c["day"] == d.isoformat()), None)
        if c:
            line += (f", {c['image_bytes'] / 1e6:.1f} MB written; from screen to saved: 95% within {c['p95_ms']} ms;"
                     f" memory up to {c['peak_rss'] / 1e6:.0f} MB")
        out.append(line)
    return out


def search_times(store, texts: list[str], each: int = 25, seed: int = 7) -> list[str]:
    """The three lookups behind the search box, timed on words from these texts."""
    r = random.Random(seed)
    lines = [ln.strip() for t in texts for ln in t.splitlines() if len(ln.strip()) >= 2]
    r.shuffle(lines)
    pairs, words = [], []
    for ln in lines:
        i = r.randrange(len(ln) - 1)
        if min(ln[i:i + 2]) >= "\u4e00" and len(pairs) < each:
            pairs.append(ln[i:i + 2])
        word = max(ln.split(), key=len)[:r.randint(3, 8)]
        if len(word) >= 3 and len(words) < each:
            words.append(word)
        if len(pairs) == len(words) == each:
            break
    absent = ["".join(r.choices("qxzjvk", k=6)) + str(r.randrange(100, 999)) for _ in range(5)]
    out = [f"Search times (words from your own screens, not shown; "
           f"{'index of word ends ready' if store.has_word_ends() else 'index of word ends NOT built yet'}):"]
    for name, queries in (("two Chinese characters", pairs), ("three letters or more", words), ("not found", absent)):
        took = []
        for q in queries:
            t = time.perf_counter()
            store.search(q, limit=50)
            store.search_web(q, limit=10)
            store.find_files(q, limit=5)
            took.append((time.perf_counter() - t) * 1000)
        if took:
            out.append(f"  {name + ':':<24} {len(took):2d} searches, median {percentile(took, .5):.0f} ms,"
                       f" p95 {percentile(took, .95):.0f} ms, longest {max(took):.0f} ms")
    return out


def found_on_screen(store, since: float, until: float) -> list[str]:
    """How well emails and chats are read for "Found on screen", and what became of it. Counts only."""
    until = min(until, time.time())
    shown, read, sides, by = Counter(), Counter(), Counter(), Counter()
    noted = {cid: talk for cid, _, talk in talks.recent(store, since, until)}
    for cid, app, title in store.conn.execute("SELECT id, app, window_title FROM captures WHERE ts >= ? AND ts < ?", (since, until)):
        family = talks.source(app, title)[1]
        if family:
            shown[family] += 1
            read[family] += cid in noted
    if not shown:
        return []
    for talk in noted.values():
        sides[talk["m"][-1][0]] += 1
        by["groups"] += bool(talk["g"])
        by["written by a program"] += bool(talk.get("x"))
        by["marked as answered"] += bool(talk.get("a"))
    out = ["Found on screen (counts only, no names):",
           "  emails and chats read: " + ", ".join(f"{f} {read[f]} of {n}" for f, n in shown.most_common()),
           f"  last word: theirs {sides[talks.THEM]}, yours {sides[talks.ME]}, unknown {sides[talks.UNKNOWN]}; "
           + ", ".join(f"{k} {n}" for k, n in by.items() if n)]
    open_now = Counter(w["kind"] for w in talks.waiting(store, until))
    log = [x for x in diary._found_log(store, time.time()) if since <= x["ts"] < until]
    out.append("  still open at the end: " + (", ".join(f"{k} {n}" for k, n in open_now.most_common()) or "none")
               + "; judged by the AI: " + (", ".join(f"{k} {n}" for k, n in Counter(x["v"] for x in log).most_common()) or "none yet"))
    return out


def main() -> None:
    cfg = Config()
    day = sys.argv[1] if len(sys.argv) > 1 else None
    since, until = float("-inf"), float("inf")
    if day:
        first_day = datetime.strptime(day, "%Y-%m-%d")
        since, until = first_day.timestamp(), (first_day + timedelta(days=1)).timestamp()
    store = Store(cfg.db_path)
    if store.has_legacy_table():
        sys.exit("Old database format. Run `python tools/migrate_v2.py` first.")
    caps = store.conn.execute(
        "SELECT id, ts, image_path, app, ocr_ms FROM captures WHERE ts >= ? AND ts < ? ORDER BY ts",
        (since, until)).fetchall()
    rows = [(*c, store.capture_text(c[0])) for c in caps]
    details = []
    if rows:
        details = [*smart_storage(rows, cfg.data_dir, storage_metrics.read(store)), "",
                   *search_times(store, [r[5] for r in rows]), "", *found_on_screen(store, since, until)]
    st = {**store.stats(), "links": store.links.count()}
    fev = store.conn.execute("SELECT ts, kind FROM file_events").fetchall()
    runs = store.conn.execute(
        "SELECT started, seen, kept, skipped_same, skipped_blank, skipped_privacy,"
        " cpu_sec, wall_sec, peak_rss, masked FROM runs").fetchall()
    store.close()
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

    print("\n" + "\n".join(details) + "\n")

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
