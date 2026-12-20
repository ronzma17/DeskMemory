"""Alternate v4 and v5 in fresh processes, reusing the original dense benchmark."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys


def run(root):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    script = root / "benchmarks/smart-storage-v4/lab/dense.py"
    return json.loads(subprocess.check_output([sys.executable, str(script)], cwd=root, env=environment))


def compare(baseline, current, pairs):
    roots = {"v4": baseline, "v5": current}
    order = []
    data = {version: [] for version in roots}
    for i in range(pairs):
        for version in (reversed(roots) if i % 2 else roots):
            order.append(version)
            data[version].append(run(roots[version]))
    summary = []
    for lines in (1, 3, 10):
        row = dict(lines=lines)
        for version in roots:
            matches = [measurement for batch in data[version] for measurement in batch
                       if measurement["lines"] == lines]
            assert len(matches) == pairs
            times = [t for m in matches for t in m["times_ms"]]
            row[version] = dict(warm_queries=len(times), median_ms=round(median(times), 4),
                                run_medians_ms=[m["median_ms"] for m in matches])
        summary.append(row)
    return dict(order=order, summary=summary, runs=data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("--pairs", type=int, default=6)
    args = cli.parse_args()
    current = Path(__file__).resolve().parents[2]
    if args.pairs < 1 or args.baseline.resolve() == current:
        cli.error("Use separate v4 and v5 checkouts and at least one pair.")
    print(json.dumps(compare(args.baseline.resolve(), current, args.pairs), indent=2))
