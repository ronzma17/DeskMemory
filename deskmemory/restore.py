"""Restore from Settings (12-09): bring back a backup on a computer that already has a memory.

The running app has its database open, so a restore never writes into the live folder:

  1. prepare: the backup is unpacked into  <data folder>.restore  (a new, empty folder),
     with this PC's sign-in and app lock copied in, and a READY file written last.
  2. restart: DeskMemory quits and starts again (relaunch()).
  3. swap, at the very start of the next run (apply_pending(), before anything opens the
     database): the current folder is renamed  <data folder>.before-restore-<date>  (kept,
     nothing is deleted), and the restored one takes its place. (12-25: in the Store version
     that place can be a new one: config.restored_data_dir.)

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
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path

from . import accounts, busy, connect, consent, outside
from .config import make_parent, restored_data_dir, unread

READY = "RESTORE_READY"
DONE = "restored.json"
# this PC's own things, copied into the restored folder: still signed in, same app lock
KEEP_HERE = ("ai_relay_token.dpapi", "ai_key.dpapi", "google_refresh.dpapi", "applock.json", consent.FILE,
             *(accounts.FILE.format(x) for x in outside.ACCOUNTS), connect.FILE)


def pending_dir(data_dir: Path) -> Path:
    return Path(str(restored_data_dir(Path(data_dir))) + ".restore")


def start_fresh(data_dir: Path) -> Path:
    target = pending_dir(data_dir)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    make_parent(target)
    return target


def _keep_local_state(data_dir: Path, target: Path) -> None:
    for name in KEEP_HERE:
        src = Path(data_dir) / name
        if src.exists():
            shutil.copy2(src, target / name)
        else:
            (target / name).unlink(missing_ok=True)


def finish_prepare(data_dir: Path, target: Path, info: dict) -> None:
    """Copy this PC's sign-in / lock files in, then mark the folder ready (last, so a crash
    half-way leaves nothing that would be swapped in)."""
    _keep_local_state(data_dir, target)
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
    from .instance import AlreadyRunning, restore_access

    data_dir = Path(data_dir)
    if not (pending_dir(data_dir) / READY).is_file():
        return None
    new = restored_data_dir(data_dir)
    try:
        with restore_access(data_dir), restore_access(new) if new != data_dir else nullcontext():
            # Re-read READY under the lock. A concurrent launch may have finished
            # the swap, or the running app may have cancelled it.
            return _apply_locked(data_dir)
    except AlreadyRunning:
        return None    # keep READY for the next real restart


def _apply_locked(data_dir: Path) -> str | None:
    info = is_ready(data_dir)
    if info is None:
        return None
    target, new = pending_dir(data_dir), restored_data_dir(data_dir)
    old = Path(f"{new}.before-restore-{datetime.now():%Y%m%d-%H%M%S}")
    try:
        if new != data_dir and new.exists():         # files without a memory (default_data_dir)
            os.replace(new, f"{old}-other")
        if data_dir.exists():
            # A takeover/logout may have removed credentials after preparation.
            _keep_local_state(data_dir, target)
            os.replace(data_dir, old)
            if new != data_dir:                      # it comes from AppData: see make_parent
                shutil.rmtree(old / "opened", ignore_errors=True)    # cleared at every start anyway
                for p in (old, *old.iterdir()):
                    unread(p)
        os.replace(target, new)
    except OSError as e:
        if not data_dir.exists() and old.exists():   # put it back: never leave no memory at all
            os.replace(old, new)
        return f"[restore] couldn't swap the folders yet ({e}); trying again next start"
    (new / READY).unlink(missing_ok=True)
    (new / DONE).write_text(json.dumps({**info, "old": str(old) if old.exists() else ""}),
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


WAIT_ENV = "DESKMEMORY_WAIT_PID"


def relaunch() -> None:
    """Start DeskMemory again; the new one waits for THIS process to exit (wait_for_previous)
    before it touches the data folder. The caller quits right after.

    12-10: it used to go through a hidden PowerShell started with DETACHED_PROCESS. PowerShell
    needs a console, so it never ran: the app closed and didn't come back. Now the app itself
    is started (pythonw / DeskMemory.exe need no console), and it breaks away from the
    terminal's job when Windows allows it, so closing that terminal doesn't take it along."""
    if sys.platform not in ("win32", "darwin"):
        return
    cmd, cwd = launch_command()
    env = {**os.environ, WAIT_ENV: str(os.getpid())}
    if sys.platform == "darwin":
        subprocess.Popen(cmd, cwd=cwd, env=env, start_new_session=True, close_fds=True)
        return
    base = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # 12-25: not in the Store version. Uninstalling closes what runs in the package's own job; an app
    # that left it went on running (and recording) until the next restart of Windows.
    from .packaged import is_packaged
    away = 0 if is_packaged() else getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    for flags in (base | away, base):
        try:
            with busy.quiet.lifted():
                subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=flags, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError as e:          # breakaway not allowed by this job: start it without
            print(f"[restore] relaunch with flags {flags:#x} failed: {e}")


def wait_for_previous(timeout_s: float = 40) -> None:
    """Started by relaunch(): wait until the DeskMemory that started us has exited, so its
    database and tray lock are free before the restore is swapped in."""
    pid = os.environ.pop(WAIT_ENV, "")
    if sys.platform not in ("darwin", "win32") or not pid.isdigit() or int(pid) <= 0:
        return
    import psutil
    try:
        psutil.Process(int(pid)).wait(timeout=timeout_s)
    except psutil.NoSuchProcess:
        pass
    except (psutil.TimeoutExpired, psutil.AccessDenied):
        raise SystemExit("Previous DeskMemory process has not confirmed exit") from None
    if sys.platform == "win32":
        time.sleep(0.5)                                   # Windows lets go of its files
