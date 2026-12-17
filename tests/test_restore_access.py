"""Directory swaps must never strand an open recorder on an older database."""
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from pathlib import Path

import psutil
import pytest

from deskmemory import __main__, instance, restore, tray


def prepare(home):
    home.mkdir()
    (home / "marker").write_text("old")
    target = restore.pending_dir(home)
    target.mkdir()
    (target / "marker").write_text("new")
    restore.finish_prepare(home, target, {"from": "test"})


def assert_deferred(home):
    assert (home / "marker").read_text() == "old"
    assert restore.is_ready(home)["from"] == "test"
    assert not list(home.parent.glob(home.name + ".before-restore-*"))


def assert_restored(home):
    assert (home / "marker").read_text() == "new"
    assert restore.is_ready(home) is None
    previous = Path(restore.take_done(home)["old"])
    assert (previous / "marker").read_text() == "old"
    assert restore.apply_pending(home) is None


def test_other_process_defers_swap_even_before_worker_starts(tmp_path):
    home = tmp_path / "memory"
    prepare(home)
    code = """
import sys
from pathlib import Path
from deskmemory.instance import data_access
with data_access(Path(sys.argv[1])):
    print("ready", flush=True)
    sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-c", code, str(home)], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            assert proc.stdout.readline().strip() == "ready"
            with instance.data_access(home):  # another reader can still reopen the app
                pass
            assert restore.apply_pending(home) is None
            assert_deferred(home)
            other = tmp_path / "independent"
            prepare(other)
            assert restore.apply_pending(other)
            assert_restored(other)
        finally:
            proc.stdin.close()
    assert proc.returncode == 0
    assert restore.apply_pending(home)
    assert_restored(home)


def test_legacy_recorder_alone_defers_restore(tmp_path):
    home = tmp_path / "memory"
    prepare(home)
    holder = instance.SingleInstance(home)
    try:
        assert restore.apply_pending(home) is None
        assert_deferred(home)
        with pytest.raises(instance.AlreadyRunning):
            instance.SingleInstance(home)
    finally:
        holder.release()
    assert restore.apply_pending(home)
    assert_restored(home)


def test_second_start_reopens_legacy_tray_instead_of_swapping(tmp_path, monkeypatch):
    home = tmp_path / "memory"
    prepare(home)
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))
    if os.name != "nt":
        monkeypatch.setattr(sys, "platform", "darwin")
    first = tray.first_tray(home)

    def reopen(cfg, login):
        assert tray.first_tray(cfg.data_dir) is None
        return 0

    monkeypatch.setattr(tray, "run_tray", reopen)
    try:
        assert __main__.main(["tray"]) == 0
        assert_deferred(home)
        if os.name == "nt":
            import win32event
            assert win32event.WaitForSingleObject(first, 0) == win32event.WAIT_OBJECT_0
        else:
            assert first[1].exists()
    finally:
        if os.name == "nt":
            import win32api
            win32api.CloseHandle(first)
            win32api.CloseHandle(tray._keep.pop())
        else:
            first[0].close()
    assert restore.apply_pending(home)
    assert_restored(home)


def test_command_holds_access_until_it_finishes(tmp_path, monkeypatch):
    home = tmp_path / "memory"
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))

    def running(cfg, args):
        prepare(home)
        assert restore.apply_pending(cfg.data_dir) is None
        assert_deferred(home)
        return 0

    monkeypatch.setattr(__main__, "_run", running)
    assert __main__.main(["tray"]) == 0
    assert restore.apply_pending(home)
    assert_restored(home)


def test_start_during_rename_never_sees_empty_directory(tmp_path, monkeypatch):
    home = tmp_path / "memory"
    prepare(home)
    original = os.replace
    gap, proceed, trying = threading.Event(), threading.Event(), threading.Event()

    def pause_swap(src, dst):
        original(src, dst)
        if src == home:
            gap.set()
            assert proceed.wait(10)

    def read():
        trying.set()
        with instance.data_access(home):
            return (home / "marker").read_text()

    monkeypatch.setattr(os, "replace", pause_swap)
    with ThreadPoolExecutor(max_workers=2) as pool:
        swap = pool.submit(restore.apply_pending, home)
        try:
            assert gap.wait(5) and not home.exists()
            assert restore.apply_pending(home) is None
            waiting = pool.submit(read)
            assert trying.wait(5)
            with pytest.raises(FutureTimeout):
                waiting.result(timeout=.1)
        finally:
            proceed.set()
        assert swap.result(timeout=5)
        assert waiting.result(timeout=5) == "new"
    assert_restored(home)


def test_failed_swap_restores_old_directory_and_releases_access(tmp_path, monkeypatch):
    home = tmp_path / "memory"
    prepare(home)
    original = os.replace

    def fail_swap(src, dst):
        if src == restore.pending_dir(home):
            raise PermissionError("in use")
        original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_swap)
        assert "trying again" in restore.apply_pending(home)
        assert_deferred(home)
    assert restore.apply_pending(home)
    assert_restored(home)


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_relaunch_timeout_never_touches_data(tmp_path, monkeypatch, platform):
    home = tmp_path / "memory"
    prepare(home)
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))
    monkeypatch.setenv(restore.WAIT_ENV, "1234")
    monkeypatch.setattr(sys, "platform", platform)

    class StillRunning:
        def __init__(self, pid):
            self.pid = pid

        def wait(self, timeout):
            raise psutil.TimeoutExpired(timeout, pid=self.pid)

    monkeypatch.setattr(psutil, "Process", StillRunning)
    with pytest.raises(SystemExit, match="Previous DeskMemory"):
        __main__.main(["tray"])
    assert restore.WAIT_ENV not in os.environ
    assert_deferred(home)
