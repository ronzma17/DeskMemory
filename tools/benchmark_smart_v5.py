"""Replay the v4 synthetic corpus with the recorder's masked-RGB cost hints.

No reuse, real OCR, partial-detail credit or capture thinning. Profiles are
computed from input pixels and the selector sees only one profile at a time.
The optional bound is an offline calculation, independent of selection.
"""
from __future__ import annotations

import argparse
from itertools import accumulate
import json
from math import ceil
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deskmemory import budget
from deskmemory.pacing import image_profile
from tools.benchmark_smart_v3 import DHash, PER_HOUR, SCHEDULES, encode_bank, sources
from tools.benchmark_smart_v4 import previews, replay

ORDERS = (193, 641, 1093, 2221, 4093)
BUDGETS = (300, 350, 400, 500)


def profiles(root, bank):
    rows = [(str(DHash.of(img)), img.size, image_profile(img)) for img, _ in sources(root)]
    random.Random(77).shuffle(rows)
    assert len(rows) == len(bank)
    for (digest, size, hint), sample in zip(rows, bank):
        assert digest == sample.dhash and size == sample.full.size and hint is not None
    return [hint for _, _, hint in rows]


def bounds(bank, name, budgets):
    """Best possible native count given a minimum picture count and one block per preview."""
    start, end = SCHEDULES[name]
    n = PER_HOUR * (end - start)
    costs = sorted(bank[i % len(bank)].full.cost for i in range(n))
    prefix = list(accumulate(costs, initial=0))
    target = ceil(n * 40 / 100)
    rows = []
    for coverage in (95, 100):
        count = ceil(n * coverage / 100)
        # Even the cheapest possible preview needs at least one block.
        def minimum(k):
            return prefix[k] + max(0, count - k) * budget.BLOCK

        for mb in budgets:
            cap = mb * budget.MB
            best = max((k for k in range(n + 1) if minimum(k) <= cap), default=None)
            rows.append(dict(schedule=name, attempts=n, budget_mb=mb, min_coverage_pct=coverage,
                             target_native=target, cheapest_native_bytes=prefix[target],
                             min_bytes_for_target=minimum(target), native_upper_bound=best,
                             native_pct_upper_bound=None if best is None else round(100 * best / n, 2)))
    return rows


def evaluate(bank, images, hints, schedule, budgets, *, quick=False, orders=False):
    rows = []
    for seed in ORDERS if orders else (None,):
        items = list(zip(bank, images, hints, strict=True))
        if seed is not None:
            random.Random(seed).shuffle(items)
        screens, variants, ordered = zip(*items)
        for mb in budgets:
            row = replay(screens, variants, schedule, mb, quick=quick or orders, profiles=ordered)
            if seed is not None:
                row = dict(seed=seed, **row)
            rows.append(row)
    return rows


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fixtures", type=Path, required=True, help="Synthetic PNG fixture directory")
    cli.add_argument("--budget", type=int, nargs="+", choices=BUDGETS, default=BUDGETS)
    cli.add_argument("--schedule", choices=SCHEDULES, default="extended")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--quick", action="store_true", help="Skip archive validation")
    mode.add_argument("--orders", action="store_true", help="Replay five alternative orders without archives")
    mode.add_argument("--bounds", action="store_true", help="Compute offline limits only")
    args = cli.parse_args()
    if not __debug__:
        cli.error("Archive verification requires assertions. Omit -O.")
    bank = encode_bank(args.fixtures)
    if args.bounds:
        rows = bounds(bank, args.schedule, args.budget)
    else:
        rows = evaluate(bank, previews(args.fixtures, bank), profiles(args.fixtures, bank),
                        args.schedule, args.budget, quick=args.quick, orders=args.orders)
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
