"""12-10: screenshots as often as chosen, slower or paused when that would get in the way."""
import sqlite3
from pathlib import Path

from deskmemory import pace, retention
from deskmemory.pace import Pace


class Sensors:
    def __init__(self):
        self.cpu, self.batt, self.full, self.t = 0.0, None, False, 0.0

    def pace(self):
        return Pace(cpu=lambda: self.cpu, battery=lambda: self.batt, fullscreen=lambda: self.full,
                    clock=lambda: self.t)

    def run(self, p, seconds=20):
        for _ in range(seconds):
            self.t += 1
            p.tick()


def test_plugged_in_and_idle_keeps_the_chosen_pace():
    s = Sensors()
    p = s.pace()
    s.run(p)
    assert p.every(5) == (5, "")
    s.batt = (80, True)                       # a laptop on its charger
    s.t += 60
    s.run(p)
    assert p.every(3) == (3, "")


def test_on_battery_every_10_s_and_30_when_low():
    s = Sensors()
    s.batt = (70, False)
    p = s.pace()
    s.run(p)
    assert p.every(5) == (10, "battery") and p.every(10) == (10, "")
    assert p.battery_level() == 70
    s.batt, s.t = (15, False), s.t + 60
    s.run(p)
    assert p.every(5) == (30, "battery_low")


def test_a_full_screen_game_slows_it_to_15_s():
    s = Sensors()
    s.full = True
    p = s.pace()
    s.run(p)
    assert p.every(5) == (15, "fullscreen")


def test_a_busy_computer_slows_it_then_pauses_then_comes_back():
    s = Sensors()
    p = s.pace()
    s.cpu = 88
    s.run(p)
    assert p.every(5) == (30, "busy")
    s.cpu = 99
    s.run(p)
    assert p.every(5) == (pace.PAUSE, "paused")
    s.cpu = 83                                 # under 95 but not yet calm: still paused
    s.run(p)
    assert p.every(5)[1] == "paused"
    s.cpu = 20
    s.run(p)
    assert p.every(5) == (5, "")


def test_a_game_and_a_busy_computer_pause_it():
    s = Sensors()
    s.full, s.cpu = True, 87
    p = s.pace()
    s.run(p)
    assert p.every(5)[1] == "paused"


def test_slow_screenshots_slow_it_down():
    s = Sensors()
    p = s.pace()
    for _ in range(4):
        p.took(4.0)
    assert p.every(5) == (20, "slow")
    for _ in range(8):
        p.took(0.4)
    assert p.every(5) == (5, "")


def test_a_short_spike_does_not_pause_it():
    s = Sensors()
    p = s.pace()
    s.run(p, 10)
    s.cpu = 100
    s.run(p, 1)                                 # one second of 100%: averaged away
    assert p.every(5) == (5, "")


def test_broken_sensors_never_stop_recording():
    def boom():
        raise OSError("no sensor")
    p = Pace(cpu=boom, battery=boom, fullscreen=boom)
    p.tick()
    assert p.every(5) == (5, "")


def test_recording_pauses_around_the_database_compaction(monkeypatch, tmp_path):
    events = []

    class Store:
        conn = sqlite3.connect(":memory:")

        def compact(self):
            events.append("compact")

        def get_meta(self, k):
            return None

        def set_meta(self, k, v):
            pass

    class Quiet:
        def __enter__(self):
            events.append("pause")

        def __exit__(self, *a):
            events.append("resume")
    monkeypatch.setattr(retention, "make_plan", lambda *a, **k: None)
    monkeypatch.setattr(retention, "apply_plan", lambda *a, **k: {"captures_deleted": 3, "keyframes": 0, "dropped": 0})
    monkeypatch.setattr(retention, "delete_old_events", lambda *a, **k: 0)
    retention.run(Store(), Path(tmp_path), None, quiet=Quiet)
    assert events == ["pause", "compact", "resume"]


class Prefs:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_the_users_choices_decide_each_rule():
    s = Sensors()
    s.batt, s.full = (60, False), True
    p = s.pace()
    s.run(p)
    assert p.every(5) == (15, "fullscreen")
    p.prefs = Prefs(pace_battery=0, pace_fullscreen=0, pace_busy="auto")
    assert p.every(5) == (5, "")                                    # "as usual" for both
    p.prefs = Prefs(pace_battery=30, pace_fullscreen=0, pace_busy="auto")
    assert p.every(5) == (30, "battery")
    p.prefs = Prefs(pace_battery=0, pace_fullscreen=-1, pace_busy="auto")
    assert p.every(5) == (pace.PAUSE, "paused_fullscreen")


def test_busy_can_only_slow_or_be_ignored():
    s = Sensors()
    p = s.pace()
    s.cpu = 99
    s.run(p)
    assert p.every(5)[1] == "paused"
    p.prefs = Prefs(pace_busy="slow")
    assert p.every(5) == (30, "busy")                               # never paused
    p.prefs = Prefs(pace_busy="off")
    assert p.every(5) == (5, "")


def test_the_smooth_settings_are_saved_and_checked(tmp_path):
    from test_forget import api_of
    from deskmemory.privacy import PACE_PREFS, load_settings
    api = api_of(tmp_path)
    got = api.settings()
    assert {k: got[k] for k in PACE_PREFS} == {k: v[0] for k, v in PACE_PREFS.items()}   # recommended by default
    r = api.set_settings({"pace_busy": "slow", "pace_fullscreen": -1, "pace_battery": 0, "upload_half": False,
                          "ocr_auto": False, "pace_notes": False})
    assert (r["pace_busy"], r["pace_fullscreen"], r["pace_battery"], r["upload_half"], r["ocr_auto"], r["pace_notes"]) == \
        ("slow", -1, 0, False, False, False)
    r = api.set_settings({"pace_busy": "whatever", "pace_fullscreen": 7, "wait_games": 1, "pace_battery": True})
    assert r["pace_busy"] == "slow" and r["pace_fullscreen"] == -1 and r["wait_games"] is True and r["pace_battery"] == 0
    s = load_settings(tmp_path)
    assert s.pace_fullscreen == -1 and s.upload_half is False


def test_a_game_that_does_not_fill_the_screen_follows_the_same_choice():
    s = Sensors()
    p = Pace(cpu=lambda: s.cpu, fullscreen=lambda: False, game=lambda: True)
    s.run(p)
    assert p.every(5) == (15, "game")                               # not "full screen": nothing is
    for choice, every in ((30, (30, "game")), (0, (5, "")), (-1, (pace.PAUSE, "paused_game"))):
        p.prefs = Prefs(pace_fullscreen=choice)
        assert p.every(5) == every
    p.prefs, s.cpu = None, 87
    s.run(p)
    assert p.every(5)[1] == "paused"


def test_what_counts_as_a_game():
    from deskmemory.busy import is_game
    known = {r"d:\play\tower.exe", r"c:\program files\google\chrome\application\chrome.exe"}
    steam = r"d:\steamapps\common\tower\tower.exe"
    assert is_game(r"d:\play\tower.exe", False, False, known)                 # in a window, but Windows knows it
    assert is_game(steam, True, False, ()) and not is_game(steam, False, False, ())
    assert is_game(r"e:\old\tower.exe", True, True, ())                       # has the screen for itself
    lol = r"c:\riot games\league of legends"
    assert is_game(lol + r"\game\league of legends.exe", False, False, ()) and is_game(lol + r"\game\league of legends.exe", True, False, ())
    epic = r"c:\program files (x86)\epic games\launcher\portal\binaries\win64\epicgameslauncher.exe"
    for lobby in (lol + r"\leagueclientux.exe", epic):                        # also if it is big, or Windows takes it for a game
        assert not any(is_game(lobby, big, False, listed) for big in (False, True) for listed in ((), {lobby}))
    assert not is_game(r"c:\office\powerpnt.exe", True, False, known)         # slides
    assert not is_game(r"c:\program files\google\chrome\application\chrome.exe", True, True, known)
    assert not is_game("", True, False, known)


def test_full_screen_goes_back_to_every_15_s_once_on_windows(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from deskmemory import privacy
    path = privacy.settings_path(tmp_path)

    def older(value, version):
        privacy.save_settings(tmp_path, privacy.Settings(pace_fullscreen=value, pace_battery=30))
        data = {**json.loads(path.read_text(encoding="utf-8")), "pace_v": version}
        path.write_text(json.dumps({k: v for k, v in data.items() if v is not None}), encoding="utf-8")
    monkeypatch.setattr(privacy, "sys", SimpleNamespace(platform="win32"))
    for version in (None, 2):                           # 1.0.3 and older; 1.0.4 to 1.0.7, which had set it to -1
        for value in (-1, 0, 30, 15):
            older(value, version)
            s = privacy.load_settings(tmp_path)
            assert s.pace_fullscreen == 15 and s.pace_battery == 30       # nothing else changes
    s.pace_fullscreen = -1                              # chosen after the update: stays
    privacy.save_settings(tmp_path, s)
    assert privacy.load_settings(tmp_path).pace_fullscreen == -1
    monkeypatch.setattr(privacy, "sys", SimpleNamespace(platform="darwin"))
    older(-1, None)                                     # a Mac keeps what was chosen there
    assert privacy.load_settings(tmp_path).pace_fullscreen == -1
    older(-1, 2)                                        # but not what a Windows PC's backup brings along
    assert privacy.load_settings(tmp_path).pace_fullscreen == 15


def test_the_page_offers_the_default_first():
    import json
    import re
    from deskmemory import web
    from deskmemory.privacy import PACE_PREFS
    page = (Path(web.__file__).parent / "web/index.html").read_text("utf8")
    choices = page.split("const PACE_UI = [")[1].split("\n];")[0]
    first = {k: json.loads(v) for k, v in re.findall(r'\["(\w+)", \[\[([^],]+)', choices)}
    assert first == {k: allowed[0] for k, allowed in PACE_PREFS.items()}


def test_a_borderless_game_is_found_even_if_other_checks_fail(monkeypatch):
    from deskmemory import busy

    def broken():
        raise OSError("no answer")
    monkeypatch.setattr(busy, "IS_WIN", True)
    for name in ("fullscreen_in_front", "_exclusive", "known_games", "_borderless"):
        monkeypatch.setattr(busy, name, broken)
    monkeypatch.setattr(busy, "_front_program", lambda: "league of legends.exe")      # not even its folder
    assert busy.game_in_front()
    monkeypatch.setattr(busy, "_front_program", lambda: r"d:\steamapps\common\tower\tower.exe")
    assert not busy.game_in_front()
    monkeypatch.setattr(busy, "_borderless", lambda: True)          # smaller than the screen, without a title bar
    assert busy.game_in_front()
    monkeypatch.setattr(busy, "_front_program", broken)
    assert not busy.game_in_front()


def test_a_maximized_window_is_not_full_screen_when_the_taskbar_hides_itself(monkeypatch):
    import ctypes
    import types
    from deskmemory import busy
    window = {"rect": (-8, -8, 1928, 1088), "zoomed": 1, "style": 0x15CF0000}

    def rect_of(_, at):
        r = at._obj
        r.left, r.top, r.right, r.bottom = window["rect"]
        return 1

    def monitor(_, at):
        r = at._obj.rcMonitor
        r.left, r.top, r.right, r.bottom = 0, 0, 1920, 1080
        return 1
    user32 = types.SimpleNamespace(
        GetForegroundWindow=lambda: 7, GetShellWindow=lambda: 1, GetDesktopWindow=lambda: 2, GetClassNameW=lambda *a: 0,
        IsZoomed=lambda _: window["zoomed"], GetWindowLongW=lambda *a: window["style"], GetWindowRect=rect_of,
        MonitorFromWindow=lambda *a: 3, GetMonitorInfoW=monitor)
    monkeypatch.setattr(busy, "IS_WIN", True)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=user32), raising=False)
    assert not busy.fullscreen_in_front()                  # as measured on Windows 11 with Notepad
    window.update(rect=(0, 0, 1920, 1080), zoomed=0, style=0x94000000)
    assert busy.fullscreen_in_front()                      # a film, slides, a borderless game
    window.update(zoomed=1)
    assert busy.fullscreen_in_front()                      # some of them are maximized as well, without a title bar
    window.update(rect=(0, 0, 1920, 1040))
    assert not busy.fullscreen_in_front()
