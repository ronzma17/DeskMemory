from types import SimpleNamespace

import pytest

from screenmemory.instance import AlreadyRunning, SingleInstance
from screenmemory.store import Store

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
    from screenmemory.tray import COLORS, make_icon, state_of
    c = SimpleNamespace(paused=threading.Event(), status="recording")
    assert state_of(c, safe=False, error=None) == "recording"
    assert state_of(c, safe=True, error=None) == "safe"
    c.status = "not capturing: private browser window"
    assert state_of(c, safe=False, error=None) == "blocked"
    c.paused.set()
    assert state_of(c, safe=False, error=None) == "paused"
    assert state_of(c, safe=False, error="already running") == "error"
    for st in COLORS:
        img = make_icon(st)
        assert img.size == (64, 64) and img.getpixel((8, 32))[:3] == COLORS[st]


def test_lock_is_per_data_folder(tmp_path):
    from screenmemory.instance import mutex_name
    a, b = tmp_path / "real", tmp_path / "newpc"
    assert mutex_name(a) != mutex_name(b)
    assert mutex_name(a) == mutex_name(tmp_path / "." / "real")
    first = SingleInstance(a)
    SingleInstance(b).release()          # a different folder is not blocked
    first.release()
