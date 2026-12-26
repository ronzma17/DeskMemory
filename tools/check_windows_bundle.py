"""Assemble the Windows updater ZIP and exercise its actual executables offline.

Run from the repo root after the installer and MSIX builds with
python -m tools.check_windows_bundle. Never starts a tray, installs or publishes.
"""
from contextlib import closing
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from deskmemory import __version__
from deskmemory.crypto import KEY_FILE, is_plain_sqlite
from deskmemory.store import Store
from deskmemory.updater import sha256_of
from tools.check_windows import test_environment


ROOT = Path(__file__).resolve().parents[1]


def check_programs(bundle, scratch):
    """Use the app and CLI in separate processes against one empty profile."""
    env = test_environment(scratch)
    home = Path(env["DESKMEMORY_HOME"])
    env.update(SCREENMEMORY_HOME=str(home), LOCALAPPDATA=str(scratch))
    cli = bundle / "deskmemory-cli.exe"
    gui = bundle / "DeskMemory.exe"

    def run(*args):
        return subprocess.run(args, cwd=scratch, env=env, check=True, timeout=45,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8", errors="replace").stdout

    stats = run(cli, "stats")
    for label in ("Captures", "File events", "Web visits"):
        if not re.search(rf"^{label}:[ \t]+0$", stats, re.M):
            raise RuntimeError("Packaged CLI failed the empty profile check")
    db = home / "screenmemory.db"
    if not db.stat().st_size or is_plain_sqlite(db) or (home / KEY_FILE).stat().st_size <= 32:
        raise RuntimeError("Expected an encrypted database and a wrapped key")

    # Make the windowed executable write an observable preference without
    # opening a window. Reopen the result and seed one synthetic search result.
    run(gui, "game", "darts")
    marker = "deskmemoryzebrapreflight"
    with closing(Store(db)) as store:
        if store.get_meta("ui:game") != "darts" or not store.conn.execute("PRAGMA cipher_version").fetchone():
            raise RuntimeError("The packaged app did not write to the encrypted profile")
        store.add(ts=1700000000, image_path="", dhash="0", app="Demo", window_title="Sample",
                  size=(1, 1), text=marker)
    if marker not in run(cli, "search", marker) or marker.encode() in db.read_bytes():
        raise RuntimeError("Packaged encrypted search check failed")
    print("Both packaged executables passed the encrypted write and search check.")


def assemble(dist, version):
    """Generate the exact files named in the release workflow in a clean build."""
    bundle = dist / "DeskMemory"
    archive = dist / f"DeskMemory-{version}-windows-x64.zip"
    msix = dist / f"DeskMemory-{version}.msix"
    setup = dist / f"DeskMemory-{version}-windows-x64-Setup.exe"
    alias = dist / "DeskMemory-Setup.exe"
    if not msix.stat().st_size or not setup.stat().st_size or sha256_of(setup) != sha256_of(alias):
        raise RuntimeError("Missing MSIX, empty installer or mismatched Setup alias")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as out:
        for path in sorted(bundle.rglob("*")):
            if path.is_file():
                out.write(path, path.relative_to(dist))
    with tempfile.TemporaryDirectory(prefix="DM test ") as folder:
        scratch = Path(folder)
        with ZipFile(archive) as source:
            source.extractall(scratch)
        unpacked = scratch / bundle.name
        subprocess.run([sys.executable, "packaging/build_manifest.py", "verify", version, str(unpacked)],
                       check=True, cwd=ROOT)
        check_programs(unpacked, scratch)
    sums = "".join(f"{sha256_of(path)}  {path.name}\n" for path in (archive, msix, setup, alias))
    # Two names for one list. Publish only the second: see release_asset in deskmemory/changelog.py.
    for name in ("SHA256SUMS.txt", archive.name + ".sha256"):
        (dist / name).write_text(sums, encoding="ascii")
    print(sums, end="")


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("Run this check on Windows x64 after building all packages.")
    assemble(ROOT / "dist", __version__)
    # Temporary, never merged
    sys.exit(subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "ci_update_real.py")]).returncode)
