"""Measure only the additional profile work on in-memory synthetic RGB inputs."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path.cwd()))
from deskmemory.pacing import image_profile
from tools.benchmark_smart_day import sources


def measure(root, repeats=20):
    times = []
    counts = []
    for image, _ in sources(root):
        expected = image_profile(image)
        assert expected is not None
        counts.append(expected)
        for _ in range(repeats):
            start = time.process_time_ns()
            current = image_profile(image)
            times.append((time.process_time_ns() - start) / 1e6)
            assert current == expected
    times.sort()
    return dict(fixtures=len(counts), classes=len(set(counts)), trials=len(times),
                median_cpu_ms=round(statistics.median(times), 4),
                p95_cpu_ms=round(times[math.ceil(.95 * len(times)) - 1], 4))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixtures", type=Path)
    print(json.dumps(measure(parser.parse_args().fixtures), indent=2))
