from types import SimpleNamespace

import pytest

from deskmemory.instance import AlreadyRunning, SingleInstance
from deskmemory.store import Store

KEY = bytes(range(32))


def test_only_one_recorder(tmp_path):
    first = SingleInstance(tmp_path)
    with pytest.raises(AlreadyRunning):
        SingleInstance(tmp_path)
    first.release()
    SingleInstance(tmp_path).release()   # free again after the first one stops


def test_activity_inside_a_pause_is_not_saved(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    s.pause_start(100.0)
    s.pause_end(200.0)
    s.pause_start(300.0)                  # still paused (no end yet)
    v = lambda ts: SimpleNamespace(ts=ts, browser="chrome", url="https://a.com/x", title="t",
                                   domain="a.com", duration=0)
    assert s.add_web_visits([v(50.0), v(150.0), v(250.0), v(350.0)]) == 2   # 50 and 250
    ev = lambda ts: SimpleNamespace(ts=ts, kind="created", path=r"C:\a.txt", src_path=None,
                                    is_dir=False, size=1, mtime=ts)
    assert s.add_file_events([ev(150.0), ev(250.0)]) == 1
    assert s.in_pause(1e12) and not s.in_pause(99.0)


def test_icon_follows_state():
    import threading
    from deskmemory.tray import make_icon, state_of
    c = SimpleNamespace(paused=threading.Event(), status="recording")
    assert state_of(c, safe=False, error=None) == "recording"
    assert state_of(c, safe=True, error=None) == "safe"
    c.status = "not capturing: private browser window"
    assert state_of(c, safe=False, error=None) == "blocked"
    c.paused.set()
    assert state_of(c, safe=False, error=None) == "paused"
    assert state_of(c, safe=False, error="already running") == "error"
    from deskmemory import brainicon
    looks = {st: make_icon(st, 16).tobytes() for st in brainicon.STATES}
    assert len(set(looks.values())) == 5                       # five different pictures
    assert make_icon("recording", 64).size == (64, 64)
    assert make_icon("recording", 24).getpixel((0, 0))[3] == 0     # 24 px: 16 px brain, centred
    for old in brainicon.STATES:
        for new in brainicon.STATES:
            frames = brainicon.transition_frames(old, new)
            assert bool(frames) == (old != new)
            assert len(frames) < brainicon.TRAY_FPS
            for frame in frames:
                assert all(0 <= x < 16 and 0 <= y < 16 for x, y, _ in frame)
                if new == "error":
                    assert (13, 14, "#ffffff") in frame


def test_lock_is_per_data_folder(tmp_path):
    from deskmemory.instance import mutex_name
    a, b = tmp_path / "real", tmp_path / "newpc"
    assert mutex_name(a) != mutex_name(b)
    assert mutex_name(a) == mutex_name(tmp_path / "." / "real")
    first = SingleInstance(a)
    SingleInstance(b).release()          # a different folder is not blocked
    first.release()


def test_second_start_rings_the_first_trays_doorbell(tmp_path):
    import sys
    from deskmemory import tray
    first = tray.first_tray(tmp_path)
    if sys.platform != "win32":
        assert first is True                     # no doorbell off Windows
        return
    import win32api
    import win32event
    try:
        assert first not in (None, True)         # we are the first tray: here is our doorbell
        assert tray.first_tray(tmp_path) is None  # a second start: rings it and steps aside
        assert win32event.WaitForSingleObject(first, 0) == win32event.WAIT_OBJECT_0   # it rang
    finally:
        win32api.CloseHandle(first)
        while tray._keep:
            win32api.CloseHandle(tray._keep.pop())


def test_recorder_restarts_after_a_hiccup_and_gives_up_after_three():
    from deskmemory.recorder import Control
    from deskmemory.tray import keep_recording
    runs, reports, error = [], [], []

    def flaky():                      # crashes once, then records until stopped
        runs.append(1)
        if len(runs) == 1:
            raise OSError("file locked")
    keep_recording(flaky, Control(), lambda e, fatal: reports.append(fatal), error, wait=0)
    assert len(runs) == 2 and reports == [False] and error == []     # a hiccup: not fatal

    runs.clear()

    def broken():
        runs.append(1)
        raise RuntimeError("no such column: x")
    reports.clear()
    keep_recording(broken, Control(), lambda e, fatal: reports.append(fatal), error, wait=0)
    assert len(runs) == 3 and error == ["RuntimeError: no such column: x"]
    assert reports == [False, False, True]                         # only the last one closes it


def test_already_running_is_not_retried():
    from deskmemory.instance import AlreadyRunning
    from deskmemory.recorder import Control
    from deskmemory.tray import keep_recording
    error, runs = [], []

    def busy():
        runs.append(1)
        raise AlreadyRunning("busy")
    keep_recording(busy, Control(), lambda e, fatal: None, error, wait=0)
    assert runs == [1] and error == ["busy"]


def test_icon_fills_every_tray_size():
    # 125% / 150% scaling ask for 20 / 24 px: the brain must reach the edges, not sit
    # small in the middle (it used to be a 16 px brain centred in a 24 px box).
    from deskmemory import brainicon
    for n in (16, 20, 24, 32, 40, 48):
        img = brainicon.icon("recording", n)
        assert img.size == (n, n)
        left, top, right, bottom = img.getbbox()
        assert left == 0 and right == n          # full width
        assert bottom >= n - 1                   # down to the bottom edge
