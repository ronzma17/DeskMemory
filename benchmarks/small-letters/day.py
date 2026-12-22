"""A made-up office day with the real text recognition: what does it cost, and what can be found afterwards?

    python benchmarks/small-letters/day.py                 # line by line, as the app does it
    python benchmarks/small-letters/day.py --at-once       # the whole screenshot at once, as until 2026-12-22

The desktop, the clock and the recording loop are those of benchmarks/office-day. There the recognition is scripted,
here it is this computer's own, and the time it takes makes the next screenshot late. Pictures aren't written, so what
is measured is the text alone. Windows with Chinese recognition only. Two and a half hours take about seven minutes.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
import importlib.util
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "benchmarks/office-day")]
spec = importlib.util.spec_from_file_location("office_day", ROOT / "benchmarks/office-day/day.py")
office = sys.modules["office_day"] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(office)

from deskmemory import privacy, recorder  # noqa: E402
from deskmemory.config import Config  # noqa: E402
from deskmemory.ocr import MultiOcr  # noqa: E402
from deskmemory.store import Store  # noqa: E402

PAIRS = re.compile(r"[\u3400-\u9fff]{2,}")


class Replay(office.Replay):
    """The day of office-day, read by this computer."""
    def __init__(self, args, spans, start, ocr):
        super().__init__(args, spans, start)
        self.ocr, self.used, self.shown = ocr, [], defaultdict(set)

    def recognize(self, img, langs):
        with self.clock:
            waited, cpu = time.perf_counter(), time.process_time()
            text, lines = self.ocr.recognize_full(img, langs)
            waited, cpu = time.perf_counter() - waited, time.process_time() - cpu
            words = (run for line in self.drawn[1][1] for word, _ in line for run in PAIRS.findall(word))
            self.shown[len(self.used)] = {run[i:i + 2] for run in words for i in range(len(run) - 1)}
            self.used.append((waited, cpu))
        self.clock.spend(waited)
        return text, lines


class Front:
    """What the recorder gets instead of MultiOcr."""
    def __init__(self, replay):
        self.replay, self.languages, self.forget = replay, replay.ocr.languages, replay.ocr.forget
        self.last_by_lang, self.last_lines = {}, []

    def recognize_full(self, img, langs=None):
        text, lines = self.replay.recognize(img, langs or self.languages)
        self.last_by_lang, self.last_lines = self.replay.ocr.last_by_lang, self.replay.ocr.last_lines
        return text, lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--size", choices=office.SIZES, default="FHD")
    parser.add_argument("--start", type=float, default=1, help="hours into the day")
    parser.add_argument("--hours", type=float, default=2.5)
    parser.add_argument("--at-once", action="store_true")
    a = parser.parse_args()
    args = SimpleNamespace(size=a.size, slow=1.0, ocr_ms=0, grab_ms=45, every=5, seed=22, hours=a.hours)
    first, last = a.start * 3600, (a.start + a.hours) * 3600
    spans = [s for s in office.workday(22, 9 * 3600) if first <= s.start < last]
    begins = spans[0].start
    spans = [s._replace(start=s.start - begins, end=s.end - begins) for s in spans]
    ocr = MultiOcr()
    if not any(getattr(e, "by_lines", False) for e in ocr.engines):
        sys.exit("This computer has no Chinese text recognition.")
    for engine in ocr.engines if a.at_once else ():
        engine.by_lines = False
    start = datetime(2026, 12, 22, 9).timestamp()
    with TemporaryDirectory() as folder:
        cfg = Config(data_dir=Path(folder), watch_files=False, browser_history=False)
        settings = privacy.Settings(capture_every=args.every)
        privacy.save_settings(cfg.data_dir, settings)
        key, replay = os.urandom(32), Replay(args, spans, start, ocr)
        replay.timed = lambda name, fn: fn
        namespace = office.SimpleNamespace                         # the one place where Replay.run() makes its MultiOcr
        with patch.object(recorder, "_smart_shot", lambda *a, **k: ""), \
                patch.object(office, "SimpleNamespace", lambda **k: Front(replay) if "recognize_full" in k else namespace(**k)):
            replay.run(cfg, key, settings)
        db = Store(cfg.db_path, key=key)
        rows = db.conn.execute("SELECT id, ts FROM captures ORDER BY ts").fetchall()
        assert len(rows) == len(replay.used), "a screenshot was read and not kept"
        want = found = 0
        for i, (capture, _) in enumerate(rows):
            text = db.capture_text(capture)
            want += len(replay.shown[i])
            found += sum(pair in text for pair in replay.shown[i])
        db.close()
        size = cfg.db_path.stat().st_size / 1e6
    seen = {bisect_right(replay.starts, replay.grabs[bisect_right(replay.grabs, ts - start) - 1]) - 1 for _, ts in rows}
    stayed = [i for i, s in enumerate(replay.spans) if s.view and s.phase not in ("typing", "video") and s.end - s.start >= 2]
    waited, cpu = (sorted(1000 * u[k] for u in replay.used) for k in (0, 1))
    print(f"{a.size}, {a.hours:g} hours, {'the whole screenshot at once' if a.at_once else 'line by line'}: {len(rows)} screenshots")
    print(f"   processor time {sum(cpu) / len(cpu):.0f} ms per screenshot (median {cpu[len(cpu) // 2]:.0f}, 95% within {cpu[int(.95 * len(cpu))]:.0f}), {sum(cpu) / 60000:.1f} minutes together")
    print(f"   waiting {sum(waited) / len(waited):.0f} ms per screenshot (median {waited[len(waited) // 2]:.0f}, 95% within {waited[int(.95 * len(waited))]:.0f})")
    print(f"   {100 * found / want:.1f}% of {want:,} two-character words can be found; database {size:.1f} MB")
    print(f"   screens up for 2 s or more that were recorded: {sum(i in seen for i in stayed)} of {len(stayed)}")


if __name__ == "__main__":
    main()
