"""Disposable installs on simulated separate program and data volumes."""
import hashlib
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

import pytest

from deskmemory import packaged, updater
from test_updater import INFO, make_zip, serve, wait


def other_disk(monkeypatch, data):
    stat = Path.stat

    def different_volume(path, *args, **kwargs):
        s = stat(path, *args, **kwargs)
        if path == data:
            return os.stat_result((*s[:2], s.st_dev + 1, *s[3:]))
        return s

    monkeypatch.setattr(Path, "stat", different_volume)


@pytest.fixture
def windows(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    app = tmp_path / "Desk Memory" / "program"
    (app / "_internal").mkdir(parents=True)
    exe = app / "DeskMemory.exe"
    exe.write_bytes(b"old")
    (app.parent / "DeskMemory.setup").write_text("zh-Hans")
    monkeypatch.setattr(updater, "sys", SimpleNamespace(platform="win32", executable=str(exe), frozen=True))
    monkeypatch.setattr(packaged, "is_packaged", lambda: False)
    monkeypatch.setattr(updater, "_local_drive", lambda _: True)
    return updater.Updater(data), app


def test_block_reason_preserves_normal_install_and_protects_data(windows, monkeypatch):
    u, app = windows
    (app.parent / "DeskMemory.setup").unlink()
    assert u.can_self_update() and u.block_reason() == ""
    assert updater.Updater(app / "data").block_reason() == "data"
    assert updater.Updater(u.data_dir / "missing").block_reason() == "permission"
    other_disk(monkeypatch, u.data_dir)
    assert u.block_reason() == "volume"
    (app.parent / "DeskMemory.setup").touch()
    monkeypatch.setattr(updater, "_local_drive", lambda _: False)
    assert u.block_reason() == "volume"
    monkeypatch.setattr(packaged, "is_packaged", lambda: True)
    assert u.block_reason() == "store"
    assert not u.can_self_update()


def test_eligibility_changed_before_staging_leaves_every_directory_intact(windows, monkeypatch):
    u, app = windows
    other_disk(monkeypatch, u.data_dir)
    keep = u.data_dir / "update" / INFO["latest"] / "keep"
    keep.parent.mkdir(parents=True)
    keep.touch()
    assert u.can_self_update()
    (app.parent / "DeskMemory.setup").unlink()
    u.start(INFO)
    assert wait(u)["error"] == "volume"
    assert keep.exists() and (app / "DeskMemory.exe").exists()


@pytest.mark.parametrize("case", ["ready", "checksum", "cancel", "revoked", "no-space"])
def test_windows_cross_disk_private_stage(windows, monkeypatch, case):
    u, app = windows
    other_disk(monkeypatch, u.data_dir)
    assert u.can_self_update()
    keep = app.parent / ".deskmemory-update-other"
    keep.mkdir()
    (keep / "file").write_text("keep")
    archive = make_zip({"DeskMemory/DeskMemory.exe": b"new"})
    digest = "0" * 64 if case == "checksum" else hashlib.sha256(archive).hexdigest()
    serve(monkeypatch, archive, digest + "  DeskMemory-9.9.9-windows-x64.zip")
    if case == "no-space":
        from deskmemory import jobs
        monkeypatch.setattr(jobs, "free_bytes", lambda p: 0 if p.parent == app.parent else 10**12)
    u.start(INFO)
    state = wait(u)
    if case in ("checksum", "no-space"):
        assert state["phase"] == "error"
        assert state["error"] == ("disk_full" if case == "no-space" else "checksum")
    else:
        assert state["phase"] == "ready"
        stage = u.staged
        assert stage.parent.parent == app.parent and stage.parent != keep
        assert (stage / "DeskMemory.exe").read_bytes() == b"new"
        calls = []
        monkeypatch.setattr(updater.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
        if case == "cancel":
            u._set(version="9.9.9-beta.1")
            u.leave_beta()
            assert not stage.exists()
        elif case == "revoked":
            (app.parent / "DeskMemory.setup").unlink()
            assert u.install(None, restart=False)["phase"] == "error"
            assert not calls
        else:
            assert u.install(None, restart=False)["phase"] == "installing"
            args, opts = calls[0]
            assert opts["cwd"] == u.data_dir / "update"
            assert (opts["cwd"] / "apply.ps1").is_file()
            assert args[-5:-2] == [str(app), str(stage), "no"]
            assert args[-1] == "yes" and stage.exists()
    if case != "ready":
        assert list(app.parent.glob(".deskmemory-update-*")) == [keep]
    assert (app / "DeskMemory.exe").read_bytes() == b"old"
    assert (keep / "file").read_text() == "keep"


@pytest.mark.parametrize("waits", [True, False])
def test_windows_closes_only_for_a_helper_that_waits(windows, monkeypatch, waits):
    """Up to 1.0.7 PowerShell was started without any console and ended at once: the app closed for good."""
    u, app = windows
    u.staged = app.parent / "new"
    u.staged.mkdir()
    u.state["phase"] = "ready"
    started, closed = [], threading.Event()

    class Helper:
        def __init__(self, args, creationflags, **_):
            started.append(creationflags)

        def wait(self, timeout):
            if waits:
                raise subprocess.TimeoutExpired("powershell", timeout)
            return 1

    monkeypatch.setattr(updater.subprocess, "Popen", Helper)
    state = u.install(closed.set)
    hidden, detached = 0x08000000, 0x00000008
    assert started[0] & hidden and not started[0] & detached
    assert closed.wait(1.5) == waits
    assert state["phase"] == ("installing" if waits else "error")
    assert (app / "DeskMemory.exe").read_bytes() == b"old"


@pytest.mark.skipif(os.name != "posix", reason="requires a POSIX shell and ownership")
def test_mac_private_volume_and_cleanup(tmp_path, monkeypatch):
    app = tmp_path / "My Apps" / "DeskMemory.app"
    app.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    other_disk(monkeypatch, data)
    monkeypatch.setattr(updater, "sys", SimpleNamespace(platform="darwin", frozen=True))
    monkeypatch.setattr(updater, "_local_drive", lambda _: True)
    monkeypatch.setattr(updater, "mac_bundle", lambda: app)
    monkeypatch.setattr(updater, "mac_team", lambda p: "")
    assert updater.Updater(data).block_reason() == "signature"
    monkeypatch.setattr(updater, "mac_team", lambda p: "1234567890")
    u = updater.Updater(data)
    app.parent.chmod(0o777)
    assert u.block_reason() == "volume"
    app.parent.chmod(0o700)
    assert u.can_self_update()
    stage = app.parent / ".deskmemory-update-example" / app.name
    stage.mkdir(parents=True)
    (stage / "version").write_text("new")
    updater.subprocess.run(["/bin/sh", "-c", updater.APPLY_MAC, "test",
                            str(app), str(stage), "no", "99999999", "yes"], check=True, timeout=4)
    assert (app / "version").read_text() == "new"
    assert not stage.parent.exists()
