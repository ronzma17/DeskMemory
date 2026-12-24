"""During a game this program keeps to two cores, at the lowest priority. What it starts meanwhile doesn't."""
import os
import subprocess
import sys

import pytest

from deskmemory import accounts, appwindow, busy, login, osopen, restore, tray, updater

ALL = {"cores": list(range(8)), "nice": 16384}
FEW = {"cores": [6, 7], "nice": 64}


@pytest.fixture
def now(monkeypatch):
    """What this program may use at the moment, on a made-up PC with eight cores."""
    import psutil
    now = {**ALL}

    class Me:
        def cpu_affinity(self, to=None):
            if to is None:
                return now["cores"]
            now["cores"] = to

        def nice(self, to=None):
            if to is None:
                return now["nice"]
            now["nice"] = to
    monkeypatch.setattr(busy, "IS_WIN", True)
    monkeypatch.setattr(psutil, "Process", Me)
    monkeypatch.setattr(psutil, "IDLE_PRIORITY_CLASS", 64, raising=False)
    return now


def test_the_program_keeps_to_two_cores_and_gets_the_others_back(now):
    quiet = busy.Quiet()
    for _ in range(2):
        quiet.set(True)
        assert now == FEW
    for _ in range(2):
        quiet.set(False)
        assert now == ALL


def test_it_has_them_all_while_it_starts_another_program(now):
    quiet = busy.Quiet()
    quiet.set(True)
    with pytest.raises(OSError):
        with quiet.lifted():
            assert now == ALL
            quiet.set(True)                               # the recorder says it every second
            assert now == ALL
            raise OSError("couldn't be started")
    quiet.set(True)
    assert now == FEW
    quiet.set(False)
    assert now == ALL


def an_update(folder, _):
    u = updater.Updater(folder / "data")
    u.staged = folder / "new"
    u.state["phase"] = "ready"
    for d in (u.staged, folder / "program"):
        d.mkdir()
    assert u.install(lambda: None, restart=False)["phase"] == "installing"


@pytest.mark.parametrize("start", [
    lambda *_: appwindow.AppWindow().show("http://127.0.0.1:1/"),
    an_update,
    lambda *_: restore.relaunch(),
    lambda *_: osopen.open_path("a.txt"),
    lambda *_: osopen.reveal("a.txt"),
    lambda *_: tray.open_terminal(),
    lambda _, browser: accounts.from_browser(lambda *a: "https://example.com", browser),
    lambda _, browser: login.google_tokens("id", "secret", open_browser=browser),
], ids=["our window", "an update", "after a restore", "a file", "its folder", "PowerShell", "a sign-in", "Google"])
def test_a_program_started_during_a_game_is_not_slow_for_as_long_as_it_runs(now, monkeypatch, tmp_path, start):
    seen = []

    def starts(*_, **__):
        seen.append({**now})
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "Popen", starts)
    monkeypatch.setattr(subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
    monkeypatch.setattr(os, "startfile", starts, raising=False)
    monkeypatch.setattr(updater, "install_dir", lambda: tmp_path / "program")
    monkeypatch.setattr(updater.Updater, "can_self_update", lambda self: True)
    for m in (accounts, login):
        monkeypatch.setattr(m, "wait_for_code", lambda port, state: port.append(1) or "code")
    monkeypatch.setattr(login, "_json", lambda *_: {"id_token": "x"})
    monkeypatch.setattr(busy, "quiet", busy.Quiet())
    busy.quiet.set(True)
    assert now == FEW
    start(tmp_path, starts)
    assert seen == [ALL]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_windows_hands_them_on_to_what_is_started():
    ask = [sys.executable, "-c", "import psutil; me = psutil.Process(); print(me.cpu_affinity(), int(me.nice()))"]
    usual, quiet = subprocess.check_output(ask), busy.Quiet()
    quiet.set(True)
    try:
        assert subprocess.check_output(ask) != usual
        with quiet.lifted():
            assert subprocess.check_output(ask) == usual
    finally:
        quiet.set(False)
    assert subprocess.check_output(ask) == usual
