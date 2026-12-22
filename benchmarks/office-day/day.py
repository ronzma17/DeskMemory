"""Replay a whole synthetic office day through the real recording loop.

    python benchmarks/office-day/day.py --size QHD --hours 9

Runs the code of the *current working directory*. A scripted person opens
spreadsheets, triages mail, copies values between two windows, reads, types,
chats, sits in a video meeting, steps away and locks the PC for lunch. The
recorder's own timing, change detection, privacy checks, budget, encoders,
encryption and database run for real, and the time they take on this machine
moves the simulated clock forward (times --slow). So a slow picture makes the
next look late, exactly as on a desk. Only the desktop, the input timer and the
text recognition are scripted: recognition costs --ocr-ms per screenshot.

At the end it checks what a person would ask of that day: was each screen that
stayed up seen, can each typed value be found, does its picture open, what
survives the cleanup a week later. Synthetic content only. No network.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import random
import statistics
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(Path.cwd()), str(HERE)]
import screens  # noqa: E402
from deskmemory import budget, capture, crypto, privacy, recorder, retention, timing  # noqa: E402
from deskmemory.config import Config  # noqa: E402
from deskmemory.store import Store  # noqa: E402

SIZES = {"FHD": ((1920, 1080), 1.0), "QHD": ((2560, 1440), 1.25), "UHD": ((3840, 2160), 2.0)}


class View(NamedTuple):
    """What is on the monitor. Two equal views are the same pixels, except the clock."""
    kind: str
    doc: int = 0
    top: int = 0
    edits: tuple = ()
    typed: str = ""
    unread: int = 0
    toast: str = ""
    frame: int = 0


class Span(NamedTuple):
    start: int
    end: int
    phase: str
    view: View | None       # None: locked
    active: int             # seconds of input at the start of the span
    probe: str = ""         # something new on this screen that a person may look for later


def workday(seed: int, seconds: int) -> list[Span]:
    r = random.Random(seed)
    spans: list[Span] = []
    top = defaultdict(int)
    edits = defaultdict(dict)
    now = 0

    def add(length, phase, view, active=1, probe=""):
        nonlocal now
        spans.append(Span(now, now + length, phase, view, min(active, length), probe))
        now += length

    def show(kind, doc, **kw):
        kw.setdefault("top", top[kind, doc])
        shown = tuple(sorted((*at, v) for at, v in edits[kind, doc].items()))
        return View(kind, doc, edits=shown, **kw)

    def type_value(kind, doc):
        """Type one value into a cell, then leave it on screen."""
        value = f"{r.randint(100000, 9999999) / 100:,.2f}"
        row = top[kind, doc] + r.randint(1, 18)
        for i in range(r.randint(2, 4)):
            edits[kind, doc][row, 6] = value[:2 + 2 * i]
            add(1, "typing", show(kind, doc, typed=value[:2 + 2 * i]))
        edits[kind, doc][row, 6] = value
        return value

    def sheet(until):
        doc = r.randrange(6)
        while now < until:
            if r.random() < .45:
                top["excel", doc] = max(0, top["excel", doc] + r.choice([-9, 3, 6, 12, 24]))
                add(r.randint(3, 16), "scroll", show("excel", doc))
            else:
                value = type_value("excel", doc)
                add(r.randint(3, 20), "edit", show("excel", doc), 0, value)

    def triage(until):
        while now < until:
            doc = r.randrange(240)
            view = View("mail", doc, top=max(0, doc - r.randrange(8)))
            add(r.randint(4, 26), "mail", view, 1, screens.document("mail", 0)[doc][3][0])
            if r.random() < .22:
                text = ""
                while len(text) < r.randint(120, 420):
                    text += screens.phrase(r, 2, 5) + " "
                    add(r.randint(1, 3), "typing", view._replace(typed=text), 9)
                mark = f"Ref {r.randint(10 ** 7, 10 ** 8 - 1)}"
                add(r.randint(3, 9), "reply", view._replace(typed=text + mark), 0, mark)
                add(r.randint(2, 4), "sent", view._replace(toast=f"Message sent {mark}"), 1)

    def flip(until):
        """Copy values from one window into another: the busiest kind of switching."""
        sheet_doc, kind = r.randrange(6), r.choice(["pdf", "mail", "web"])
        src = r.randrange(40)
        while now < until:
            top[kind, src] += r.choice([0, 0, 2, 4])
            add(r.randint(2, 8), "flip_look", show(kind, src))
            value = type_value("excel", sheet_doc)
            add(r.randint(2, 7), "flip_edit", show("excel", sheet_doc), 0, value)
            if r.random() < .12:
                add(r.randint(2, 5), "flip_chat", View("chat", r.randrange(8), top=now // 40))

    def read(until):
        kind, doc = r.choice(["web", "web", "pdf"]), r.randrange(400)
        while now < until:
            if r.random() < .06:
                doc, top[kind, doc] = r.randrange(400), 0
            add(r.randint(5, 24), "read", show(kind, doc))
            top[kind, doc] += r.randint(6, 22)

    def write(until, kind="word"):
        doc = r.randrange(9)
        while now < until:
            text = ""
            for _ in range(r.randint(4, 14)):
                text = (text + screens.phrase(r, 1, 3) + " ")[-170:]
                add(1, "typing", show(kind, doc, typed=text))
            mark = f"note {r.randint(10 ** 6, 10 ** 7 - 1)}"
            add(r.randint(3, 18), "written", show(kind, doc, typed=text[-120:] + mark), 0, mark)
            if r.random() < .3:
                top[kind, doc] += r.choice([-5, 5, 10])

    def code(until):
        doc = r.randrange(12)
        while now < until:
            if r.random() < .08:
                doc = r.randrange(12)
            if r.random() < .5:
                top["code", doc] = max(0, top["code", doc] + r.choice([-20, 8, 15, 30]))
                add(r.randint(3, 15), "scroll", show("code", doc))
            else:
                row, name = top["code", doc] + r.randint(2, 30), f"total_{r.randint(10 ** 5, 10 ** 6 - 1)}"
                for i in range(4, len(name), 3):
                    edits["code", doc][row, 0] = f"    {name[:i]}"
                    add(1, "typing", show("code", doc))
                edits["code", doc][row, 0] = f"    {name} = {r.randint(1, 999)}"
                add(r.randint(3, 16), "edit", show("code", doc), 0, name)

    def chat(until):
        doc = r.randrange(8)
        while now < until:
            add(r.randint(5, 25), "chat", View("chat", doc, top=now // 30, unread=r.choice([0, 0, 1])))
            text = screens.phrase(r, 4, 9)
            for i in range(2, len(text), 9):
                add(1, "typing", View("chat", doc, top=now // 30, typed=text[:i]))

    def meeting(until):
        while now < until:
            for _ in range(r.randint(40, 240)):
                add(1, "video", View("meeting", 0, frame=now), 0)
            for _ in range(r.randint(0, 3)):
                add(r.randint(6, 30), "meeting_doc", show("excel", r.randrange(6)))

    def away(until):
        last = next((s.view for s in reversed(spans) if s.view), View("mail"))
        add(min(until - now, 600), "away", last, 0)
        if until > now:
            add(until - now, "locked", None, 0)

    plan = [(sheet, 20, (180, 720)), (triage, 18, (150, 600)), (flip, 20, (120, 480)), (read, 14, (180, 800)),
            (write, 12, (240, 900)), (code, 7, (240, 900)), (chat, 8, (90, 360)), (away, 6, (180, 900))]
    lunch, meetings = int(seconds * .38), {int(seconds * .2), int(seconds * .66)} if seconds >= 4 * 3600 else {int(seconds * .5)}
    while now < seconds:
        if lunch and now >= lunch:
            away(now + int(seconds * .09))
            lunch = 0
        elif meetings and now >= min(meetings):
            meetings.remove(min(meetings))
            meeting(now + int(seconds * .055))
        else:
            block, _, (low, high) = r.choices(plan, [w for _, w, _ in plan])[0]
            block(min(seconds, now + r.randint(low, high)))
    return spans


class Clock:
    """Simulated seconds. Work between two waits counts, multiplied by `slow`.

    Measured as CPU time of the recording thread, so another program running
    on the test machine doesn't change the result.
    """

    def __init__(self, start: float, slow: float):
        self.start, self.slow = start, slow
        self.base, self.anchor, self.held = 0.0, time.thread_time(), 0

    def monotonic(self) -> float:
        return self.base if self.held else self.base + (time.thread_time() - self.anchor) * self.slow

    perf_counter = monotonic

    def time(self) -> float:
        return self.start + self.monotonic()

    def spend(self, seconds: float) -> None:
        self.base = self.monotonic() + max(0.0, seconds)
        self.anchor = time.thread_time()

    sleep = spend

    def __enter__(self):          # the test's own work (drawing the screen) takes no time
        self.base = self.monotonic()
        self.held += 1

    def __exit__(self, *exc):
        self.held -= 1
        self.anchor = time.thread_time()


class Replay:
    def __init__(self, args, spans, start):
        self.args, self.spans, self.start = args, spans, start
        self.starts = [s.start for s in spans]
        self.end = spans[-1].end
        self.clock = Clock(start, args.slow)
        self.desk = screens.Desktop(*SIZES[args.size])
        self.control = recorder.Control()
        self.control.stop.wait = self.wait
        self.cpu = Counter()
        self.took = defaultdict(list)
        self.drawn = (None, None)
        self.grabs = []
        self.rand = random.Random(4)
        self.rss = 0

    def span(self) -> Span:
        t = min(self.end - 1, max(0, self.clock.monotonic()))
        return self.spans[bisect_right(self.starts, t) - 1]

    def wait(self, seconds):
        self.clock.spend(seconds)
        if self.clock.monotonic() >= self.end:
            self.control.stop.set()

    def draw(self, view, minute):
        if self.drawn[0] != (view, minute):
            clock = (datetime.fromtimestamp(self.start) + timedelta(minutes=minute)).strftime("%H:%M")
            self.drawn = (view, minute), self.desk.render(*view[:5], clock=clock, frame=view.frame, unread=view.unread, toast=view.toast)
        return self.drawn[1]

    def front(self):
        s = self.span()
        return (screens.APPS[s.view.kind], self.desk.title(s.view.kind, s.view.doc, s.view.unread)) if s.view else ("", "")

    def grab(self, monitor):
        with self.clock:
            s = self.span()
            assert s.view, "a locked screen was captured"
            self.grabs.append(self.clock.monotonic())
            img = self.draw(s.view, int(self.clock.monotonic() // 60))[0].copy()
        self.clock.spend(self.args.grab_ms / 1000)
        return img, 0, 0

    def recognize(self, img, langs):
        """The words drawn on the grabbed screen, with a little of the noise real OCR has."""
        with self.clock:
            _, lines = self.drawn[1]
            out = [[(w[:-1] + "l" if w[-1:] == "1" and self.rand.random() < .02 else w, box) for w, box in line] for line in lines]
            text = "\n".join(" ".join(w for w, _ in line) for line in out)
        self.clock.spend(self.args.ocr_ms / 1000 * self.rand.uniform(.75, 1.4))
        return text, out

    def idle(self):
        t = self.clock.monotonic()
        i = bisect_right(self.starts, t) - 1
        s = self.spans[i]
        if t < s.start + s.active:
            return 0.0
        while i > 0 and not s.active:
            i -= 1
            s = self.spans[i]
        return max(0.0, t - (s.start + s.active))

    def timed(self, name, fn):
        def call(*a, **kw):
            t = time.thread_time()
            try:
                return fn(*a, **kw)
            finally:
                used = time.thread_time() - t
                self.cpu[name] += used
                self.took[name].append(used * 1000)
        return call

    def run(self, cfg, key, settings):
        def fail(*args, **kwargs):
            raise AssertionError(f"Recorder failure at {self.clock.monotonic():.0f} s: {args!r}")
        with (
            patch.multiple(recorder, time=self.clock, active_window=self.front, visible_windows=lambda: [], grab_screen=self.grab,
                           Store=lambda path: Store(path, key=key), CLEANUP_FIRST_SEC=10 ** 9,
                           MultiOcr=lambda langs: SimpleNamespace(languages=["en-US", "zh-Hans-CN"], recognize_full=self.recognize),
                           system_sensors=lambda me: (lambda: 0, lambda: None, lambda: False),
                           is_blank=self.timed("blank check", recorder.is_blank),
                           _smart_shot=self.timed("picture", recorder._smart_shot)),
            patch.object(capture, "time", self.clock), patch.object(budget, "time", self.clock),
            patch.object(timing, "_idle_seconds", self.idle),
            patch.object(capture.ChangeDetector, "candidate", self.timed("whole-screen hash", capture.ChangeDetector.candidate)),
            patch.object(capture.LocalChanges, "changed", self.timed("small changes", capture.LocalChanges.changed)),
            patch.object(Store, "add", self.timed("database", Store.add)),
            patch.object(recorder.jobs, "free_bytes", lambda path: 200 * budget.GB),
            patch.object(recorder.cloud, "cloud_due", lambda *args: False),
            patch.object(recorder.diagnostics, "record", fail),
            patch.object(recorder, "load_settings", return_value=settings),
            redirect_stdout(io.StringIO()),
        ):
            recorder._record(cfg, None, self.control)


def _pct(part, whole):
    return round(100 * part / whole, 2) if whole else None


def _p(values, q):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 1) if values else None


def verdict(cfg, key, settings, replay, spans, start):
    """Only questions a person could ask of the day. Exact pixels are covered by the codec tests."""
    db = Store(cfg.db_path, key=key)
    try:
        assert db.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        rows = db.conn.execute("SELECT ts, image_path, app FROM captures ORDER BY ts").fetchall()
        # A frame belongs to the moment it was grabbed. Its record time is taken just after.
        grabs, seen = replay.grabs, defaultdict(list)
        for ts, rel, _ in rows:
            g = grabs[bisect_right(grabs, ts - start) - 1]
            seen[bisect_right(replay.starts, g) - 1].append((g, rel))
        stay = {i: s for i, s in enumerate(spans) if s.view and s.phase not in ("typing", "video") and s.end - s.start >= 2}
        # Scrolling past the end of a page shows the same pixels again. There is nothing to add then.
        last = None
        for i, s in enumerate(spans):
            if i in seen:
                last = s.view
            elif i in stay and last and last.kind == s.view.kind and replay.draw(last, 0)[0].tobytes() == replay.draw(s.view, 0)[0].tobytes():
                seen[i] = seen[max(j for j in seen if j < i)]
        missed = [dict(at=str(timedelta(seconds=s.start)), seconds=s.end - s.start, phase=s.phase) for i, s in stay.items() if i not in seen]
        by_phase = {}
        for phase in sorted({s.phase for s in stay.values()}):
            ids = [i for i, s in stay.items() if s.phase == phase]
            by_phase[phase] = f"{sum(i in seen for i in ids)}/{len(ids)}"
        lengths = {"2 s": (2, 3), "3-4 s": (3, 5), "5-9 s": (5, 10), "10 s or more": (10, 10 ** 9)}
        by_length = {}
        for name, (low, high) in lengths.items():
            ids = [i for i, s in stay.items() if low <= s.end - s.start < high]
            by_length[name] = f"{sum(i in seen for i in ids)}/{len(ids)}"
        delay = [seen[i][0][0] - s.start for i, s in stay.items() if i in seen and seen[i][0][0] >= s.start]
        kinds = Counter("text only" if not rel else "preview" if ".preview." in rel else "original size" for _, rel, _ in rows)
        formats = Counter("".join(Path(rel).suffixes[-3:-1]) if rel else "none" for _, rel, _ in rows)
        hour = [rel for ts, rel, _ in rows if ts >= start + replay.end - 3600]
        probes = [(i, s) for i, s in stay.items() if s.probe]
        found, pictured, search, not_found = 0, 0, [], []
        for i, s in probes:
            t = time.perf_counter()
            hits = db.search(s.probe, limit=50)
            search.append((time.perf_counter() - t) * 1000)
            found += bool(hits)
            if not hits:
                not_found.append(dict(seconds=s.end - s.start, phase=s.phase, screen_seen=i in seen))
            pictured += any(h.image_path and ".preview." not in h.image_path or h.match_image and ".preview." not in h.match_image.image_path for h in hits)
        words = []
        for q in ("invoice", "发票", "付款", "Pending", "container", "确认", "Outlook", "INV-1", "CMAU", "zzz none") * 3:
            t = time.perf_counter()
            db.search(q, limit=50)
            words.append((time.perf_counter() - t) * 1000)
        for _, rel, _ in rows:
            if rel:
                with crypto.open_image(key, cfg.data_dir / rel) as img:
                    img.load()
        used = budget.RecentBudget().used(cfg.data_dir, start)
        assert used <= settings.recent_budget_mb * budget.MB
        size = cfg.db_path.stat().st_size
        result = dict(
            screens_up_2s_or_more=len(stay), seen=sum(i in seen for i in stay), seen_percent=_pct(sum(i in seen for i in stay), len(stay)),
            seen_by_time_on_screen=by_length, seen_by_activity=by_phase,
            seconds_until_first_look=dict(median=_p(delay, .5), p95=_p(delay, .95)), missed=missed,
            typed_values=len(probes), typed_values_found=found, typed_values_with_full_picture=pictured, not_found=not_found,
            records=len(rows), pictures=dict(kinds), original_size_percent=_pct(kinds["original size"], len(rows)),
            last_hour=dict(records=len(hour), original_size=sum(bool(x) and ".preview." not in x for x in hour)),
            formats=dict(formats.most_common()), pictures_mb=round(used / 1e6, 1), database_mb=round(size / 1e6, 1),
            search_ms=dict(typed_values_p50=_p(search, .5), typed_values_p95=_p(search, .95), words_p50=_p(words, .5), words_p95=_p(words, .95)))
        # A week later: the automatic cleanup keeps the most useful pictures and all of the text.
        later = start + 9 * 86400
        with redirect_stdout(io.StringIO()):
            retention.run(db, cfg.data_dir, settings, now=later)
        left = [rel for rel, in db.conn.execute("SELECT image_path FROM captures WHERE image_path != ''")]
        for rel in left:
            with crypto.open_image(key, cfg.data_dir / rel) as img:
                img.load()
        shown = sum(any((h.match_image or h).image_path for h in db.search(s.probe, limit=50)) for _, s in probes)
        result["after_cleanup"] = dict(pictures=len(left), mb=round(sum(budget.allocated(cfg.data_dir / rel) for rel in left) / 1e6, 1),
                                       typed_values_found=sum(bool(db.search(s.probe, limit=1)) for _, s in probes), typed_values_with_a_picture=shown)
        return result
    finally:
        db.close()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--size", choices=SIZES, default="QHD")
    p.add_argument("--hours", type=float, default=9)
    p.add_argument("--seed", type=int, default=22)
    p.add_argument("--slow", type=float, default=1.0, help="how much slower than this machine the simulated PC is")
    p.add_argument("--ocr-ms", type=float, default=450, help="text recognition per screenshot")
    p.add_argument("--grab-ms", type=float, default=45)
    p.add_argument("--every", type=int, default=5)
    args = p.parse_args()
    os.environ["TZ"] = "UTC"
    if hasattr(time, "tzset"):
        time.tzset()
    spans = workday(args.seed, int(args.hours * 3600))
    start = datetime(2026, 12, 22, 9).timestamp()
    with TemporaryDirectory(prefix="office-day-") as folder:
        cfg = Config(data_dir=Path(folder), watch_files=False, browser_history=False)
        settings = privacy.Settings(capture_every=args.every)
        privacy.save_settings(cfg.data_dir, settings)
        key = os.urandom(32)
        replay = Replay(args, spans, start)
        wall, cpu = time.perf_counter(), time.process_time()
        replay.run(cfg, key, settings)
        import psutil
        result = dict(
            size=args.size, hours=args.hours, seed=args.seed, slow=args.slow, ocr_ms=args.ocr_ms,
            switches=sum(a.view is not None and b.view is not None and (a.view.kind, a.view.doc) != (b.view.kind, b.view.doc) for a, b in zip(spans, spans[1:])),
            **verdict(cfg, key, settings, replay, spans, start),
            looks=len(replay.grabs),
            cpu_seconds={k: round(v, 1) for k, v in replay.cpu.most_common()},
            picture_ms=dict(p50=_p(replay.took["picture"], .5), p95=_p(replay.took["picture"], .95), longest=_p(replay.took["picture"], 1)),
            database_ms=dict(p50=_p(replay.took["database"], .5), p95=_p(replay.took["database"], .95)),
            process_mb=round(psutil.Process().memory_info().rss / 1e6))
        print(json.dumps(result, ensure_ascii=False, indent=1))
        print(f"replayed in {time.perf_counter() - wall:.0f} s, {time.process_time() - cpu:.0f} s CPU", file=sys.stderr)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("This check requires Python assertions enabled.")
    main()
