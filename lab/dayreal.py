"""TEMPORARY. The made-up office day with the real text recognition: what does it cost, what can be found afterwards?"""
import importlib.util, io, json, os, random, re, sys, time
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
ROOT = Path(__file__).resolve().parent.parent; sys.path[:0] = [str(ROOT), str(ROOT / "benchmarks/office-day")]
spec = importlib.util.spec_from_file_location("day", ROOT / "benchmarks/office-day/day.py"); day = importlib.util.module_from_spec(spec); sys.modules["day"] = day; spec.loader.exec_module(day)
import screens
from deskmemory import recorder, privacy
from deskmemory.config import Config
from deskmemory.ocr import MultiOcr
from deskmemory.store import Store
size, start_h, hours, way, pictures = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4], "pictures" in sys.argv
class Args: pass
args = Args(); args.size, args.slow, args.ocr_ms, args.grab_ms, args.every, args.seed, args.hours = size, 1.0, 0, 45, 5, 22, hours
spans = [s for s in day.workday(22, 9 * 3600) if start_h * 3600 <= s.start < (start_h + hours) * 3600]; first = spans[0].start; spans = [s._replace(start=s.start - first, end=s.end - first) for s in spans]
real = MultiOcr()
if way == "whole":
    for e in real.engines: e.by_lines = False
used = []; shown = defaultdict(set)
class Replay(day.Replay):
    def recognize(self, img, langs):
        with self.clock:
            t, c = time.perf_counter(), time.process_time(); text, lines = real.recognize_full(img, langs); wall, cpu = time.perf_counter() - t, time.process_time() - c; used.append((wall, cpu, tuple(langs), self.span().phase))
            for l in self.drawn[1][1]:
                for w, _ in l:
                    for m in re.findall(r"[\u3400-\u9fff]{2,}", w): shown[len(used) - 1].update(m[i:i + 2] for i in range(len(m) - 1))
        self.last_by = real.last_by_lang; self.clock.spend(wall); return text, lines
class Front:
    """What the recorder sees: the real recognition, timed by the replay."""
    def __init__(self, replay): self.languages, self.replay = real.languages, replay
    def recognize_full(self, img, langs=None): return self.replay.recognize(img, langs or real.languages)
    last_by_lang = property(lambda self: real.last_by_lang)
begin = datetime(2026, 12, 22, 9).timestamp()
with TemporaryDirectory() as folder:
    cfg = Config(data_dir=Path(folder), watch_files=False, browser_history=False); settings = privacy.Settings(capture_every=5); privacy.save_settings(cfg.data_dir, settings); key = os.urandom(32); r = Replay(args, spans, begin); t = time.perf_counter()
    stub = patch.object(recorder, "_smart_shot", lambda *a, **k: "") if not pictures else patch.object(recorder, "TICK_SEC", recorder.TICK_SEC)
    if not pictures: r.timed = lambda name, fn: fn
    space = day.SimpleNamespace; day.SimpleNamespace = lambda **k: Front(r) if "recognize_full" in k else space(**k)
    with stub: r.run(cfg, key, settings)
    db = Store(cfg.db_path, key=key); rows = db.conn.execute("SELECT id, ts FROM captures ORDER BY ts").fetchall(); n = len(rows); want = found = 0
    assert n == len(used), (n, len(used))
    for i, (cid, ts) in enumerate(rows):
        text = db.capture_text(cid); want += len(shown[i]); found += sum(w in text for w in shown[i])
    kept = Counter(); [kept.update([p]) for *_, p in used]
    L = db.conn.execute("SELECT count(*), sum(length(text)) FROM lines").fetchone(); links = db.conn.execute("SELECT count(*) FROM capture_lines").fetchone()[0]; db.close(); mb = cfg.db_path.stat().st_size / 1e6
    seen = set(); g = r.grabs; stay = [i for i, s in enumerate(r.spans) if s.view and s.phase not in ("typing", "video") and s.end - s.start >= 2]
    from bisect import bisect_right
    for cid, ts in rows: x = g[bisect_right(g, ts - begin) - 1]; seen.add(bisect_right(r.starts, x) - 1)
W, C = sorted(u[0] for u in used), sorted(u[1] for u in used); q = lambda v, p: 1000 * v[min(len(v) - 1, int(p * len(v)))]
print(f"{sys.argv[1:]}: {n} records; recognition {1000 * sum(C) / len(C):.0f} ms of processor on average (middle {q(C, .5):.0f}, 95% {q(C, .95):.0f}), {1000 * sum(W) / len(W):.0f} ms waiting (middle {q(W, .5):.0f}, 95% {q(W, .95):.0f}); {sum(C) / 60:.1f} min of processor in {hours} h")
print(f"   two-character words that stood there: {100 * found / max(1, want):.1f}% of {want} can be found; database {mb:.1f} MB, {L[0]} lines, {L[1]} characters, {links} links; screens up 2 s or more that were recorded: {sum(i in seen for i in stay)} of {len(stay)}; took {time.perf_counter() - t:.0f} s")
print("   by languages:", {"+".join(k): (len(v), round(1000 * sum(v) / len(v))) for k, v in ((l, [u[1] for u in used if u[2] == l]) for l in {u[2] for u in used})})
