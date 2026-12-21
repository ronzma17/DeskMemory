"""Replay a short office session against the code at the *current working directory*.

From either source root, run "python <path>/office.py <fixtures-root>" (see
fixtures.cjs). Synthetic, one tick per simulated second. The recorder's own
sampling, privacy, change detection, smart budget, media and database paths run.
Input ages, OCR spans, display, clock and machine load are scripted. No personal
data, networking, hardware OCR, background maintenance or time measurements.
This is a functional scenario, not a long-day projection or an OCR benchmark.
"""
from __future__ import annotations

from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path.cwd()))
from deskmemory import budget, crypto, privacy, recorder, timing
from deskmemory.config import Config
from deskmemory.store import Store


@dataclass(frozen=True)
class State:
    phase: str
    scene: str
    src: str
    text: str
    box: tuple[int, int, int, int]
    overlay: bool

    def render(self, lab):
        with Image.open(lab / self.src) as src:
            img = src.convert("RGB")
        assert img.size == (1920, 1080)
        if self.overlay:
            draw = ImageDraw.Draw(img)
            draw.rectangle((495, 340, 1230, 481), fill="#ffffff", outline="#115590", width=3)
            draw.text((530, 390), self.text, font_size=24, fill="#153a60")
        return img


def scenario():
    """Return one (event number, screen, input age) per second."""
    ticks = []
    event = 0
    age = 30.0

    def show(phase, scene, seconds, sequence=None, note="", active=1):
        nonlocal event, age
        event += 1
        src = f"fixtures/FHD-{scene}.png"
        text, box = "INV-1742986", (20, 1013, 127, 26)
        if sequence is not None:
            kind, i = sequence
            src = f"sequences/{kind}-{scene}-{i:02d}.png"
            if kind == "edit":
                text = f"Ref. 00736295    $1,483.{i:02d}   Unpaid    09:00"
                box = (1495, 1033, 424, 27)
            elif kind == "scroll" and scene == "grid":
                text, box = f"INV-{32746 + 171 * 3 * i}", (72, 74, 164, 24)
        if note:
            text, box = note, (523, 380, 680, 55)
        state = State(phase, scene, src, text, box, bool(note))
        for j in range(seconds):
            age = 0.1 if j < active else age + 1
            ticks.append((event, state, age))

    show("reading", "mail", 23)
    for i in range(24):
        show("edit", "grid", 5, ("edit", i), active=2)
    for i in range(9):
        show("switch", "mail", 3, note=f"Draft invoice update {i + 1}")
        show("switch", "grid", 3, ("edit", i))
        show("switch", "code", 3, note=f"Checking total for column {i + 1}")
    for _ in range(6):
        for scene in ("grid", "code", "mail"):
            show("repeat", scene, 4)
    for scene, count in (("grid", 24), ("paper", 20)):
        for i in range(count):
            show("scroll_" + scene, scene, 5, ("scroll", i))
    show("reading", "mixed", 18)
    for i in range(20):
        show("motion", "photo", 5, ("motion", i), active=int(i == 0))
    show("reading", "mail", 10)
    show("brief", "mail", 2, note="Payment approved")
    show("reading", "mail", 8, active=0)
    show("excluded", "private", 10)
    show("document", "paper", 12, note="Settlement record")
    show("paused", "mail", 8, note="Paused memo")
    show("resume", "mail", 12, note="Resumed workspace")
    return ticks


class Replay:
    def __init__(self, lab):
        self.lab = lab
        self.ticks = scenario()
        self.start = datetime(2026, 11, 10, 10).timestamp()
        self.t = 0
        self.grabs = []
        self.motion = 0
        self.control = recorder.Control()
        self.control.stop.wait = self.wait

    @property
    def state(self):
        return self.ticks[self.t][1]

    def time(self):
        return self.start + self.t

    def monotonic(self):
        return self.t

    perf_counter = monotonic

    def wait(self, seconds):
        assert seconds == 1
        self.t += 1
        if self.t == len(self.ticks):
            self.control.stop.set()
        elif self.state.phase == "paused":
            self.control.paused.set()
        elif self.control.paused.is_set():
            self.control.paused.clear()

    def grab(self, monitor):
        assert self.state.phase not in ("paused", "excluded")
        self.grabs.append(self.t)
        return self.state.render(self.lab), 0, 0

    def foreground(self):
        return self.state.scene + ".exe", self.state.scene.title()

    def recognize(self, img, langs):
        return self.state.text, [[(self.state.text, self.state.box)]]

    def record(self, cfg, key):
        save = recorder._smart_shot

        def observe(*args, **kwargs):
            self.motion += int(kwargs.get("motion", False))
            return save(*args, **kwargs)

        def fail(*args, **kwargs):
            raise AssertionError(f"Recorder failure at tick {self.t}: {args!r}")

        with (
            patch.multiple(recorder, time=self, active_window=self.foreground,
                           visible_windows=lambda: [], grab_screen=self.grab,
                           Store=lambda path: Store(path, key=key), CLEANUP_FIRST_SEC=100000,
                           MultiOcr=lambda langs: SimpleNamespace(languages=["en-US"],
                                                                recognize_full=self.recognize),
                           system_sensors=lambda me: (lambda: 0, lambda: None, lambda: False),
                           _smart_shot=observe),
            patch.object(timing, "_idle_seconds", lambda: self.ticks[self.t][2]),
            patch.object(recorder.jobs, "free_bytes", lambda path: 20 * budget.GB),
            patch.object(recorder.cloud, "cloud_due", lambda *args: False),
            patch.object(recorder.diagnostics, "record", fail),
            redirect_stdout(io.StringIO()),
        ):
            recorder._record(cfg, None, self.control)
        assert self.t == len(self.ticks)

    def verify(self, cfg, key, settings):
        assert not crypto.is_plain_sqlite(cfg.db_path)
        paths, hits, media = set(), set(), Counter()
        native = exact = protected = 0
        db = Store(cfg.db_path, key=key)
        try:
            assert db.conn.execute("PRAGMA cipher_version").fetchone()[0]
            assert db.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            paused = [i for i, (_, st, _) in enumerate(self.ticks) if st.phase == "paused"]
            assert list(map(tuple, db.conn.execute('SELECT start,"end" FROM pauses'))) == [
                (self.start + paused[0], self.start + paused[-1] + 1)]
            rows = db.conn.execute("SELECT ts,image_path,width,height FROM captures ORDER BY id").fetchall()
            for ts, rel, width, height in rows:
                event, state, _ = self.ticks[int(ts - self.start)]
                assert state.phase not in ("paused", "excluded")
                hits.add(event)
                if not rel:
                    media["text_only"] += 1
                    continue
                path = cfg.data_dir / rel
                assert path.suffix == ".enc" and path not in paths
                paths.add(path)
                media["".join(path.suffixes[:-1])] += 1
                with crypto.open_image(key, path) as img:
                    img.load()
                    assert img.size == (width, height)
                    native += int(img.size == (1920, 1080))
                    # DMB1 is lossless too, including .reuse.bands.dmr.enc.
                    if rel.endswith((".webp.enc", ".dmd.enc", ".bands.dmr.enc")) and ".preview." not in rel:
                        assert ImageChops.difference(img.convert("RGB"), state.render(self.lab)).getbbox() is None
                        exact += 1
                    elif rel.endswith(".dmr.enc"):
                        x, y, w, h = state.box
                        region = (x, y, x + w, y + h)
                        original = state.render(self.lab).crop(region)
                        assert ImageChops.difference(img.convert("RGB").crop(region), original).getbbox() is None
                        protected += 1
            queries = ["00736295", "Settlement record", "Resumed workspace", "Payment approved"]
            found = {q: bool(db.search(q)) for q in queries}
            assert all(found[q] for q in queries[:3]) and not db.search("Paused memo")
            assert found["Payment approved"] == any(self.ticks[int(row[0] - self.start)][1].phase == "brief"
                                                     for row in rows)
        finally:
            db.close()
        assert paths == set((cfg.data_dir / "shots").rglob("*.enc"))
        seen, allocated = set(), 0
        for path in paths:
            st = path.stat()
            inode = st.st_dev, st.st_ino
            allocated += budget.BLOCK if inode in seen else budget.allocated(path)
            seen.add(inode)
        assert budget.RecentBudget().used(cfg.data_dir, self.start) == allocated
        assert allocated <= settings.recent_budget_mb * budget.MB
        events = {n: state.phase for n, state, _ in self.ticks}
        public = {n for n, phase in events.items() if phase not in ("excluded", "paused")}
        return dict(simulated_seconds=self.t, phases=dict(Counter(events.values())),
                    eligible_states=len(public), recorded_states=len(hits),
                    private_grabs=sum(self.ticks[i][0] not in public for i in self.grabs),
                    protected_regions_verified=protected,
                    captured_states=dict(Counter(events[n] for n in hits)),
                    grabs=len(self.grabs), recorded=len(rows), media=dict(media),
                    reuse_records=sum(v for ext, v in media.items() if ext.startswith(".reuse.")),
                    high_motion_requests=self.motion, native=native,
                    decrypted=len(paths), exact_verified=exact, unique_files=len(seen),
                    media_budget_bytes=allocated, search=found, integrity="ok")


def main(lab):
    with TemporaryDirectory(prefix="office-replay-") as folder:
        cfg = Config(data_dir=Path(folder), watch_files=False, browser_history=False)
        # Reproduce the historical 350 MB scenario in memory. Shipping builds
        # ignore per-profile budget overrides, including in old settings files.
        settings = privacy.Settings(
            smart_storage=True, recent_budget_mb=350, key_budget_mb=20, capture_every=5,
            exclude_apps=["private.exe"])
        privacy.save_settings(cfg.data_dir, settings)
        key = os.urandom(32)
        replay = Replay(lab)
        with patch.object(recorder, "load_settings", return_value=settings):
            replay.record(cfg, key)
        return replay.verify(cfg, key, settings)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("This check requires Python assertions enabled.")
    print(json.dumps(main(Path(sys.argv[1])), indent=2, sort_keys=True))
