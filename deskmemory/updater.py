"""Stage a checked GitHub release. Only install on explicit restart or normal tray exit."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import weakref
import zipfile
from pathlib import Path

from . import __version__, busy

CHUNK = 256 * 1024
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """The folder with DeskMemory.exe and _internal\\ (the packaged app)."""
    return Path(sys.executable).resolve().parent


def _local_drive(path: Path) -> bool:
    try:
        if sys.platform == "darwin":
            from Foundation import NSURL, NSURLVolumeIsLocalKey
            url = NSURL.fileURLWithPath_(str(path))
            values, _ = url.resourceValuesForKeys_error_([NSURLVolumeIsLocalKey], None)
            return bool(values and values.get(NSURLVolumeIsLocalKey))
        import ctypes
        return (len(path.drive) == 2 and path.drive.endswith(":") and
                ctypes.WinDLL("kernel32").GetDriveTypeW(path.anchor) == 3)  # DRIVE_FIXED
    except Exception:  # An unknown volume must stay on the manual path.
        return False


def _can_stage_beside(target: Path) -> bool:
    """Never create scratch directories at a drive root or beside an arbitrary portable copy."""
    parent = target.parent
    if parent == parent.parent or not _local_drive(parent):
        return False
    if sys.platform == "win32":
        marker = parent / "DeskMemory.setup"
        return target.name.lower() == "program" and marker.is_file() and not marker.is_symlink()
    info = parent.stat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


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


def mac_bundle() -> Path | None:
    exe = Path(sys.executable).resolve()
    if exe.parts[-3:] != ("Contents", "MacOS", "DeskMemory"):
        return None
    return exe.parents[2]


def mac_team(app: Path) -> str:
    """Ad-hoc developer previews never qualify as a publisher identity."""
    import re
    result = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=4", str(app)],
                            capture_output=True, text=True, timeout=15, check=True)
    team = re.search(r"^TeamIdentifier=([A-Z0-9]{10})$", result.stderr, re.M)
    return team[1] if team else ""


def verify_mac(app: Path, team: str) -> None:
    if not team or not (app / "Contents/MacOS/DeskMemory").is_file():
        raise RuntimeError("Missing signed app")
    req = ('anchor apple generic and identifier "com.mydeskmemory.deskmemory" '
           'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists '
           f'and certificate leaf[subject.OU] = "{team}"')
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + req, str(app)],
                   check=True, timeout=90)
    subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)],
                   check=True, timeout=90)


# How Windows starts the script below: CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP, never DETACHED_PROCESS (0x8).
# PowerShell needs a console, a hidden one will do. Without any it ends at once and reports nothing. That is what
# happened in 0.3.2 to 1.0.7: "Install and restart" closed the app, and no version came back.
APPLY_FLAGS = 0x08000200
# Pass file names as arguments, never interpolate user paths into executable code.
APPLY_PS1 = r'''
param([string]$old, [string]$new, [string]$restart, [int]$parentId, [string]$temporary)
$ErrorActionPreference = "Stop"
$bak = "$old.previous-$parentId"
$deadline = (Get-Date).AddSeconds(90)
while ((Get-Process -Id $parentId -ErrorAction SilentlyContinue) -or
       (Get-Process -Name DeskMemory -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $old "DeskMemory.exe") })) {
    if ((Get-Date) -gt $deadline) { exit 1 }
    Start-Sleep -Milliseconds 500
}
if (Test-Path -LiteralPath $bak) { exit 1 }
try {
    Move-Item -LiteralPath $old -Destination $bak
    Move-Item -LiteralPath $new -Destination $old
    # An update may sit staged for days. Its files can disappear before a quiet exit.
    # Match the required payload in packaging/build_manifest.py before discarding the backup.
    foreach ($name in "DeskMemory.exe", "deskmemory-cli.exe", "_internal\deskmemory\web\index.html") {
        $file = Get-Item -LiteralPath (Join-Path $old $name)
        if ($file.PSIsContainer -or $file.Length -eq 0) { throw "Incomplete Windows update" }
    }
    if ($restart -eq "yes") { Start-Process (Join-Path $old "DeskMemory.exe") }
} catch {
    if (Test-Path -LiteralPath $bak) {
        if (Test-Path -LiteralPath $old) { Move-Item -LiteralPath $old -Destination $new }
        Move-Item -LiteralPath $bak -Destination $old
    }
    if ($restart -eq "yes") { Start-Process (Join-Path $old "DeskMemory.exe") }
    exit 1
}
Remove-Item -LiteralPath $bak -Recurse -Force -ErrorAction SilentlyContinue
if ($temporary -eq "yes") {
    try { [IO.Directory]::Delete([IO.Path]::GetDirectoryName($new)) } catch {}
}
'''

APPLY_MAC = r'''
old=$1; new=$2; restart=$3; parent=$4
bak="$old.previous-$parent"
n=0
while kill -0 "$parent" 2>/dev/null; do
  n=$((n+1))
  [ "$n" -lt 90 ] || exit 1
  sleep 1
done
[ ! -e "$bak" ] && /bin/mv "$old" "$bak" || exit 1
if ! /bin/mv "$new" "$old"; then
  /bin/mv "$bak" "$old" || exit 1
  [ "$restart" = yes ] && /usr/bin/open "$old"
  exit 1
fi
if [ "$restart" = yes ] && ! /usr/bin/open "$old"; then
  /bin/mv "$old" "$new" && /bin/mv "$bak" "$old" && /usr/bin/open "$old"
  exit 1
fi
/bin/rm -rf "$bak"
if [ "$5" = yes ]; then /bin/rmdir "$(dirname "$new")" 2>/dev/null || :; fi
'''



class Updater:
    """One update at a time; the page polls `state` for the progress bar."""

    def __init__(self, data_dir: Path):
        # The apply helper runs outside the live program directory.
        self.data_dir = Path(data_dir).absolute()
        self.lock = threading.Lock()
        self.state = {"phase": "idle", "done": 0, "total": 0, "version": "", "error": ""}
        self.staged: Path | None = None
        self._cleanup: weakref.finalize | None = None
        self.preview = False
        self.discard = threading.Event()

    def _remove_stage(self, path: Path | None = None) -> None:
        if self._cleanup:
            self._cleanup()
            self._cleanup = None
        elif path is not None:
            shutil.rmtree(path, ignore_errors=True)
        self.staged = None

    def leave_beta(self):
        from .changelog import is_beta
        with self.lock:
            if not is_beta(self.state["version"]) or self.state["phase"] == "installing":
                return
            self.discard.set()
            if self.state["phase"] == "ready" and self.staged:
                self._remove_stage(self.staged)
            if self.state["phase"] not in ("downloading", "checking"):
                self.state.update(phase="idle", version="", waiting="", error="")

    def _set(self, **kw) -> None:
        with self.lock:
            self.state.update(kw)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)

    def can_self_update(self) -> bool:
        return not self.block_reason()

    def block_reason(self) -> str:
        return self._installation()[0]

    def _installation(self) -> tuple[str, Path | None]:
        """Return a UI reason, or a trusted staging parent if the data disk differs."""
        from .packaged import is_packaged
        if is_packaged():
            return "store", None
        if not frozen() or sys.platform not in ("win32", "darwin"):
            return "layout", None
        try:
            target = mac_bundle() if sys.platform == "darwin" else install_dir()
            if not target or not target.is_dir():
                return "layout", None
            if sys.platform == "win32" and (
                Path(sys.executable).name.lower() != "deskmemory.exe" or
                target.name.lower() not in ("program", "deskmemory") or not (target / "_internal").is_dir()
            ):
                return "layout", None
            data = self.data_dir.resolve()
            if target == data or target in data.parents or data in target.parents:
                return "data", None
            if not os.access(target.parent, os.W_OK):
                return "permission", None
            if sys.platform == "darwin":
                if not hasattr(self, "_team"):
                    try:
                        self._team = mac_team(target)
                    except (OSError, subprocess.SubprocessError):
                        return "signature", None
                if not self._team:
                    return "signature", None
            volume = target.stat().st_dev
            if volume != target.parent.stat().st_dev:
                return "volume", None
            if volume != data.stat().st_dev:
                if not _can_stage_beside(target):
                    return "volume", None
                return "", target.parent
            return "", None
        except (OSError, RuntimeError):
            return "permission", None

    def start(self, info: dict, preview: bool = False) -> dict:
        """Only stage. Neither a completed download nor closing the UI restarts the app."""
        mac = sys.platform == "darwin"
        version = str(info.get("latest") or "")
        url = info.get("dmg_url" if mac else "zip_url")
        with self.lock:
            if self.state["phase"] in ("downloading", "checking", "installing", "ready"):
                return dict(self.state)
            if not preview and not (url and info.get("sums_url") and
                                    re.fullmatch(r"\d+(?:\.\d+){1,3}(?:[-.]?(?:beta|b|rc)\.?\d+)?", version)):
                self.state.update(phase="error", error="no-asset")
                return dict(self.state)
            self.discard.clear()
            self.preview = preview
            self.state.update(phase="downloading", done=0, total=int(info.get("zip_size") or 0),
                              version=version, error="", waiting="")
        target = self._fake if preview else self._run
        threading.Thread(target=target, args=(info,), name="update", daemon=True).start()
        return self.snapshot()

    def _fake(self, info: dict) -> None:
        total = 68 * 1024 * 1024
        self._set(total=total)
        for k in range(1, 41):
            time.sleep(0.1)
            self._set(done=total * k // 40)
        self._set(phase="checking")
        time.sleep(0.8)
        self._set(phase="ready")

    def _stage_mac(self, dmg: Path, folder: Path) -> Path:
        mount = folder / "volume"
        mount.mkdir()
        run = subprocess.run
        run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
             "-mountpoint", str(mount), str(dmg)], check=True, timeout=90)
        app = folder / "DeskMemory.app"
        try:
            source = mount / app.name
            if source.is_symlink() or not source.is_dir():
                raise RuntimeError("missing app in DMG")
            run(["/usr/bin/ditto", str(source), str(app)], check=True, timeout=180)
        finally:
            run(["/usr/bin/hdiutil", "detach", str(mount)], check=True, timeout=60)
        verify_mac(app, self._team)
        if self._cleanup and mount.exists():
            mount.rmdir()
        return app

    def _run(self, info: dict) -> None:
        from . import jobs
        folder = None
        try:
            reason, parent = self._installation() if frozen() else ("", None)
            if reason:
                raise RuntimeError(reason)
            if parent:
                # The swap must be a rename on one disk. Own only our new private
                # directory, never the install parent or a predictable sibling.
                folder = Path(tempfile.mkdtemp(prefix=".deskmemory-update-", dir=parent))
                self._cleanup = weakref.finalize(self, shutil.rmtree, folder, ignore_errors=True)
            else:
                folder = self.data_dir / "update" / info["latest"]
                if folder.exists():
                    shutil.rmtree(folder)
            jobs.need_room(folder, 3 * int(info.get("zip_size") or 150 * 1024 * 1024))
            folder.mkdir(parents=True, exist_ok=True)
            mac = sys.platform == "darwin"
            url = info["dmg_url" if mac else "zip_url"]
            name = url.rsplit("/", 1)[-1]
            if not re.fullmatch(r"DeskMemory-[a-zA-Z0-9._-]+\.(zip|dmg)", name):
                raise RuntimeError("bad asset name")
            zpath = folder / name
            from .changelog import REPO_URL
            base = f"{REPO_URL}/releases/download/v{info['latest']}/"
            if (url != base + name or not name.startswith(f"DeskMemory-{info['latest']}-")
                    or info["sums_url"] not in (base + "SHA256SUMS.txt", url + ".sha256")):
                raise RuntimeError("unexpected release source")
            _check_url(info["sums_url"])
            _check_url(url)
            with urllib.request.urlopen(self._req(info["sums_url"]), timeout=30) as response:
                sums = response.read(1024 * 1024).decode("utf-8", "replace")
            want = expected_sum(sums, name)
            if not want:
                raise RuntimeError("missing checksum")
            with urllib.request.urlopen(self._req(url), timeout=60) as r, open(zpath, "wb") as out:
                self._set(total=int(r.headers.get("Content-Length") or 0) or self.snapshot()["total"])
                done = 0
                while True:
                    if self.discard.is_set():
                        raise InterruptedError()
                    block = r.read(CHUNK)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    self._set(done=done)
            self._set(phase="checking")
            if sha256_of(zpath) != want:
                raise RuntimeError("checksum")
            if mac:
                app = self._stage_mac(zpath, folder)
            else:
                with zipfile.ZipFile(zpath) as z:
                    for m in z.namelist():
                        if m.startswith(("/", "\\")) or ".." in m.replace("\\", "/").split("/") or ":" in m:
                            raise RuntimeError("bad zip")
                    z.extractall(folder)
                app = folder / "DeskMemory"
                if not (app / "DeskMemory.exe").is_file():
                    raise RuntimeError("incomplete Windows update")
            zpath.unlink()
            with self.lock:
                if self.discard.is_set():
                    raise InterruptedError()
                self.staged = app
                self.state.update(phase="ready")
        except Exception as e:
            self._remove_stage(folder)
            with self.lock:
                if self.discard.is_set():
                    self.state.update(phase="idle", version="", waiting="", error="")
                else:
                    self.state.update(phase="error", error="disk_full" if isinstance(e, jobs.DiskFull) else str(e)[:200])

    @staticmethod
    def _req(url: str):
        return urllib.request.Request(url, headers={"User-Agent": f"DeskMemory/{__version__}",
                                                    "Accept": "application/octet-stream"})

    @staticmethod
    def _ended(helper) -> bool:
        """The script waits for this app to close. If it is gone before that, nothing would open the app again."""
        try:
            helper.wait(1.5)
            return True
        except subprocess.TimeoutExpired:
            return False

    def install(self, quit_app, *, restart=True) -> dict:
        """A normal tray exit swaps in the new version without reopening the app."""
        with self.lock:
            if self.state["phase"] != "ready" or (not self.preview and not self.staged):
                return dict(self.state)
            self.state.update(phase="installing", waiting="")
        if self.preview:
            return self.snapshot()
        try:
            mac = sys.platform == "darwin"
            old = mac_bundle() if mac else install_dir()
            if not old or not self.can_self_update() or not self.staged.is_dir():
                raise RuntimeError("not an updatable installation")
            if old.stat().st_dev != self.staged.stat().st_dev or old in self.staged.parents:
                raise RuntimeError("manual update required for this installation")
            args = [str(old), str(self.staged), "yes" if restart else "no", str(os.getpid())]
            if self._cleanup:
                args.append("yes")
            if mac:
                subprocess.Popen(["/bin/sh", "-c", APPLY_MAC, "DeskMemory", *args],
                                 start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                script = self.data_dir / "update" / "apply.ps1"
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_text(APPLY_PS1, encoding="utf-8-sig")
                with busy.quiet.lifted():
                    helper = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                               "-File", str(script), *args], creationflags=APPLY_FLAGS, close_fds=True,
                                              cwd=script.parent)
                if restart and self._ended(helper):       # a blocked script, for example: stay open and say so
                    raise RuntimeError("the update helper ended early")
            if self._cleanup:
                self._cleanup.detach()  # the child now owns the stage, even when the tray exits
                self._cleanup = None
        except Exception as e:
            self._remove_stage()
            self._set(phase="error", error=str(e)[:200])
            return self.snapshot()
        if restart:
            threading.Timer(1.0, quit_app).start()
        return self.snapshot()
