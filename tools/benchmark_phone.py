"""Local companion benchmark, entirely synthetic. Run in a source checkout:

    python tools/benchmark_phone.py --writer

Measures warm local search and the desktop portion of one offline refresh.
The writer approximates frequent WAL commits, excluding capture and OCR.
No screen access, system pasteboard, account, cloud provider or network.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import random
import secrets
import statistics
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402

from deskmemory import clipboard, crypto, diary, phone_sync  # noqa: E402
from deskmemory.browser import Visit  # noqa: E402
from deskmemory.files import FileEvent  # noqa: E402
from deskmemory.phone_records import PhoneRecords  # noqa: E402
from deskmemory.store import Store, line_hash  # noqa: E402

TS = 1_700_000_000
MIB = 1024**2


def seed(folder, count, key):
    rng = random.Random(1)
    # No DPAPI/Keychain calls. Only the temporary fixture uses an unwrapped key.
    (folder / crypto.KEY_FILE).write_bytes(key)
    store = Store(folder / "screenmemory.db", key)
    clips = clipboard.History(folder / "clipboard.db", key)
    try:
        # A repeatable high-detail 1080p JPEG for the newest 40 image rows.
        image = Image.frombytes("L", (1920, 1080), rng.randbytes(1920 * 1080))
        buf = io.BytesIO()
        image.save(buf, "JPEG", quality=80)
        rows = []
        for i in range(count):
            path = ""
            if i >= count - 40:
                path = f"shots/example/shot_{i}.jpg.enc"
                crypto.write_encrypted(key, folder / path, buf.getvalue())
            rows.append((TS + i, path))
        lines = [f"Reference {i:06} Shipment logistics line 物流 issue name" for i in range(20_000)]
        with store.conn:
            conn = store.conn
            conn.executemany("INSERT INTO lines(h,text) VALUES (?,?)", ((line_hash(t), t) for t in lines))
            conn.execute("INSERT INTO lines_fts(lines_fts) VALUES('rebuild')")
            conn.executemany("INSERT INTO captures(ts,image_path,app,window_title,dhash) "
                             "VALUES (?,?,'Mail','Schedule','0')", rows)
            conn.executemany("INSERT INTO links (line_id, capture_id) VALUES (?,?)", (
                (line, shot) for shot in range(1, count + 1)
                for line in rng.sample(range(1, len(lines) + 1), 70)))
            turns = json.dumps([dict(q=f"Question {i}", answer="Sample reply. " * 14, ts=TS+i)
                                for i in range(20)])
            conn.executemany("INSERT INTO chats VALUES (?, 'Conversation', ?, ?, ?)",
                             ((str(i), TS, TS+i, turns) for i in range(100)))
        store.pack_links()
        store.add(ts=TS-1, app="Mail", window_title="Manifest", dhash="0", size=(1, 1),
                  image_path="", text="ZXSL-309134")
        store.redact_enabled = False
        store.add_web_visits(Visit(TS+i, "Chrome", f"https://example.org/{i}", "Page", "example.org", 1)
                             for i in range(count))
        store.add_file_events(FileEvent(TS+i, "created", f"/example/sample_{i}.pdf") for i in range(count))
        diary.set_loops(store, "2023-11-14", [dict(text=f"Reminder {i}", added=TS+i) for i in range(100)])
        clips.set_history(True, False)
        for i in range(92):
            clips.add("Mail", "text", f"Paragraph {i}", ts=TS+i)
        for i in range(8):
            png = io.BytesIO()
            image.crop((0, 0, 320+i, 240)).save(png, "PNG")
            clips.add("Mail", "image", f"{320+i} × 240", png.getvalue(), ts=TS+100+i)
    finally:
        store.close()
        clips.db.close()


def writer(store, stop, elapsed, failures):
    try:
        while not stop.wait(.01):
            start = time.perf_counter()
            # Backdate the write so each benchmark round exports the same 1,800
            # most recent examples, even with a busy concurrent writer.
            store.add(ts=TS-3600-len(elapsed), app="Mail", window_title="Active", dhash="0",
                      text="Synthetic concurrent writer", size=(1, 1), image_path="")
            elapsed.append((time.perf_counter() - start) * 1000)
    except Exception as exc:
        failures.append(exc)


def stats(values):
    ordered = sorted(values)
    return dict(n=len(values), median_ms=round(statistics.median(ordered), 3),
                p95_ms=round(ordered[math.ceil(.95 * len(ordered))-1], 3),
                max_ms=round(ordered[-1], 3))


def benchmark(folder, key, args):
    # Same SQLCipher file format and reader as production. Never touch a user's keychain.
    with patch.object(crypto, "_unprotect", lambda blob: blob):
        records = PhoneRecords(folder)
    path = folder / "screenmemory.db"
    report = dict(platform=sys.platform, fixture_captures=args.captures+1,
                  indexed_ocr_links=70*args.captures+2, database_MiB=round(path.stat().st_size/MIB, 2))
    elapsed, failures, stop = [], [], threading.Event()
    store = Store(path, key, threads=True)
    task = threading.Thread(target=writer, args=(store, stop, elapsed, failures))
    try:
        if args.writer:
            task.start()
            time.sleep(.1)  # settle initial WAL writes
            first = len(elapsed)
            time.sleep(.5)
            report["baseline_writer"] = stats(elapsed[first:])
        for label, query in [("mixed_page", ""), ("exact", "ZXSL-309134"),
                             ("common", "Shipment"), ("two_characters", "物流")]:
            times = []
            for _ in range(args.rounds):
                start = time.perf_counter()
                page = records.list("all", query)
                times.append((time.perf_counter() - start) * 1000)
                if not page["items"]:
                    raise RuntimeError(f"Empty {label} result")
            report[label] = stats(times)

        if not args.no_snapshot:
            first = len(elapsed)
            collect, digest, seal, total = [], [], [], []
            snapshot_key = secrets.token_bytes(32)
            for _ in range(args.rounds):
                start = time.perf_counter()
                payload = phone_sync.collect(records, lambda: True)
                collected = time.perf_counter()
                phone_sync._digest(payload)
                payload.update(created=TS, name="Synthetic", tzOffset=0)
                middle = time.perf_counter()
                blob = phone_sync.seal(payload, snapshot_key)
                end = time.perf_counter()
                collect.append((collected - start) * 1000)
                digest.append((middle - collected) * 1000)
                seal.append((end - middle) * 1000)
                total.append((end - start) * 1000)
            during = elapsed[first:]
            report.update(collect=stats(collect), digest=stats(digest), seal=stats(seal),
                          collect_digest_seal=stats(total),
                          snapshot_bytes=len(blob), thumbnails=len(payload["images"]),
                          items=Counter(item["kind"] for item in payload["items"]))
            if args.writer:
                report["writer_during_snapshots"] = stats(during) if during else {"n": 0}
    finally:
        stop.set()
        if task.ident is not None:
            task.join()
        store.close()
    if failures:
        raise failures[0]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=int, default=10_000, help="synthetic captures + one exact match")
    parser.add_argument("--rounds", type=int, default=3, help="repetitions per operation")
    parser.add_argument("--writer", action="store_true", help="start a database writer with 10 ms between writes")
    parser.add_argument("--no-snapshot", action="store_true", help="benchmark searches only")
    args = parser.parse_args()
    if args.captures < 40 or args.rounds < 1:
        parser.error("Use at least 40 captures and one round.")
    with tempfile.TemporaryDirectory(prefix="dm-phone-bench-") as tmp:
        key = secrets.token_bytes(32)
        seed(Path(tmp), args.captures, key)
        result = benchmark(Path(tmp), key, args)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
