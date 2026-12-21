"""Replay a synthetic workday and a longer day with the same 5-second cadence.

    python tools/benchmark_smart_day.py --budget 650 500
    python tools/benchmark_smart_day.py --fixtures ../lab --quick

Use only synthetic PNG fixtures. --fixtures accepts a directory of PNGs or
the lab root with fixtures/ and stress/ subdirectories. Coordinates assume
the lab footer. Without fixtures, use in-memory UI and photo-like test data.
Each input is encoded once per codec. Repeated attempts use those bytes
and independent mock OCR strings, with a brief status roughly twice an hour.
This measures storage and selection, not OCR accuracy, CPU or capture latency.

The four cost simulations hold the image sequence and OCR events constant.
Except with --quick, also write the combined policy's accepted frames to a
temporary encrypted store, apply retention and check every surviving image.
No user profiles, screen capture, system keychain, network or cloud services.
"""
from __future__ import annotations

import argparse
import json
import random
import secrets
import sys
import tempfile
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageChops, ImageDraw

from deskmemory import budget, crypto, favs, privacy, recorder, regions, retention, shotcodec, uploads
from deskmemory.capture import DHash
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from deskmemory.store import Store

PER_HOUR = 3600 // 5
SCHEDULES = {"work": (7, 15), "extended": (8, 23)}
STATES = ("Payment approved", "Message sent", "Build failed", "File saved")


@dataclass
class Frame:
    size: tuple[int, int]
    dhash: str
    original: tuple[str, bytes]
    regional: tuple[str, bytes]


def sources(root):
    if root:
        dirs = [root / "fixtures", root / "stress"] if (root / "fixtures").is_dir() else [root]
        files = [f for folder in dirs for f in sorted(folder.glob("*.png"))]
        if not files:
            raise ValueError("No synthetic PNG fixtures found")
        for path in files:
            with Image.open(path) as source:
                img = source.convert("RGB")
            w, h = img.size
            scale = {"UHD": 1.5, "Retina": 2}.get(path.stem.split("-")[0], 1)
            y = max(0, h - round(200 * scale))
            # Coarse mock text rectangles, including the shared small-print footer.
            boxes = [(0, y, w, h)]
            if path.stem.endswith("-mixed"):
                boxes += [(0, 0, round(w * 0.63), y), (0, 0, w, round(48 * scale))]
            elif path.stem.endswith("-photo"):
                boxes.append((0, 0, w, round(48 * scale)))
            elif path.stem.endswith("-overlay"):
                boxes += [(x, j * 24 + 6, x + 452, j * 24 + 25)
                          for j in range(36) for x in range(15, 1850, 590)]
            elif y and not path.stem.endswith("-multiphoto"):
                boxes.append((0, 0, w, y))
            yield img, boxes
        return
    rng = random.Random(77)
    for w, h in [(1920, 1080), (3840, 2160)]:
        for part in (0, 0.4, 0.85):
            img = Image.new("RGB", (w, h), "white")
            if part:
                patch = Image.frombytes("RGB", (420, 320), rng.randbytes(420 * 320 * 3))
                img.paste(patch.resize((int(w * part), h - 140)), (0, 0))
            draw = ImageDraw.Draw(img)
            col = int(w * part)
            for y in range(15, h - 150, 24):
                for x in range(col + 8, w - 220, 230):
                    draw.text((x, y), f"Invoice {rng.randrange(10**7):07}  $78.10", fill="#273d69")
            draw.text((8, h - 100), "Total $1,483.01  INV-99251    Reference 261980", fill="#9b2200")
            yield img, [(col, 0, w, h - 140), (0, h - 140, w, h)]


def encode_bank(root):
    bank = []
    for img, boxes in sources(root):
        original = shotcodec._standard(img)
        regional = shotcodec.encode(img, boxes=boxes, motion=False)
        if regional[0] == ".dmr":
            with regions.decode(regional[1]) as result:
                assert result.size == img.size
                diff = ImageChops.difference(img, result)
                assert all(diff.crop(box).getbbox() is None for box in boxes)
        bank.append(Frame(img.size, str(DHash.of(img)), original, regional))
    random.Random(77).shuffle(bank)
    return bank


def event(i):
    # Fixed test labels, independent of a selector's scores or decisions.
    text = f"Invoice NO-{i // 4:06} $70.01"
    important = i % 359 == 300
    if important:
        text += "\n" + STATES[(i // 359) % len(STATES)]
    return text, important


def coverage(selected, n):
    return dict(bins_15m=len({i // (PER_HOUR // 4) for i in selected}),
                final_hour=sum(i >= n - PER_HOUR for i in selected),
                statuses=sum(event(i)[1] for i in selected))


def simulate(bank, start, n, cap, regional, paced, store=None):
    cfg = Config(store.db_path.parent) if store is not None else None
    selected, important, used = set(), 0, 0
    pacer = DailyPacer(store) if paced else None
    for i in range(n):
        frame = bank[i % len(bank)]
        ext, data = frame.regional if regional else frame.original
        cost = budget._round(len(data) + 32)
        text, status = event(i)
        important += status
        ts = start + 5 * i
        keep = used + cost <= cap and (pacer is None or pacer.decide(
            ts, used, cap, cost, text=text, motion=False))
        if keep:
            used += cost
            selected.add(i)
        if store is not None:
            rel = recorder._write_shot(data, ext, cfg, ts, store.key) if keep else ""
            store.add(ts=ts, image_path=rel, dhash=frame.dhash, app="Synthetic",
                      window_title=f"Screen {i % len(bank)}", size=frame.size, text=text)
    return dict(allocated_bytes=used, pictures=len(selected), text_only=n - len(selected),
                **coverage(selected, n), status_attempts=important)


def archive(bank, start, n, cap, keys, expected):
    with tempfile.TemporaryDirectory() as tmp, closing(
            Store(Path(tmp) / "screenmemory.db", secrets.token_bytes(32))) as store:
        root = store.db_path.parent
        store.set_meta(retention.EVERY, "1")
        actual = simulate(bank, start, n, cap, True, True, store)
        assert expected == actual and budget.RecentBudget().used(root, start) == actual["allocated_bytes"]
        kept = dict(store.conn.execute("SELECT id,image_path FROM captures WHERE image_path != '' ORDER BY ts LIMIT 2"))
        first, second = kept
        favs.set_fav(store, first, True)
        uploads.keep_shots(store, [second])
        settings = privacy.Settings(smart_storage=True, recent_budget_mb=cap // budget.MB,
                                    key_budget_mb=keys, storage_limit_gb=0)
        now = start + retention.DAY * 10
        plan = retention.make_plan(store, root, settings, now)
        retention.apply_plan(store, root, plan)
        rows = list(store.conn.execute("SELECT id,image_path FROM captures ORDER BY ts"))
        indexed, = store.conn.execute(
            "SELECT COUNT(DISTINCT capture_id) FROM capture_lines JOIN lines ON line_id=lines.id "
            "WHERE lines.text LIKE 'Invoice %'").fetchone()
        assert len(rows) == indexed == n and store.search("Invoice")
        assert retention.make_plan(store, root, settings, now).empty()
        selected = set()
        key_bytes = protected = total = uhd = layered = banded = 0
        for i, (cid, rel) in enumerate(rows):
            if not rel:
                continue
            path = root / rel
            frame = bank[i % len(bank)]
            assert crypto.decrypt_bytes(store.key, path.read_bytes()) == frame.regional[1]
            with crypto.open_image(store.key, path) as image:
                image.load()
                assert image.size == frame.size
            selected.add(i)
            uhd += frame.size == (3840, 2160)
            layered += frame.regional[1].startswith(b"DMR1")
            banded += frame.regional[1].startswith(b"DMB1")
            total += budget.allocated(path)
            if cid in kept:
                assert rel == kept[cid]
                protected += 1
            else:
                assert retention.is_keyframe_path(rel)
                key_bytes += budget.allocated(path)
        assert protected == 2 and len(selected) == len(plan.to_keyframe) + protected
        assert len(list((root / "shots").rglob("*.enc"))) == len(selected) and key_bytes <= keys * budget.MB
        return dict(rows=len(rows), indexed=indexed, decoded=len(selected), protected=protected,
                    decoded_4k=uhd, decoded_regional=layered, decoded_banded=banded, **coverage(selected, n),
                    key_bytes=key_bytes, including_protected_bytes=total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    if not __debug__:
        parser.error("Verification requires Python assertions. Omit -O.")
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--budget", type=int, nargs="+", default=[privacy.Settings().recent_budget_mb],
                        choices=privacy.STORAGE_PREFS["recent_budget_mb"])
    parser.add_argument("--keys", type=int, choices=privacy.STORAGE_PREFS["key_budget_mb"],
                        help="Override matching key budget")
    parser.add_argument("--schedule", choices=SCHEDULES, nargs="+", default=list(SCHEDULES))
    parser.add_argument("--quick", action="store_true", help="Skip encrypted disk and retention verification")
    args = parser.parse_args()
    bank = encode_bank(args.fixtures)
    report = dict(samples=len(bank), original_bytes=sum(len(f.original[1]) for f in bank),
                  regional_bytes=sum(len(f.regional[1]) for f in bank),
                  formats=Counter(f.regional[0] for f in bank), days=[])
    for name in args.schedule:
        hour, end = SCHEDULES[name]
        start = datetime(2026, 11, 12, hour).timestamp()
        n = PER_HOUR * (end - hour)
        for mb in args.budget:
            keys = args.keys or {400: 25, 500: 30, 600: 35, 650: 40, 800: 50}[mb]
            day = dict(schedule=name, attempts=n, bins_15m=(end - hour) * 4, budget_mb=mb, key_mb=keys)
            for key, regional, paced in [("original", False, False), ("regional", True, False),
                                         ("paced", False, True), ("combined", True, True)]:
                day[key] = simulate(bank, start, n, mb * budget.MB, regional, paced)
            if not args.quick:
                day["archive"] = archive(bank, start, n, mb * budget.MB, keys, day["combined"])
            report["days"].append(day)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
