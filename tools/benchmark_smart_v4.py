"""Replay both revisions with identical settings. Use in a v4 checkout.

Use a directory of synthetic PNGs only. All OCR data is synthetic. No OCR word
geometry is supplied for the event labels, so no credit is taken for the ROI
encoder. The separate detail test exercises that path on labeled pixels.
"""
import argparse
from collections import Counter
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from deskmemory import budget, preview
from deskmemory.pacing import DailyPacer
from tools.benchmark_smart_v3 import (DHash, Picture, PREVIEW, UHD, encode_bank,
                                      verify_archive, sources, coverage, event, PER_HOUR, SCHEDULES)


def previews(root, bank):
    variants = [dict() for _ in bank]
    if not hasattr(preview, "fit"):
        return variants
    order = list(range(len(bank)))
    random.Random(77).shuffle(order)
    for k, (img, _) in enumerate(sources(root)):
        i = order.index(k)
        assert bank[i].dhash == str(DHash.of(img)) and bank[i].full.size == img.size
        for blocks in range(1, 9):
            space = blocks * budget.BLOCK
            # Only the one-block target can be below the hard limit.
            target = space if blocks > 1 else budget.BLOCK
            result = preview.fit(img, preview.MAX_ALLOCATION if blocks == 1 else space, target=target)
            pic = None
            if result:
                data, size = result
                pic = Picture(PREVIEW, data, size)
                assert pic.cost <= (preview.MAX_ALLOCATION if blocks == 1 else space)
                with Image.open(BytesIO(data)) as check:
                    check.load()
                    assert check.size == size
            variants[i][space] = pic
    return variants


def replay(bank, variants, name, mb, quick=True, policy=DailyPacer, *, profiles=None):
    hour, end = SCHEDULES[name]
    start = datetime(2026, 11, 12, hour).timestamp()
    n = PER_HOUR * (end - hour)
    cap = mb * budget.MB
    keys = {300:20, 350:20, 400:25, 500:30}[mb]
    pacer = policy()
    accepted, full = {}, set()
    sizes = Counter()
    used = native_bytes = calls = status = attempted = 0
    for i in range(n):
        j = i % len(bank)
        item = bank[j]
        text, important = event(i)
        status += important
        hints = {} if profiles is None else {"profile": profiles[j]}
        plan = pacer.plan(start + 5 * i, used, cap, text=text, **hints)
        pic = None
        if plan == 'full':
            calls += 1
            if pacer.admit(item.full.cost):
                pic = item.full
                full.add(i)
                native_bytes += pic.cost
        if not pic and plan != 'text' and pacer.can_preview:
            attempted += 1
            small = variants[j][pacer.preview_target] if variants[j] else item.small
            if small and (not variants[j] or small.cost <= pacer.preview_budget) and pacer.admit_preview(small.cost):
                pic = small
                sizes[max(pic.size)] += 1
        if pic:
            used += pic.cost
            assert used <= cap
            accepted[i] = pic
    report = dict(schedule=name, budget_mb=mb, key_mb=keys, attempts=n, statuses_injected=status,
                  allocated_bytes=used, native_bytes=native_bytes, preview_bytes=used-native_bytes,
                  pictures=len(accepted), preview=len(accepted)-len(full), preview_by_long_edge=sizes,
                  native=len(full), text_only=n-len(accepted), coverage_pct=round(100*len(accepted)/n, 2),
                  native_pct=round(100*len(full)/n,2), native_4k=sum(accepted[i].size == UHD for i in full),
                  native_calls=calls, preview_calls=attempted, native_coverage=coverage(full,n), **coverage(accepted,n))
    if not quick:
        _, report["archive"] = verify_archive(bank, start, n, cap, keys, accepted, {})
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--fixtures', type=Path)
    cli.add_argument('--budget', type=int, nargs='+', choices=(300,350,400,500), default=[300,350,400,500])
    cli.add_argument('--schedule', choices=SCHEDULES, default="extended")
    cli.add_argument('--quick', action="store_true")
    args = cli.parse_args()
    bank = encode_bank(args.fixtures)
    variants = previews(args.fixtures, bank)
    print(json.dumps([replay(bank, variants, args.schedule, mb, args.quick) for mb in args.budget], indent=2))
