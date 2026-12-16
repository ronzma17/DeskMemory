"""One-click update (12-08): download the new version with a progress bar, check it, swap
the program folder, start again. For copies downloaded from GitHub (the .zip); the
Microsoft Store updates its copy by itself, and a copy run from source uses `git pull`.

How the swap works (a running program can't overwrite its own files on Windows):
  1. download   DeskMemory-<v>-windows-x64.zip and SHA256SUMS.txt from the GitHub Release,
                in pieces, so the page can show "23 / 68 MB"
  2. check      the zip's SHA-256 must match the line in SHA256SUMS.txt (a broken or swapped
                download is never installed)
  3. unpack     into <data>\\update\\<version>\\DeskMemory
  4. install    write a small PowerShell script, start it on its own, and quit. The script
                waits for every DeskMemory.exe to end, renames the old folder to *.old,
                moves the new one in, starts DeskMemory.exe, and deletes *.old. If the move
                fails (a file still in use), it puts the old folder back and starts that.
Your data is not in the program folder (it's in %LOCALAPPDATA%\\DeskMemory), so it stays.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from . import __version__

CHUNK = 256 * 1024
READY_PAUSE = 2.5     # seconds between "Downloaded" and closing, so an open page can show it
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """The folder with DeskMemory.exe and _internal\\ (the packaged app)."""
    return Path(sys.executable).resolve().parent


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def expected_sum(sums_text: str, name: str) -> str | None:
    """The hash for `name` in a SHA256SUMS.txt ("<hash>  <name>" per line)."""
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name:
            return parts[0].lower()
    return None


def _check_url(url: str) -> None:
    host = urllib.request.urlparse(url).hostname or ""
    if not url.startswith("https://") or not any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS):
        raise RuntimeError(f"refusing to download from {host or url}")


APPLY_PS1 = r'''
$ErrorActionPreference = "Stop"
$old = "{old}"; $new = "{new}"; $bak = "{old}.old"
# wait for DeskMemory to close (tray + window), at most a minute
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Process -Name DeskMemory -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {{ Start-Sleep -Milliseconds 500 }}
Start-Sleep -Seconds 1
try {{
    if (Test-Path $bak) {{ Remove-Item $bak -Recurse -Force }}
    Move-Item $old $bak
    Move-Item $new $old
    Start-Process (Join-Path $old "DeskMemory.exe")
    Start-Sleep -Seconds 3
    Remove-Item $bak -Recurse -Force -ErrorAction SilentlyContinue
}} catch {{
    # something was still in use: put the old version back and start it
    if (-not (Test-Path $old) -and (Test-Path $bak)) {{ Move-Item $bak $old }}
    Start-Process (Join-Path $old "DeskMemory.exe")
}}
'''


class Updater:
    """One update at a time; the page polls `state` for the progress bar."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.lock = threading.Lock()
        self.state = {"phase": "idle", "done": 0, "total": 0, "version": "", "error": ""}
        self.staged: Path | None = None
        self.preview = False
        self.on_ready = None        # 12-08: install by itself once the download is checked

    def _set(self, **kw) -> None:
        with self.lock:
            self.state.update(kw)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)

    def can_self_update(self) -> bool:
        return sys.platform != "darwin" and frozen()

    # ---- 1-3: download, check, unpack (in a thread) -------------------------------------------
    def start(self, info: dict, preview: bool = False, on_ready=None) -> dict:
        """on_ready: called when the download is checked and unpacked. The app passes
        "install now", so the update finishes even if the window was closed meanwhile:
        everything here runs in the tray, not in the page."""
        if sys.platform == "darwin" and not preview:
            self._set(phase="error", error="no-asset")
            return self.snapshot()
        self.on_ready = on_ready
        if self.snapshot()["phase"] in ("downloading", "checking", "installing"):
            return self.snapshot()
        self.preview = preview
        version = str(info.get("latest") or "")
        if not preview and not (info.get("zip_url") and info.get("sums_url")):
            self._set(phase="error", error="no-asset", version=version)
            return self.snapshot()
        self._set(phase="downloading", done=0, total=int(info.get("zip_size") or 0), version=version, error="")
        target = self._fake if preview else self._run
        threading.Thread(target=target, args=(info,), name="update", daemon=True).start()
        return self.snapshot()

    def _fake(self, info: dict) -> None:
        """`deskmemory preview update`: walk the progress bar without downloading anything."""
        total = 68 * 1024 * 1024
        self._set(total=total)
        for k in range(1, 41):
            time.sleep(0.1)
            self._set(done=total * k // 40)
        self._set(phase="checking")
        time.sleep(0.8)
        self._ready()

    def _run(self, info: dict) -> None:
        folder = self.data_dir / "update" / str(info.get("latest") or "x")
        try:
            if folder.exists():
                shutil.rmtree(folder, ignore_errors=True)
            from . import jobs
            # 12-11: the zip and what's in it, side by side for a moment; say so before downloading
            jobs.need_room(folder, 3 * int(info.get("zip_size") or 150 * 1024 * 1024))
            folder.mkdir(parents=True, exist_ok=True)
            name = info["zip_url"].rsplit("/", 1)[-1]
            zpath = folder / name
            _check_url(info["sums_url"])
            sums = urllib.request.urlopen(self._req(info["sums_url"]), timeout=30).read().decode("utf-8", "replace")
            want = expected_sum(sums, name)
            if not want:
                raise RuntimeError("no checksum for this download")
            _check_url(info["zip_url"])
            with urllib.request.urlopen(self._req(info["zip_url"]), timeout=60) as r, open(zpath, "wb") as out:
                total = int(r.headers.get("Content-Length") or 0) or self.snapshot()["total"]
                self._set(total=total)
                done = 0
                while True:
                    block = r.read(CHUNK)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    self._set(done=done)
            self._set(phase="checking")
            if sha256_of(zpath) != want:
                zpath.unlink(missing_ok=True)
                raise RuntimeError("checksum")
            with zipfile.ZipFile(zpath) as z:
                for m in z.namelist():                       # no "..\" tricks in the zip
                    if m.startswith(("/", "\\")) or ".." in Path(m).parts:
                        raise RuntimeError("bad zip")
                z.extractall(folder)
            zpath.unlink(missing_ok=True)
            app = next((p.parent for p in folder.rglob("DeskMemory.exe")), None)
            if not app:
                raise RuntimeError("DeskMemory.exe missing in the download")
            self.staged = app
            self._ready()
        except Exception as e:
            from . import jobs
            shutil.rmtree(folder, ignore_errors=True)       # no half download left taking space
            self._set(phase="error", error="disk_full" if isinstance(e, jobs.DiskFull) else str(e)[:200])

    def _ready(self) -> None:
        self._set(phase="ready")
        if self.on_ready:
            time.sleep(READY_PAUSE)
            self.on_ready()

    @staticmethod
    def _req(url: str):
        return urllib.request.Request(url, headers={"User-Agent": f"DeskMemory/{__version__}",
                                                    "Accept": "application/octet-stream"})

    # ---- 4: swap the folders after we quit ---------------------------------------------------
    def install(self, quit_app) -> dict:
        """Start the swap script, then quit DeskMemory (quit_app). Preview: just say so."""
        if sys.platform == "darwin" or self.snapshot()["phase"] != "ready":
            return self.snapshot()
        self._set(phase="installing")
        if self.preview:
            return self.snapshot()
        script = self.data_dir / "update" / "apply.ps1"
        script.write_text(APPLY_PS1.format(old=install_dir(), new=self.staged), encoding="utf-8-sig")
        flags = 0x00000008 | 0x00000200 | 0x08000000      # DETACHED | NEW_PROCESS_GROUP | NO_WINDOW
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                         creationflags=flags if os.name == "nt" else 0, close_fds=True)
        threading.Timer(1.0, quit_app).start()             # let the page get its answer first
        return self.snapshot()
