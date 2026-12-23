"""tools/game_test.py: which late pictures of a game are blamed on us. The rest of it needs Windows and a game."""
import ctypes
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import game_test
from deskmemory import busy

MS = 1_000_000


def steady(seconds, every=10, without=()):
    return [t * MS for t in range(0, seconds * 1000, every) if not any(a < t < b for a, b in without)]


def test_a_late_picture_counts_against_us_only_while_we_were_working():
    times = steady(20, without=[(5000, 5040), (12000, 12030)])
    got = game_test.frames(times, (0, 20_000 * MS), [(4995 * MS, 5020 * MS), (10_000 * MS, 10_020 * MS)])
    assert (got["late"], got["ours"]) == (2, 1) and round(got["fps"]) == 100 and got["usual"] == 10
    assert got["worst"] == [(40.0, 45), (30.0, None)]             # 40 ms long, on the screen 45 ms after we began
    assert game_test.frames(times[:5], (0, 20_000 * MS), []) is None      # nobody drew anything: no numbers


def test_the_report_names_each_part_and_what_went_wrong(monkeypatch):
    trace = types.SimpleNamespace(file=Path(__file__), problem="", lost=0, pictures=lambda: {
        (7, 1): steady(40, without=[(21_000, 21_080)]), (9, 1): steady(40, 16)[:1300], (9, 2): steady(40, 16)[1300:], (5, 1): steady(40, 1)})
    monkeypatch.setattr(game_test, "_is_desktop", lambda pid: pid == 9)
    done = [["GDI", 21_000 * MS, 21_030 * MS, ""], ["DXGI", 25_000 * MS, 25_002 * MS, "Unavailable DXGI 0x887A0004"]]
    text = game_test.report([("idle", 0, 20_000 * MS), ("old", 20_000 * MS, 40_000 * MS)], types.SimpleNamespace(done=done, log=[]),
                            trace, [30_000 * MS], 7, ["head"])
    first, second = text.split("2. ")
    assert "什么都不做" in first and "慢帧 0" in first and "桌面甲" in first
    assert second.startswith("旧方式，全套，按了 1 次 F8") and "其中我们在干活时 1：80@80" in second and "桌面乙" in second
    assert "GDI 30 毫秒" in second and "没成功：Unavailable DXGI 0x887A0004" in second


def test_the_lobby_is_not_the_game(monkeypatch):
    monkeypatch.setattr(busy, "GAMES", {"league of legends.exe"})
    assert not game_test.not_a_game("league of legends.exe") and not game_test.not_a_game("tower.exe")
    for name in ("", "leagueclientux.exe", "explorer.exe", "wegame.exe", Path(sys.executable).name.lower()):
        assert game_test.not_a_game(name)


def test_the_records_have_the_shape_windows_gives_them():
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert (game_test._Session.text.offset, ctypes.sizeof(game_test._Event), game_test._Event.data.offset) == (120, 112, 96)
        assert (ctypes.sizeof(game_test._LogFile), game_test._LogFile.on_event.offset, ctypes.sizeof(game_test._Enable)) == (448, 424, 48)
