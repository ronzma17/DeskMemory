"""12-10: a look every second, a screenshot every N seconds (3 / 5 / 10), one at once on a
window switch, and a video-like window taken 3x less often."""
import random
import threading
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import recorder
from deskmemory.capture import GameScreen
from deskmemory.config import Config
from deskmemory.privacy import load_settings, save_settings


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def time(self):
        return 1_800_000_000 + self.t

    def perf_counter(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Stop(threading.Event):
    """wait() moves the fake clock instead of sleeping; stops at `until`."""
    def __init__(self, clock, until):
        super().__init__()
        self.clock, self.until = clock, until

    def wait(self, timeout=None):
        self.clock.t += max(timeout or 0, 0.001)
        if self.clock.t >= self.until:
            self.set()
        return self.is_set()


def run(tmp_path, monkeypatch, every, script, seconds, video=False, sensors=None, add=None):
    """script(t) -> (app, title, picture number) at fake time t (seconds since start).
    sensors(t) -> (cpu % of other programs, battery (percent, plugged) or None, full screen)."""
    from deskmemory import timing
    monkeypatch.setattr(timing, "_idle_seconds", lambda: None)
    monkeypatch.setattr(recorder.jobs, "free_bytes", lambda _: 20_000_000_000)
    clock = Clock()
    start = clock.t
    s = load_settings(tmp_path)
    s.capture_every = every
    save_settings(tmp_path, s)
    cfg = Config(data_dir=tmp_path, watch_files=False, browser_history=False)
    grabs = []
    rnd = random.Random(1)

    def grab(_mon):
        app, title, pic = script(clock.t - start)
        grabs.append((round(clock.t - start), app))
        if video:                                    # every frame very different
            img = Image.effect_noise((160, 90), 100).convert("RGB")
            img.putpixel((0, 0), (rnd.randrange(255),) * 3)
        else:
            img = Image.new("RGB", (160, 90), (pic * 40 % 255, 90, 160))
            for x in range(pic * 10 % 150):
                img.putpixel((x, 40), (0, 0, 0))
        return img, 0, 0

    class Ocr:
        languages = ["fake"]

        def __init__(self, *a):
            pass

        def recognize_full(self, img, only=None):
            return "text", []
    monkeypatch.setattr(recorder, "time", clock)
    monkeypatch.setattr(recorder, "active_window", lambda: script(clock.t - start)[:2])
    monkeypatch.setattr(recorder, "visible_windows", lambda: [])
    monkeypatch.setattr(recorder, "grab_screen", grab)
    if recorder.GameScreen is GameScreen:                # on Windows it would take the real screen
        monkeypatch.setattr(recorder, "GameScreen", lambda: SimpleNamespace(
            possible=True, grab=lambda: grab(None), close=lambda: None))
    monkeypatch.setattr(recorder, "is_blank", lambda img: False)
    monkeypatch.setattr(recorder, "MultiOcr", Ocr)
    monkeypatch.setattr(recorder, "save_image", lambda img, cfg, ts, key: "x.jpg")
    sense = sensors or (lambda t: (0.0, None, False))
    monkeypatch.setattr(recorder, "system_sensors", lambda me: (
        lambda: sense(clock.t - start)[0], lambda: sense(clock.t - start)[1], lambda: sense(clock.t - start)[2]))
    if add:
        real_add = recorder.Store.add
        monkeypatch.setattr(recorder.Store, "add", lambda self, **kw: add(clock.t - start) or real_add(self, **kw))
    control = recorder.Control()
    control.stop = Stop(clock, start + seconds)
    recorder._record(cfg, None, control)
    return grabs


def test_every_n_seconds_and_at_once_on_a_switch(tmp_path, monkeypatch):
    # Excel for 20 s, a 2-second look at WeChat, then Excel again
    def script(t):
        return ("WeChat.exe", "WeChat", 9) if 20 <= t < 22 else ("EXCEL.EXE", "Book1", int(t))
    grabs = run(tmp_path, monkeypatch, 5, script, 40)
    times = [t for t, _ in grabs]
    assert ("WeChat.exe" in [a for _, a in grabs])                      # the short look is caught
    assert [t for t, a in grabs if a == "WeChat.exe"] == [20]           # at once, not at 25
    assert times[:4] == [0, 5, 10, 15] and 22 in times                  # and back to Excel at once
    assert len(grabs) <= 10


def test_three_and_ten_seconds(tmp_path, monkeypatch):
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    assert [t for t, _ in run(tmp_path, monkeypatch, 3, still, 13)] == [0, 3, 6, 9, 12]
    assert [t for t, _ in run(tmp_path, monkeypatch, 10, still, 35)] == [0, 10, 20, 30]


def test_a_video_is_taken_less_often(tmp_path, monkeypatch):
    # Smart storage still samples the screen for a transition back to work,
    # but saves and indexes only every third frame of continuous video.
    saved = []
    run(tmp_path, monkeypatch, 5, lambda t: ("vlc.exe", "movie.mp4", 0), 120, video=True, add=saved.append)
    late = [t for t in saved if t >= 40]
    assert len(late) >= 2 and all(b - a == 15 for a, b in zip(late, late[1:]))


def test_the_setting_takes_only_3_5_or_10(tmp_path):
    from test_forget import api_of
    api = api_of(tmp_path)
    assert api.settings()["capture_every"] == 5
    assert api.set_settings({"capture_every": 3})["capture_every"] == 3
    assert api.set_settings({"capture_every": 1})["capture_every"] == 3          # not offered: ignored
    assert load_settings(tmp_path).capture_every == 3


def test_on_battery_every_10_seconds(tmp_path, monkeypatch):
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    grabs = run(tmp_path, monkeypatch, 5, still, 65, sensors=lambda t: (0.0, (60, False), False))
    assert [t for t, _ in grabs] == [0, 10, 20, 30, 40, 50, 60]


def test_a_full_screen_game_every_15_seconds_and_switches_wait(tmp_path, monkeypatch):
    def script(t):                                   # the game's own windows flicker titles
        return ("game.exe", f"Level {int(t) // 3}", int(t))
    grabs = run(tmp_path, monkeypatch, 5, script, 62, sensors=lambda t: (10.0, None, True))
    assert [t for t, _ in grabs] == [0, 15, 30, 45, 60]


def test_a_very_busy_computer_pauses_then_carries_on(tmp_path, monkeypatch):
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    grabs = run(tmp_path, monkeypatch, 5, still, 120,
                sensors=lambda t: (99.0 if 20 <= t < 60 else 5.0, None, False))
    times = [t for t, _ in grabs]
    assert not [t for t in times if 30 <= t < 60]    # nothing while it was that busy
    assert [t for t in times if t >= 80]             # and back once it calmed down


def test_a_screenshot_that_fails_to_save_does_not_stop_recording(tmp_path, monkeypatch):
    def add(t):
        if 9 <= t < 11:
            raise RuntimeError("database is locked")
    grabs = run(tmp_path, monkeypatch, 5, lambda t: ("EXCEL.EXE", "Book1", int(t)), 31, add=add)
    assert [t for t, _ in grabs] == [0, 5, 10, 15, 20, 25, 30]


def test_clean_up_runs_beside_recording_and_waits_for_the_charger(tmp_path, monkeypatch):
    from deskmemory import busy, retention
    ran = []
    monkeypatch.setattr(recorder, "CLEANUP_FIRST_SEC", 0)                # (it waits 10 minutes after start)
    monkeypatch.setattr(retention, "auto_due", lambda store: True)
    monkeypatch.setattr(busy, "busy", lambda: "")
    monkeypatch.setattr(retention, "run", lambda st, d, s, quiet=None, guard=None: ran.append(threading.current_thread().name)
                        or {"keyframes": 0, "dropped": 0, "captures_deleted": 0})
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    run(tmp_path, monkeypatch, 5, still, 20, sensors=lambda t: (0.0, (30, False), False))
    assert ran == []                                                     # 30% on battery: later
    grabs = run(tmp_path, monkeypatch, 5, still, 20, sensors=lambda t: (0.0, (30, True), False))
    for th in threading.enumerate():
        if th.name == "upkeep":
            th.join(5)
    assert ran == ["upkeep"] and [t for t, _ in grabs] == [0, 5, 10, 15]   # not on the recording thread


@pytest.mark.parametrize("choice,battery,busy_with,expected", [
    ("original", (90, True), "", None), ("small", (90, True), "", 300), ("small", (90, False), "", 60),
    ("small", (30, False), "", None), ("small", (90, True), "call", "stopped")])
def test_smaller_pictures_only_if_chosen_and_not_in_the_way(tmp_path, monkeypatch, choice, battery, busy_with, expected):
    from deskmemory import busy, retention
    ran = []
    s = load_settings(tmp_path)
    s.kept_pictures = choice
    save_settings(tmp_path, s)
    monkeypatch.setattr(recorder, "CLEANUP_FIRST_SEC", 0)
    monkeypatch.setattr(busy, "wait_until_free", lambda **kw: None)       # as after waiting as long as it does
    monkeypatch.setattr(retention, "auto_due", lambda store: False)
    monkeypatch.setattr(retention, "keys_to_shrink", lambda store: True)
    monkeypatch.setattr(busy, "busy", lambda: busy_with)

    def shrink(store, data_dir, *, seconds, stop):
        ran.append("stopped" if busy_with and stop() else seconds)
        return dict(made=0, bytes_before=0, bytes_after=0)
    monkeypatch.setattr(retention, "shrink_keys", shrink)
    run(tmp_path, monkeypatch, 5, lambda t: ("EXCEL.EXE", "Book1", int(t)), 20, sensors=lambda t: (0.0, battery, False))
    for th in threading.enumerate():
        if th.name == "upkeep":
            th.join(5)
    assert ran == ([expected] if expected else [])


@pytest.mark.parametrize("battery, converted", [((90, True), True), ((30, False), False)])
def test_an_older_history_is_converted_while_recording(tmp_path, monkeypatch, capsys, battery, converted):
    from contextlib import closing
    from deskmemory import busy, retention, slim
    from deskmemory.crypto import load_key
    from older_history import older
    with closing(older(Config(data_dir=tmp_path).db_path, load_key(tmp_path))) as store:
        for i in range(300):
            store.add(ts=1_700_000_000 + i, image_path="", dhash="0", app="Mail", window_title="", size=(1, 1), text=f"发票 {i}\nmenu")
    monkeypatch.setattr(recorder, "CLEANUP_FIRST_SEC", 0)
    monkeypatch.setattr(retention, "auto_due", lambda store: False)
    monkeypatch.setattr(busy, "busy", lambda: "")

    def script(t):
        for th in threading.enumerate():        # real work meets a clock that runs much faster: give it the time
            if th.name == "upkeep":
                th.join(20)
        return "EXCEL.EXE", "Book1", int(t)
    run(tmp_path, monkeypatch, 5, script, 20, sensors=lambda t: (0.0, battery, False))
    out = capsys.readouterr().out
    assert ("[slim] text database: " in out) is converted and "couldn't save" not in out and "will go on later" not in out
    with closing(recorder.Store(Config(data_dir=tmp_path).db_path)) as store:
        assert slim.due(store) is not converted and store.get_meta(slim.PACKED) is None
        assert sum(h.frames for h in store.search("menu", 99)) == 300 and store.search("发票 7", 99) and store.search("text")


def test_every_screenshot_is_saved_with_the_language_plan(tmp_path, monkeypatch, capsys):
    run(tmp_path, monkeypatch, 5, lambda t: ("EXCEL.EXE", "Book1", int(t)), 21)
    out = capsys.readouterr().out
    assert "couldn't save" not in out and out.count(" chars, OCR ") >= 1


def test_no_clean_up_while_the_app_is_starting(tmp_path, monkeypatch):
    from deskmemory import busy, retention
    ran = []
    monkeypatch.setattr(retention, "auto_due", lambda store: True)
    monkeypatch.setattr(busy, "busy", lambda: "")
    monkeypatch.setattr(retention, "run", lambda st, d, s, quiet=None, guard=None: ran.append(1)
                        or {"keyframes": 0, "dropped": 0, "captures_deleted": 0})
    run(tmp_path, monkeypatch, 5, lambda t: ("EXCEL.EXE", "Book1", int(t)), 20, sensors=lambda t: (0.0, (90, True), False))
    assert ran == []                                                     # 12-11: not in the first 10 minutes


@pytest.mark.parametrize("choice, during", [(None, [20, 35, 50]), (-1, [])])
def test_a_game_every_15_seconds_or_not_at_all_and_at_once_after_it(tmp_path, monkeypatch, capsys, choice, during):
    if choice is not None:
        s = load_settings(tmp_path)
        s.pace_fullscreen = choice
        save_settings(tmp_path, s)
    real = recorder.Pace
    now = []

    def script(t):
        now[:] = [t]
        return ("tower.exe", "Tower", int(t)) if 10 <= t < 60 else ("EXCEL.EXE", "Book1", int(t))
    monkeypatch.setattr(recorder, "Pace", lambda *sensors: real(*sensors[:3], game=lambda: 10 <= now[0] < 60))
    times = [t for t, _ in run(tmp_path, monkeypatch, 5, script, 75)]
    assert [t for t in times if 10 <= t < 60] == during
    assert 60 in times and [t for t in times if t > 60]
    said = capsys.readouterr().out
    assert "a game is in front" in said and "full screen" not in said      # it was in a window


@pytest.mark.parametrize("choice, game, works, new_way, usual_way", [
    (0, True, True, True, False),               # no adjustment: as often as ever, but the game doesn't feel it
    (0, True, False, True, True),               # ... if this PC can. If not, the usual way
    (15, True, True, True, False),              # what everybody has, unless they chose something else
    (15, False, True, True, False),             # a film
    (-1, True, True, False, False),             # none at all
])
def test_a_game_is_recorded_without_holding_it_up(tmp_path, monkeypatch, capsys, choice, game, works, new_way, usual_way):
    from deskmemory import busy
    now, quiet, taken, closed = [0], [], [], []

    class Screen:
        possible = True

        def grab(self):
            taken.append(round(now[0]))
            if not works:
                raise OSError("not on this PC")
            return Image.new("RGB", (160, 90), (int(now[0]) * 4, 90, 160)), 0, 0

        def close(self):
            closed.append(round(now[0]))

    class Quiet:
        def set(self, on):
            if quiet[-1:] != [on]:
                quiet.append(on)

    def script(t):
        now[:] = [t]
        return ("tower.exe", "Tower", int(t)) if 30 <= t < 60 else ("EXCEL.EXE", "Book1", int(t))
    real = recorder.Pace
    monkeypatch.setattr(recorder, "Pace", lambda *sensors: real(*sensors, game=lambda: game and 30 <= now[0] < 60))
    monkeypatch.setattr(recorder, "GameScreen", Screen)
    monkeypatch.setattr(busy, "quiet", Quiet())
    s = load_settings(tmp_path)
    s.pace_fullscreen = choice
    save_settings(tmp_path, s)
    times = [t for t, _ in run(tmp_path, monkeypatch, 5, script, 75, sensors=lambda t: (0.0, None, not game and 30 <= t < 60))]
    assert bool(taken) == new_way and all(30 <= t < 60 for t in taken)
    assert all(b - a >= choice for a, b in zip(taken, taken[1:]))
    assert any(30 <= t < 60 for t in times) == usual_way
    assert [t for t in times if t < 30] and [t for t in times if t >= 60]
    assert quiet == ([False, True, False] if new_way else [False])
    assert not new_way or not [t for t in closed if 30 <= t < 60]         # stays open for the whole game
    assert capsys.readouterr().out.count("[game] screenshots through " + ("DXGI" if works else "GDI")) == new_way


def test_our_own_window_is_not_slowed_down_when_it_fills_the_screen(tmp_path, monkeypatch):
    from deskmemory import busy
    for front, slowed in (("DeskMemory", False), ("A film", True)):
        quiet = []
        monkeypatch.setattr(busy, "quiet", SimpleNamespace(set=quiet.append))
        run(tmp_path, monkeypatch, 5, lambda t: ("some.exe", front, 0), 20, sensors=lambda t: (0.0, None, True))
        assert quiet and any(quiet) == slowed
