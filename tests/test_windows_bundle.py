"""Offline checks for release packaging. The real EXEs run after the build in Windows CI."""
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest

from deskmemory.updater import expected_sum, sha256_of
from tools import check_windows_bundle as windows


@pytest.fixture
def dist(tmp_path):
    bundle = tmp_path / "DeskMemory"
    for name in ("DeskMemory.exe", "deskmemory-cli.exe", "_internal/test file", "_internal/.hidden"):
        path = bundle / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"synthetic")
    for name in ("DeskMemory-1.0.0.msix", "DeskMemory-1.0.0-windows-x64-Setup.exe", "DeskMemory-Setup.exe"):
        (tmp_path / name).write_bytes(b"test")
    return tmp_path


def test_zip_payload_and_checksums(dist, monkeypatch):
    checked = []

    def verify(args, **kwargs):
        assert args[1:4] == ["packaging/build_manifest.py", "verify", "1.0.0"]
        assert kwargs["check"] and kwargs["cwd"] == windows.ROOT
        checked.append(Path(args[-1]))

    def smoke(bundle, scratch):
        assert checked == [bundle] and bundle == scratch / "DeskMemory"
        assert not (dist / "SHA256SUMS.txt").exists()
        checked.append((bundle / "_internal/test file").read_bytes())

    monkeypatch.setattr(windows.subprocess, "run", verify)
    monkeypatch.setattr(windows, "check_programs", smoke)
    windows.assemble(dist, "1.0.0")
    assert checked[-1] == b"synthetic" and not checked[0].exists()
    with ZipFile(dist / "DeskMemory-1.0.0-windows-x64.zip") as archive:
        assert "DeskMemory/_internal/.hidden" in archive.namelist()
        assert len(archive.namelist()) == 4
    sums = (dist / "SHA256SUMS.txt").read_text()
    assert len(sums.splitlines()) == 4
    assert (dist / "DeskMemory-1.0.0-windows-x64.zip.sha256").read_text() == sums        # the one to publish
    for path in dist.iterdir():
        if path.is_file() and path.suffix not in (".txt", ".sha256"):
            assert expected_sum(sums, path.name) == sha256_of(path)


def test_no_checksums_on_failure(dist, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("changed bundle")

    monkeypatch.setattr(windows.subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="changed bundle"):
        windows.assemble(dist, "1.0.0")
    assert not (dist / "SHA256SUMS.txt").exists()
    (dist / "DeskMemory-Setup.exe").write_bytes(b"other")
    with pytest.raises(RuntimeError, match="alias"):
        windows.assemble(dist, "1.0.0")


def test_isolated_smoke_refuses_nonempty_profile(dist, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", "real")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "forbidden")

    def stats(args, *, cwd, env, **kwargs):
        assert args == (dist / "DeskMemory/deskmemory-cli.exe", "stats")
        assert cwd == dist and kwargs["timeout"] and kwargs["check"]
        assert env["SCREENMEMORY_HOME"] == env["DESKMEMORY_HOME"] == str(dist / "profile")
        assert "STRIPE_SECRET_KEY" not in env
        return subprocess.CompletedProcess(args, 0, stdout="Captures: 0\nFile events: 0\nWeb visits: 1\n")

    monkeypatch.setattr(windows.subprocess, "run", stats)
    with pytest.raises(RuntimeError, match="empty profile"):
        windows.check_programs(dist / "DeskMemory", dist)
