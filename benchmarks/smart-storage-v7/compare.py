"""Supplementary samples with the same drivers and semantics as v6."""
import argparse
import json
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
v6 = runpy.run_path(str(ROOT / "benchmarks/smart-storage-v6/compare.py"))


def paired(baseline, test):
    if test == "timing":
        return dict(v6=v6["extra"](baseline), v7=v6["extra"](ROOT))
    result = v6["dense"](baseline, ROOT)
    # The historical driver labels checkouts by position. Keep the original
    # runs and elapsed times. Relabel both positions for today's comparison.
    names = {"v5": "v6", "v6": "v7"}
    return dict(order=[names[key] for key in result["order"]],
                summary=[dict(lines=row["lines"], v6=row["v5"], v7=row["v6"])
                         for row in result["summary"]],
                runs={names[key]: values for key, values in result["runs"].items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path)
    cli.add_argument("test", choices=["timing", "dense"])
    args = cli.parse_args()
    if args.baseline.resolve() == ROOT or not __debug__:
        cli.error("Use a separate v6 checkout with assertions enabled")
    print(json.dumps(paired(args.baseline.resolve(), args.test), indent=2))
