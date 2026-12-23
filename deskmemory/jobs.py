"""Heavy work on your data, one at a time, and only with enough free disk for it (12-11).

Clean-up, Delete, the local and folder backups and packing the cloud copy each read or rewrite
every screenshot: two at once could pack a file that is being deleted, or both fill the disk.
The automatic ones wait their turn; one you start gets "X is still running, try again after".
"""
from __future__ import annotations

import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

_lock = threading.RLock()        # re-entrant: the weekly upkeep cleans up, then backs up
_what: list[str] = []

SPARE = 1 << 30                  # always leave 1 GB for Windows and the next screenshots


class Busy(Exception):
    def __init__(self, what: str):
        super().__init__(f"{what} is still running")
        self.what = what


class DiskFull(OSError):
    """Not enough free space to start (nothing was written)."""
    def __init__(self, need: int, free: int):
        super().__init__(f"not enough free disk space: needs {need / 1e9:.1f} GB, {free / 1e9:.1f} GB free")
        self.need, self.free = need, free


SETTLE = 3 * 86400       # 12-11: what we noticed about the PC waits until 3 days after the first screenshot


def settled_at(store) -> float:
    """When this memory is 3 days old (the first screenshot + SETTLE); a fresh one: 3 days from now."""
    import time
    try:
        first = store.conn.execute("SELECT MIN(ts) FROM captures").fetchone()[0]
    except Exception:
        first = None
    return (first or time.time()) + SETTLE


def running() -> str:
    """The heavy job running now ("" = none): "clean" | "delete" | "upkeep" | "backup" | "pack"."""
    w = list(_what)
    return w[0] if w else ""


@contextmanager
def heavy(what: str, wait: bool = True):
    """Run a heavy job. wait=False: raise Busy at once if another one is running."""
    # Nothing running, but the lock is taken: a small step (below), over in a second or two.
    if not (_lock.acquire() if wait else _lock.acquire(timeout=0 if _what else 10)):
        raise Busy(running() or what)
    _what.append(what)
    try:
        yield
    finally:
        _what.pop()
        _lock.release()


@contextmanager
def step():
    """One small piece of background work, such as one picture. It never runs next to a heavy job and
    doesn't count as one, so nobody is told to try again later. Yields False: not now."""
    got = not _what and _lock.acquire(blocking=False)
    try:
        yield got
    finally:
        if got:
            _lock.release()


def free_bytes(path) -> int | None:
    """Free space on the drive holding path (or its nearest existing folder); None = can't tell."""
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def need_room(path, nbytes: int, spare: int = SPARE) -> None:
    """Raise DiskFull before writing nbytes next to path if that would leave less than spare."""
    free = free_bytes(path)
    if free is not None and free < nbytes + spare:
        raise DiskFull(nbytes + spare, free)


def notice(store, kind: str, args: list, gap: float, now: float | None = None, after: float = 0) -> bool:
    """One note in the speaker (the bell), at most once per gap seconds per kind and never
    while the last one of that kind is still unread. True if it was added.
    after: not shown before this time (12-11: a new user hears about the PC's set-up from day 3)."""
    import json
    import secrets
    import time
    now = now or time.time()
    try:
        items = json.loads(store.get_meta("notices") or "[]")
    except ValueError:
        items = []
    for x in items:
        if isinstance(x, dict) and x.get("kind") == kind and (not x.get("read") or now - float(x.get("ts", 0)) < gap):
            return False
    x = {"id": secrets.token_hex(4), "kind": kind, "args": list(args), "ts": max(now, after), "read": False}
    if after > now:
        x["after"] = after
    items.append(x)
    store.set_meta("notices", json.dumps(items[-50:]))
    return True
