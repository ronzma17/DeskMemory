"""Restore from Settings (12-09): bring back a backup on a computer that already has a memory.

The running app has its database open, so a restore never writes into the live folder:

  1. prepare: the backup is unpacked into  <data folder>.restore  (a new, empty folder),
     with this PC's sign-in and app lock copied in, and a READY file written last.
  2. restart: DeskMemory quits and starts again (relaunch()).
  3. swap, at the very start of the next run (apply_pending(), before anything opens the
     database): the current folder is renamed  <data folder>.before-restore-<date>  (kept,
     nothing is deleted), and the restored one takes its place.

Cancel = delete the .restore folder. A swap that fails (a file still in use) changes nothing
and is tried again next start.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

READY = "RESTORE_READY"
DONE = "restored.json"
# this PC's own things, copied into the restored folder: still signed in, same app lock
KEEP_HERE = ("ai_relay_token.dpapi", "ai_key.dpapi", "google_refresh.dpapi", "applock.json")


def pending_dir(data_dir: Path) -> Path:
    return Path(str(Path(data_dir)) + ".restore")


def start_fresh(data_dir: Path) -> Path:
    target = pending_dir(data_dir)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    return target


def finish_prepare(data_dir: Path, target: Path, info: dict) -> None:
    """Copy this PC's sign-in / lock files in, then mark the folder ready (last, so a crash
    half-way leaves nothing that would be swapped in)."""
    for name in KEEP_HERE:
        src = Path(data_dir) / name
        if src.exists():
            shutil.copy2(src, target / name)
    (target / READY).write_text(json.dumps({**info, "prepared": time.time()}), encoding="utf-8")


def cancel(data_dir: Path) -> None:
    shutil.rmtree(pending_dir(data_dir), ignore_errors=True)


def is_ready(data_dir: Path) -> dict | None:
    f = pending_dir(data_dir) / READY
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    except (OSError, ValueError):
        return None


def apply_pending(data_dir: Path) -> str | None:
    """At start-up: swap in a prepared restore. Returns a line for the log, or None."""
    data_dir = Path(data_dir)
    info = is_ready(data_dir)
    if info is None:
        return None
    target = pending_dir(data_dir)
    old = Path(f"{data_dir}.before-restore-{datetime.now():%Y%m%d-%H%M%S}")
    try:
        if data_dir.exists():
            os.replace(data_dir, old)
        os.replace(target, data_dir)
    except OSError as e:
        if not data_dir.exists() and old.exists():   # put it back: never leave no memory at all
            os.replace(old, data_dir)
        return f"[restore] couldn't swap the folders yet ({e}); trying again next start"
    (data_dir / READY).unlink(missing_ok=True)
    (data_dir / DONE).write_text(json.dumps({**info, "old": str(old) if old.exists() else ""}),
                                 encoding="utf-8")
    return f"[restore] restored {info.get('from', '')}; the previous memory is kept in {old}"


def take_done(data_dir: Path) -> dict | None:
    """Once, after the swap: what was restored (for the notice), then forget it."""
    f = Path(data_dir) / DONE
    if not f.exists():
        return None
    try:
        info = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    f.unlink(missing_ok=True)
    return info


def launch_command() -> tuple[list[str], str]:
    """How this DeskMemory is started again: the packaged exe, or pythonw -m deskmemory tray."""
    if getattr(sys, "frozen", False):
        return [sys.executable], str(Path(sys.executable).parent)
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return [str(pythonw if pythonw.exists() else exe), "-m", "deskmemory", "tray"], \
        str(Path(__file__).resolve().parent.parent)


def relaunch() -> None:
    """Start DeskMemory again once THIS process has exited (Windows: a small PowerShell
    waits for our process id, then starts the app). The caller quits right after."""
    if sys.platform != "win32":
        return
    cmd, cwd = launch_command()
    q = lambda x: "'" + str(x).replace("'", "''") + "'"   # noqa: E731 (PowerShell single quotes)
    args = ", ".join(q(a) for a in cmd[1:]) or "''"
    ps = (f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 800; "
          f"Start-Process -FilePath {q(cmd[0])} -WorkingDirectory {q(cwd)}"
          + (f" -ArgumentList @({args})" if len(cmd) > 1 else ""))
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                     creationflags=flags, close_fds=True)
