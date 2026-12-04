"""Crash reports (12-03): kept on this PC; sent only when the user says so.

When something breaks (the recorder thread dies, the page's server hits a bug, the
program itself crashes), a small report is written to <data>/crashes/<time>.json:

    where it happened, the exception TYPE, the code locations (file:line function),
    the app version, Windows / Python versions

and the message, REDACTED and cut short. What it never holds: screenshots, the
text read from screens, your settings or keys. Even so the user sees the whole
report before it goes anywhere ("Send" or "Don't send").

Why not just the full traceback text? Exception messages can quote data (an OCR
line that failed to parse, a file name). The frames keep only OUR file names
relative to the package, never your folders.
"""
from __future__ import annotations

import json
import platform
import sys
import threading
import time
import traceback
from pathlib import Path

from . import __version__
from .redact import redact

DIR = "crashes"
KEEP = 20                   # newest reports kept; older ones are deleted
MESSAGE_CHARS = 300


def _frames(tb) -> list[str]:
    out = []
    for f in traceback.extract_tb(tb)[-12:]:
        name = Path(f.filename)
        parts = name.parts
        # our own code: path inside the package; anything else: just the file name
        rel = "/".join(parts[parts.index("deskmemory"):]) if "deskmemory" in parts else name.name
        out.append(f"{rel}:{f.lineno} {f.name}")
    return out


def make_report(exc: BaseException, where: str) -> dict:
    msg = redact(str(exc))[0][:MESSAGE_CHARS]
    home = str(Path.home())
    if home and home in msg:
        msg = msg.replace(home, "~")                  # no user name from paths
    return {"version": __version__, "where": where, "time": time.time(),
            "type": type(exc).__name__, "message": msg, "frames": _frames(exc.__traceback__),
            "os": f"{platform.system()} {platform.release()}", "python": platform.python_version()}


def record(data_dir: Path, exc: BaseException, where: str) -> Path | None:
    """Write one report; never raises (a crash reporter must not crash)."""
    try:
        d = Path(data_dir) / DIR
        d.mkdir(parents=True, exist_ok=True)
        rep = make_report(exc, where)
        path = d / f"{time.strftime('%Y%m%d-%H%M%S')}-{where}.json"
        path.write_text(json.dumps(rep, indent=1), encoding="utf-8")
        for old in sorted(d.glob("*.json"))[:-KEEP]:
            old.unlink(missing_ok=True)
        return path
    except Exception:
        return None


def install(data_dir: Path, where: str) -> None:
    """Catch crashes that nobody else catches, in the main thread and in threads."""
    old_hook, old_thread_hook = sys.excepthook, threading.excepthook

    def hook(t, e, tb):
        if not issubclass(t, KeyboardInterrupt):
            record(data_dir, e.with_traceback(tb), where)
        old_hook(t, e, tb)

    def thread_hook(args):
        if args.exc_type is not SystemExit:
            record(data_dir, args.exc_value, f"{where}-thread")
        old_thread_hook(args)
    sys.excepthook, threading.excepthook = hook, thread_hook


def pending(data_dir: Path) -> list[dict]:
    d = Path(data_dir) / DIR
    out = []
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            out.append({"id": p.stem, **json.loads(p.read_text(encoding="utf-8"))})
        except (OSError, ValueError):
            p.unlink(missing_ok=True)
    return out


def remove(data_dir: Path, ids: list[str]) -> None:
    d = Path(data_dir) / DIR
    for i in ids:
        p = d / f"{Path(str(i)).name}.json"       # a bare name only: no ../ tricks
        p.unlink(missing_ok=True)
