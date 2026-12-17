"""Run the shipped Windows update script against disposable, inert files only."""
import subprocess
import sys

import pytest

from deskmemory.updater import APPLY_PS1


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="requires Windows PowerShell")
PARENT_ID = "99999999"  # No real process to wait for.
PAGE = "_internal/deskmemory/web/index.html"


def _bundle(folder, version):
    for name in ("DeskMemory.exe", "deskmemory-cli.exe", PAGE):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(version)


def _files(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.mark.parametrize("case", [
    "ready", "missing-stage", "missing-exe", "empty-cli", "missing-page", "existing-backup",
])
def test_quiet_swap_and_rollback(tmp_path, case):
    install = tmp_path / "Desk Memory"
    data = tmp_path / "Local Data"
    old = install / "program"
    new = data / "update/9.9.9/DeskMemory"
    backup = install / f"program.previous-{PARENT_ID}"
    _bundle(old, b"original")
    (install / "DeskMemory.setup").write_bytes(b"zh-Hans")
    script = data / "update/apply.ps1"
    script.parent.mkdir(parents=True)
    script.write_text(APPLY_PS1, encoding="utf-8-sig")
    (data / "settings.json").write_bytes(b'{"theme":"dark"}')
    (data / "screenmemory.db").write_bytes(b"synthetic data")
    if case != "missing-stage":
        _bundle(new, b"replacement")
    if case == "missing-exe":
        (new / "DeskMemory.exe").unlink()
    elif case == "empty-cli":
        (new / "deskmemory-cli.exe").write_bytes(b"")
    elif case == "missing-page":
        (new / PAGE).unlink()
    elif case == "existing-backup":
        _bundle(backup, b"previous backup")

    expected = _files(tmp_path)
    if case == "ready":
        for path in _files(new):
            expected[(old / path).relative_to(tmp_path)] = expected.pop((new / path).relative_to(tmp_path))

    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script), str(old), str(new), "no", PARENT_ID],
        cwd=tmp_path, timeout=20,
    )
    assert result.returncode == (0 if case == "ready" else 1)
    assert backup.exists() == (case == "existing-backup")
    assert new.exists() == (case not in {"ready", "missing-stage"})
    assert _files(tmp_path) == expected
