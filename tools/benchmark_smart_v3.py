"""Compare daily admission policies without credit for deltas or duplicate images.

    python tools/benchmark_smart_v3.py --fixtures ../lab --budget 500 400 --cpu-probe
    python tools/benchmark_smart_v3.py --quick

Use only synthetic fixtures. The screen order, five-second cadence and mock
OCR labels match benchmark_smart_day.py. This tests a stream of unrelated
screens. Content reuse and timing filters are deliberately disabled.

Each fixture is encoded once per format for the replay. Counts of calls
saved are exact for this replay. Projected CPU savings weight encoder CPU
measurements by call counts. --cpu-probe also times fresh encoding of matched
samples from the longest schedule, once per fixture and policy. Both measures
exclude OCR, timing, capture, disk and indexing. This is not live CPU usage.

Unless --quick, every accepted picture is written into a temporary encrypted
profile, authenticated and compared with its decoded fixture payload. After
cleanup, each remaining file is individually opened and decoded again. The
v2 archive is a selection-only comparison on the same encrypted OCR index.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import random
import secrets
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageChops

from deskmemory import budget, crypto, favs, keyframes, preview, privacy, recorder, regions, retention, shotcodec, uploads
from deskmemory.capture import DHash
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from deskmemory.store import Store
from tools.benchmark_smart_day import PER_HOUR, SCHEDULES, coverage, event, sources

PREVIEW = ".preview.webp"
UHD = (3840, 2160)


@dataclass
class Picture:
    ext: str
    data: bytes
    size: tuple[int, int]

    @property
    def cost(self):
        return budget._round(len(self.data) + 32)


@dataclass
class Sample:
    dhash: str
    full: Picture
    small: Picture | None
    full_ns: int
    small_ns: int

    @property
    def regional(self):
        return self.full.ext, self.full.data


def encode_bank(root):
    bank = []
    for img, boxes in sources(root):
        start = time.process_time_ns()
        ext, raw = shotcodec.encode(img, boxes=boxes, motion=False)
        native_ns = time.process_time_ns() - start
        with (regions.decode(raw) if ext == ".dmr" else Image.open(BytesIO(raw))) as pic:
            pic.load()
            assert pic.size == img.size
            if ext == ".dmr":
                diff = ImageChops.difference(img, pic)
                assert all(diff.crop(box).getbbox() is None for box in boxes)
                if raw.startswith(b"DMB1"):
                    assert diff.getbbox() is None
        start = time.process_time_ns()
        data = preview.encode(img)
        preview_ns = time.process_time_ns() - start
        small = None
        if data:
            with Image.open(BytesIO(data), formats=("WEBP",)) as pic:
                pic.load()
                assert max(pic.size) < max(img.size)
                small = Picture(PREVIEW, data, pic.size)
        bank.append(Sample(str(DHash.of(img)), Picture(ext, raw, img.size), small, native_ns, preview_ns))
    random.Random(77).shuffle(bank)
    return bank


def baseline_v2(bank, start, n, cap):
    """The same region codec, with the legacy post-encode admission rule."""
    pacer = DailyPacer()
    used = important = 0
    accepted = {}
    for i in range(n):
        pic = bank[i % len(bank)].full
        text, status = event(i)
        important += status
        if used + pic.cost <= cap and pacer.decide(start + 5 * i, used, cap, pic.cost, text=text):
            accepted[i] = pic
            used += pic.cost
    return accepted, dict(allocated_bytes=used, native=len(accepted), preview=0, pictures=len(accepted),
                          native_4k=sum(pic.size == UHD for pic in accepted.values()),
                          coverage_pct=round(100 * len(accepted) / n, 2), text_only=n - len(accepted),
                          **coverage(accepted, n), status_attempts=important)


def replay(bank, start, n, cap, *, trace=None):
    pacer = DailyPacer()
    accepted = {}
    full = set()
    used = full_bytes = native_calls = preview_calls = no_codec = 0
    base_ns = work_ns = 0
    for i in range(n):
        sample = bank[i % len(bank)]
        text, _ = event(i)
        base_ns += sample.full_ns
        plan = pacer.plan(start + 5 * i, used, cap, text=text, motion=False, estimate=None)
        assert plan in ("full", "preview", "text")
        image = None
        if plan == "full":
            native_calls += 1
            work_ns += sample.full_ns
            if pacer.admit(sample.full.cost):
                image = sample.full
                full.add(i)
                full_bytes += image.cost
        try_preview = image is None and plan != "text" and pacer.can_preview
        if try_preview:
            preview_calls += 1
            work_ns += sample.small_ns
            if sample.small and pacer.admit_preview(sample.small.cost):
                image = sample.small
        elif plan != "full":
            no_codec += 1
        if trace is not None:
            trace.append((plan == "full", try_preview))
        if image:
            used += image.cost
            accepted[i] = image
            assert used <= cap
    uhd = {i for i in range(n) if bank[i % len(bank)].full.size == UHD}
    return accepted, dict(
        allocated_bytes=used, native_bytes=full_bytes, preview_bytes=used - full_bytes,
        pictures=len(accepted), native=len(full), preview=len(accepted) - len(full), text_only=n - len(accepted),
        coverage_pct=round(100 * len(accepted) / n, 2), native_pct=round(100 * len(full) / n, 2),
        candidates_4k=len(uhd), native_4k=len(uhd & full), preview_from_4k=len(uhd.intersection(accepted) - full),
        **coverage(accepted, n), native_coverage=coverage(full, n),
        native_calls=native_calls, native_calls_avoided=n - native_calls, preview_calls=preview_calls,
        no_codec=no_codec, projected_encoder_cpu_saved_pct=round(100 * (1 - work_ns / base_ns), 2))


def cpu_probe(root, bank, traces):
    """Time matching native, preview or no-op decisions for one cycle of samples.

    Pick one occurrence of each frame near the center of its time bin,
    without using any policy's acceptance or measured runtime in the choice.
    Vary which policy runs first to avoid favoring a warmed encoder.
    """
    n = len(next(iter(traces.values())))
    count = len(bank)
    if count > n:
        raise ValueError("More samples than attempts in the selected schedule")
    order = list(range(count))
    random.Random(77).shuffle(order)
    lookup = {source: j for j, source in enumerate(order)}
    indices = [j + count * int((j + .5) * (n // count) / count) for j in range(count)]
    policies = ["v2", *traces]
    totals = {key: Counter() for key in policies}
    for src, (img, boxes) in enumerate(sources(root)):
        j = lookup[src]
        sample = bank[j]
        assert sample.dhash == str(DHash.of(img)) and sample.full.size == img.size
        first = src % len(policies)
        for key in policies[first:] + policies[:first]:
            native, small = (True, False) if key == "v2" else traces[key][indices[j]]
            start = time.process_time_ns()
            full_result = shotcodec.encode(img, boxes=boxes, motion=False) if native else None
            preview_result = preview.encode(img) if small else None
            elapsed = time.process_time_ns() - start
            if native:
                assert full_result == sample.regional
            if small:
                assert preview_result == (sample.small.data if sample.small else None)
            totals[key].update(ns=elapsed, native_calls=int(native), preview_calls=int(small),
                               no_codec=int(not native and not small))
    baseline = totals["v2"]["ns"]
    assert totals["v2"]["native_calls"] == count and baseline > 0
    for stats in totals.values():
        ns = stats.pop("ns")
        stats["process_cpu_ms"] = round(ns / 1e6, 2)
        stats["encoder_cpu_saved_pct"] = round(100 * (1 - ns / baseline), 2)
    return dict(attempts=n, sampled_indices=indices, by_policy=totals)


def baseline_selection(conn, accepted, keys):
    rows = list(conn.execute("SELECT id,ts,app,window_title,dhash FROM captures ORDER BY ts"))
    # Use the same protection policy as the physical v3 archive.
    protected = list(accepted)[:2]
    candidates = [(*rows[i], pic.cost) for i, pic in accepted.items() if i not in protected]
    ids = keyframes.select(conn, candidates, keys * budget.MB)
    selected = {i for i in accepted if rows[i][0] in ids}
    used = sum(accepted[i].cost for i in selected)
    assert used <= keys * budget.MB
    selected.update(protected)
    return dict(pictures=len(selected), protected=len(protected), key_bytes=used,
                native_4k=sum(accepted[i].size == UHD for i in selected), **coverage(selected, len(rows)))


def verify_archive(bank, start, n, cap, keys, accepted, baseline):
    with tempfile.TemporaryDirectory() as tmp, closing(
            Store(Path(tmp) / "screenmemory.db", secrets.token_bytes(32))) as store:
        root = store.db_path.parent
        cfg = Config(root)
        store.set_meta(retention.EVERY, "1")
        for i in range(n):
            ts = start + i * 5
            sample = bank[i % len(bank)]
            pic = accepted.get(i)
            rel = ""
            if pic:
                rel = recorder._write_shot(pic.data, pic.ext, cfg, ts, store.key)
                path = root / rel
                assert budget.allocated(path) == pic.cost
                # Verify every file against its independently decoded payload.
                assert crypto.decrypt_bytes(store.key, path.read_bytes()) == pic.data
            store.add(ts=ts, image_path=rel, dhash=sample.dhash, app="Synthetic",
                      window_title=f"Screen {i % len(bank)}", size=(pic or sample.full).size,
                      text=event(i)[0])
        allocated = sum(pic.cost for pic in accepted.values())
        assert budget.RecentBudget().used(root, start) == allocated <= cap
        old = baseline_selection(store.conn, baseline, keys)
        kept = dict(store.conn.execute(
            "SELECT id,image_path FROM captures WHERE image_path != '' ORDER BY ts LIMIT 2"))
        first, second = kept
        favs.set_fav(store, first, True)
        uploads.keep_shots(store, [second])
        settings = privacy.Settings(smart_storage=True, recent_budget_mb=cap // budget.MB,
                                    key_budget_mb=keys, storage_limit_gb=0)
        now = start + retention.DAY * 10
        # The benchmark compares fixed budgets. A small tmpfs must not
        # silently simulate the low-disk emergency policy instead.
        plan = retention.make_plan(store, root, settings, now, key_mb=keys)
        retention.apply_plan(store, root, plan)
        rows = list(store.conn.execute("SELECT id,image_path,width,height FROM captures ORDER BY ts"))
        indexed, = store.conn.execute(
            "SELECT COUNT(DISTINCT capture_id) FROM capture_lines JOIN lines ON line_id=lines.id "
            "WHERE lines.text LIKE 'Invoice %'").fetchone()
        assert len(rows) == indexed == n and store.search("Invoice")
        assert retention.make_plan(store, root, settings, now, key_mb=keys).empty()
        surviving = set()
        key_bytes = total = protected = uhd = layered = banded = previews = 0
        for i, (cid, rel, w, h) in enumerate(rows):
            if not rel:
                continue
            pic = accepted[i]
            path = root / rel
            assert crypto.decrypt_bytes(store.key, path.read_bytes()) == pic.data
            with crypto.open_image(store.key, path) as image:
                image.load()
                assert image.size == pic.size == (w, h)
            surviving.add(i)
            total += budget.allocated(path)
            uhd += pic.size == UHD
            layered += pic.data.startswith(b"DMR1")
            banded += pic.data.startswith(b"DMB1")
            previews += pic.ext == PREVIEW
            if cid in kept:
                assert kept[cid] == rel
                protected += 1
            else:
                assert retention.is_keyframe_path(rel) and pic.ext != PREVIEW
                key_bytes += budget.allocated(path)
        assert protected == 2 and len(surviving) == len(plan.to_keyframe) + protected
        assert len(list((root / "shots").rglob("*.enc"))) == len(surviving)
        assert key_bytes <= keys * budget.MB
        return old, dict(rows=len(rows), indexed=indexed, verified_before=len(accepted), decoded=len(surviving),
                         protected=protected, decoded_4k=uhd, decoded_regional=layered, decoded_banded=banded,
                         decoded_preview=previews,
                         key_bytes=key_bytes, including_protected_bytes=total, **coverage(surviving, n))


def compare(bank, schedules, budgets, quick, *, probe=False, root=None):
    longest = max(schedules, key=lambda name: SCHEDULES[name][1] - SCHEDULES[name][0])
    traces = {}
    report = dict(samples=len(bank), native_bytes=sum(len(s.full.data) for s in bank),
                  preview_bytes=sum(len(s.small.data) for s in bank if s.small),
                  formats=Counter(s.full.ext for s in bank), available_previews=sum(bool(s.small) for s in bank),
                  native_encoder_cpu_ms=round(sum(s.full_ns for s in bank) / 1e6, 2),
                  preview_encoder_cpu_ms=round(sum(s.small_ns for s in bank) / 1e6, 2), days=[])
    for name in schedules:
        hour, end = SCHEDULES[name]
        start = datetime(2026, 11, 12, hour).timestamp()
        n = PER_HOUR * (end - hour)
        for mb in budgets:
            cap = mb * budget.MB
            keys = {400: 25, 500: 30}[mb]
            old, baseline = baseline_v2(bank, start, n, cap)
            calls = [] if probe and name == longest else None
            accepted, stats = replay(bank, start, n, cap, trace=calls)
            if calls is not None:
                traces[f"v3_{mb}"] = calls
            day = dict(schedule=name, attempts=n, bins_15m=(end - hour) * 4, budget_mb=mb, key_mb=keys,
                       v2=baseline, v3=stats)
            if not quick:
                day["v2_selection"], day["archive"] = verify_archive(bank, start, n, cap, keys, accepted, old)
            report["days"].append(day)
    if probe:
        report["cpu_probe"] = dict(schedule=longest, **cpu_probe(root, bank, traces))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    if not __debug__:
        parser.error("Verification requires Python assertions. Omit -O.")
    parser.add_argument("--fixtures", type=Path)
    parser.add_argument("--budget", type=int, nargs="+", choices=(400, 500), default=[500, 400])
    parser.add_argument("--schedule", choices=SCHEDULES, nargs="+", default=list(SCHEDULES))
    parser.add_argument("--quick", action="store_true", help="Skip disk writes and archive verification")
    parser.add_argument("--cpu-probe", action="store_true", help="Time matched encoder invocations")
    args = parser.parse_args()
    bank = encode_bank(args.fixtures)
    print(json.dumps(compare(bank, args.schedule, args.budget, args.quick,
                             probe=args.cpu_probe, root=args.fixtures), indent=2))


if __name__ == "__main__":
    main()
