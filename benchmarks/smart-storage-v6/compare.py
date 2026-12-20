"""Paired v5/v6 measurements, using the unchanged v5 benchmark drivers."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys


LAB = Path("benchmarks/smart-storage-v5")


def dense(baseline, current):
    # The shared driver names the two checkouts v4/v5. Map the positions
    # to the supplied revisions without touching any measurements.
    pair = runpy.run_path(str(current / LAB / "compare_search.py"))["compare"]
    data = pair(baseline, current, 6)
    names = {"v4": "v5", "v5": "v6"}
    return dict(order=[names[x] for x in data["order"]],
                summary=[dict(lines=r["lines"], v5=r["v4"], v6=r["v5"]) for r in data["summary"]],
                runs={names[k]: v for k, v in data["runs"].items()})


def extra(root):
    # Fresh processes keep Python's import cache from mixing the policies.
    code = """
import json, runpy
lab = runpy.run_path('benchmarks/smart-storage-v5/validate_timing.py')
print(json.dumps([lab['replay'](p, jitter, offset=6201)
                  for p in lab['PROFILES'] for jitter in (False, True)]))
"""
    return json.loads(subprocess.check_output([sys.executable, "-c", code], cwd=root))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("baseline", type=Path, help="Separate v5 checkout")
    cli.add_argument("test", choices=["dense", "timing"])
    args = cli.parse_args()
    base = args.baseline.resolve()
    current = Path(__file__).resolve().parents[2]
    if base == current or not (base / LAB / "validate_timing.py").is_file():
        cli.error("Expected a separate v5 checkout.")
    result = dense(base, current) if args.test == "dense" else dict(v5=extra(base), v6=extra(current))
    print(json.dumps(result, indent=2))
