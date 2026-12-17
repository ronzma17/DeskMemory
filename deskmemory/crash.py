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

import hashlib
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
        # the LAST folder called deskmemory is the package (the repo folder has that name too)
        at = len(parts) - 1 - parts[::-1].index("deskmemory") if "deskmemory" in parts else -1
        rel = "/".join(parts[at:]) if at >= 0 else name.name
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


def record(data_dir: Path, exc: BaseException, where: str, fatal: bool = False) -> Path | None:
    """Write one report; never raises (a crash reporter must not crash).

    fatal = DeskMemory could not go on and closed. Only those are ever shown to the
    user (12-04): a hiccup it recovered from (a dropped connection, one recorder
    restart) is kept on this PC for us, but never interrupts anyone."""
    try:
        d = Path(data_dir) / DIR
        d.mkdir(parents=True, exist_ok=True)
        from . import diagnostics
        module = where if where in {"web", "recorder", "database", "settings"} else "app"
        queued = diagnostics.record(data_dir, module, exc, code="fatal" if fatal else None)
        rep = make_report(exc, where)
        if queued:
            rep["auto_counted"] = True
        rep["fatal"] = bool(fatal)
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}-{where}"
        path, n = d / f"{stem}.json", 1
        while path.exists():                       # two in the same second: keep both
            n += 1
            path = d / f"{stem}-{n}.json"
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
            record(data_dir, e.with_traceback(tb), where, fatal=True)   # the program ends here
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


# ---- ask once ----------------------------------------------------------------------------
# The window asks "send these reports?" ONCE per kind of problem. Closing the window
# without answering, or the same bug happening again, must not bring the question back
# every time DeskMemory opens. A kind = same error type + message + code location.
ASKED = "asked.txt"          # not *.json, so pending() doesn't read it as a report


def signature(rep: dict) -> str:
    raw = "|".join([rep.get("type", ""), rep.get("message", ""), *rep.get("frames", [])])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _asked(data_dir: Path) -> set[str]:
    p = Path(data_dir) / DIR / ASKED
    try:
        return set(p.read_text(encoding="utf-8").split())
    except OSError:
        return set()


def to_ask(data_dir: Path) -> list[dict]:
    """FATAL reports of a kind we have not asked about yet."""
    asked = _asked(data_dir)
    return [r for r in pending(data_dir) if r.get("fatal") and not r.get("auto_counted") and signature(r) not in asked]


def relay_post(data_dir: Path, path: str, body: dict | None) -> dict:
    """POST (or GET with body None) to our server, signed in or not. A refusal comes back
    as {"error": the server's words, "need": what else it wants, "status": code}."""
    import urllib.error
    import urllib.request

    from . import ask
    from .config import DEFAULT_RELAY
    from .privacy import load_settings
    s = load_settings(data_dir)
    url = (s.ai_relay_url or DEFAULT_RELAY).rstrip("/") + path
    token = ask.load_ai_key(data_dir, ask.RELAY_TOKEN_FILE) if s.ai_provider == "relay" else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read() or b"{}")
        except ValueError:
            said = {}
        detail = said.get("detail") if isinstance(said.get("detail"), str) else ""
        out = {"error": detail or said.get("error") or f"server said {e.code}", "need": said.get("need", ""),
               "status": e.code}
        if isinstance(said.get("active"), dict):          # 12-09: "in use on <computer>"
            out["active"] = said["active"]
        return out
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return {"error": f"couldn't reach the server ({e})"}


def send(data_dir: Path, ids: list[str], post=None) -> dict:
    """Send these reports (the user said yes), then delete them from this PC."""
    post = post or (lambda path, body: relay_post(data_dir, path, body))
    sent = 0
    for rep in pending(data_dir):
        if rep["id"] in ids:
            r = post("/v1/report", {"kind": "crash", **{k: v for k, v in rep.items() if k != "id"}})
            if r.get("error"):
                return {"error": r["error"], "sent": sent}
            remove(data_dir, [rep["id"]])
            sent += 1
    return {"sent": sent}


def mark_asked(data_dir: Path, ids: list[str]) -> None:
    sigs = {signature(r) for r in pending(data_dir) if r["id"] in set(ids)}
    if not sigs:
        return
    p = Path(data_dir) / DIR / ASKED
    keep = sorted(_asked(data_dir) | sigs)[-500:]
    p.write_text("\n".join(keep), encoding="utf-8")


def remove(data_dir: Path, ids: list[str]) -> None:
    d = Path(data_dir) / DIR
    for i in ids:
        p = d / f"{Path(str(i)).name}.json"       # a bare name only: no ../ tricks
        p.unlink(missing_ok=True)
