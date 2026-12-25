"""Crash reports (12-03): kept on this PC; sent only when the user says so.

When something breaks (the recorder thread dies, the page's server hits a bug, the
program itself crashes), a small report is written to <data>/crashes/<time>.json:

    where it happened, the exception TYPE, the code locations (file:line function),
    the app version, Windows / Python versions

and a fixed error category instead of the exception text. What it never holds: screenshots, the
text read from screens, your settings or keys. Even so the user sees the whole
report before it goes anywhere ("Send" or "Don't send").

Why not just the full traceback text? Exception messages can quote data (an OCR
line that failed to parse, a file name). The frames keep only OUR file names
relative to the package, never your folders.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from . import __version__
from .sessionlog import MAX_AGE

DIR = "crashes"
KEEP = 20                   # newest reports kept; older ones are deleted
MAX_REPORT_BYTES = 16 * 1024
_AREAS = {"tray", "tray-thread", "web", "recorder", "settings", "database", "app"}
_REASONS = ("no such column", "no such table", "database is locked", "database is busy",
            "database disk image is malformed", "file is not a database", "disk is full",
            "no space left on device", "permission denied", "access is denied", "winerror 32",
            "winerror 33", "no such file or directory", "connection refused", "timed out",
            "account mismatch", "missing permission", "invalid argument")
_FRAME = re.compile(r"(?:deskmemory/)?[a-zA-Z_][a-zA-Z_0-9]{0,55}\.py:[0-9]{1,6} "
                    r"(?:[a-zA-Z_][a-zA-Z_0-9]{0,55}|<module>|<lambda>)")
_reports = threading.RLock()


def _safe_report(raw: dict) -> dict:
    """Recheck old reports on read as well. Never forward unknown fields."""
    def field(name, pattern, fallback=""):
        value = raw.get(name)
        return value if isinstance(value, str) and re.fullmatch(pattern, value) else fallback

    message = str(raw.get("message", ""))[:4096].lower()
    frames = raw.get("frames")
    stamp = raw.get("time")
    rep = {
        "where": raw.get("where") if str(raw.get("where")) in _AREAS else "app",
        "version": field("version", r"\d{1,5}\.\d{1,5}\.\d{1,5}(?:-[A-Za-z0-9.]{1,30})?"),
        "time": stamp if type(stamp) in (int, float) and 0 <= stamp < 10**11 else 0,
        "type": field("type", r"[a-zA-Z_][a-zA-Z0-9_]{0,59}", "Exception"),
        "message": next((reason for reason in _REASONS if reason in message), "Details withheld"),
        "frames": [f for f in frames[-12:] if isinstance(f, str) and _FRAME.fullmatch(f)]
                  if isinstance(frames, list) else [],
        "os": field("os", r"(?:Windows|Darwin|Linux)(?: [0-9.]{1,24})?", "Other"),
        "python": field("python", r"[0-9.]{1,20}"),
    }
    for key in ("fatal", "auto_counted"):
        if type(raw.get(key)) is bool:
            rep[key] = raw[key]
    return rep


def _frames(tb) -> list[str]:
    out = []
    for f in traceback.extract_tb(tb)[-12:]:
        name = Path(f.filename)
        parts = name.parts
        # our own code: path inside the package; anything else: just the file name
        # the LAST folder called deskmemory is the package (the repo folder has that name too)
        at = len(parts) - 1 - parts[::-1].index("deskmemory") if "deskmemory" in parts else -1
        rel = "/".join(parts[at:]) if at >= 0 and len(parts) - at == 2 else name.name
        out.append(f"{rel}:{f.lineno} {f.name}")
    return out


def make_report(exc: BaseException, where: str) -> dict:
    return _safe_report({"version": __version__, "where": where, "time": time.time(),
                         "type": type(exc).__name__, "message": str(exc), "frames": _frames(exc.__traceback__),
                         "os": f"{platform.system()} {platform.release()}", "python": platform.python_version()})


def _recent(d: Path) -> list[Path]:
    files = []
    cutoff = time.time() - MAX_AGE
    try:
        paths = list(d.glob("*.json"))
    except OSError:
        return []
    for p in paths:
        try:
            stat = p.stat()
            if p.is_symlink() or stat.st_size > MAX_REPORT_BYTES or stat.st_mtime <= cutoff:
                p.unlink(missing_ok=True)
            else:
                files.append((stat.st_mtime_ns, p))
        except OSError:
            continue
    files.sort()
    for _, old in files[:-KEEP]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            continue
    return [p for _, p in files[-KEEP:]]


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
        stem = f"{time.strftime('%Y%m%d-%H%M%S')}-{rep['where']}"
        with _reports:
            path, n = d / f"{stem}.json", 1
            while path.exists():
                n += 1
                path = d / f"{stem}-{n}.json"
            path.write_text(json.dumps(rep, indent=1), encoding="utf-8")
            _recent(d)
            return path
    except Exception:
        return None


def install(data_dir: Path, where: str) -> None:
    """Catch crashes that nobody else catches, in the main thread and in threads."""
    pending(data_dir)  # prune expired reports and minimize legacy messages on upgrade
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
    with _reports:
        for p in _recent(d):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
                safe = _safe_report(raw)
                if safe != raw:
                    stat = p.stat()
                    p.write_text(json.dumps(safe, indent=1), encoding="utf-8")
                    # A format migration must not extend a report's retention.
                    os.utime(p, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                out.append({"id": p.stem, **safe})
            except (OSError, ValueError, RecursionError):
                continue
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
    try:
        # The report endpoint caps the encoded body at 20 KB. Escaping every
        # Chinese character would put a valid 4,000-character message over it.
        data = None if body is None else json.dumps(body, ensure_ascii=path != "/v1/report").encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="GET" if body is None else "POST")
        # A plan change verifies the subscription, gets a quote and may also wait for the payment
        # provider, and so may automatic reload. Never replay a timed-out confirmation.
        with urllib.request.urlopen(req, timeout=60 if path in ("/v1/billing/switch", "/v1/billing/reload") else 20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read() or b"{}")
        except ValueError:
            said = {}
        if not isinstance(said, dict):
            said = {}
        detail = said.get("detail") if isinstance(said.get("detail"), str) else ""
        out = {"error": detail or said.get("error") or f"server said {e.code}", "need": said.get("need", ""),
               "status": e.code}
        wait = said.get("retry_after")
        if e.code == 429 and type(wait) is int and 0 < wait <= 3600:
            out["retry_after"] = wait
        if isinstance(said.get("active"), dict):          # 12-09: "in use on <computer>"
            out["active"] = said["active"]
        return out
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return {"error": f"couldn't reach the server ({e})"}


def submit_report(post, body: dict) -> dict:
    """Only an explicit relay acknowledgement permits discarding a manual report."""
    result = post("/v1/report", body)
    if isinstance(result, dict):
        if isinstance(result.get("error"), str) and result["error"]:
            return result
        if result.get("ok") is True and not result.get("error"):
            return {"ok": True}
    return {"error": "report_unconfirmed"}


def send(data_dir: Path, ids: list[str], post=None) -> dict:
    """Send these reports (the user said yes), then delete them from this PC."""
    post = post or (lambda path, body: relay_post(data_dir, path, body))
    sent = 0
    for rep in pending(data_dir):
        if rep["id"] in ids:
            r = submit_report(post, {"kind": "crash", **{k: v for k, v in rep.items() if k != "id"}})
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
