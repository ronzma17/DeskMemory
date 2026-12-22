"""Optional, device-local fault counters. Never ingest manual reports or credentials."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path

from . import __version__
from .config import DEFAULT_RELAY

MODULES = {"app", "recorder", "web", "script", "capture", "ocr", "database",
           "backup", "settings", "login", "billing", "ai"}
CODES = {"failure", "fatal", "timeout", "denied", "busy", "storage", "network",
         "invalid", "missing", "type", "index", "runtime", "service"}
SOURCES = {"__main__", "web", "tray", "recorder", "store", "crypto", "privacy", "files",
           "backup", "drive", "cloud", "snip", "mac_snip", "mac_overlay", "uploads",
           "login", "ocr", "ask", "diary", "capture", "mac_native", "clipboard"}
FILE = "diagnostics-v1.sqlite"
_lock = threading.RLock()
_flush = threading.Lock()


@contextmanager
def _state(folder):
    with _lock, closing(sqlite3.connect(Path(folder) / FILE, timeout=1)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS choice (enabled INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS queue (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                   "module TEXT, code TEXT, version TEXT, os TEXT, site TEXT, n INTEGER, created REAL,"
                   "UNIQUE(module, code, version, os, site))")
        yield db


def choice(folder):
    if not (Path(folder) / FILE).is_file():
        return None
    with _state(folder) as db:
        row = db.execute("SELECT enabled FROM choice").fetchone()
        return bool(row[0]) if row else None


def configure(folder, enabled):
    if type(enabled) is not bool:
        raise ValueError("expected a boolean")
    with _state(folder) as db:
        db.execute("DELETE FROM choice")
        db.execute("INSERT INTO choice VALUES (?)", (enabled,))
        if not enabled:
            db.execute("DELETE FROM queue")
    return enabled


def prompt(folder, action):
    """Local scheduling only. A reminder or dismissal never grants diagnostics consent."""
    from . import consent
    if action not in ("open", "show", "dismiss"):
        raise ValueError("unknown reminder action")
    with _state(folder) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM choice").fetchone():
            return False
        now = time.time()
        db.execute("CREATE TABLE IF NOT EXISTS reminder (id INTEGER PRIMARY KEY, first_open REAL,"
                   "shown INTEGER, dismissed REAL)")
        row = db.execute("SELECT first_open,shown,dismissed FROM reminder WHERE id=1").fetchone()
        if row is None:
            if action != "open":
                return False
            # Existing installations may predate this timer. Use local recording
            # history only as a lower bound on how long the app has been in use.
            first = min(now, consent.first(folder) or now)
            db.execute("INSERT INTO reminder VALUES (1,?,0,0)", (first,))
            row = first, 0, 0
        first, shown, dismissed = row
        if action == "dismiss":
            if shown == 1:
                db.execute("UPDATE reminder SET dismissed=? WHERE id=1", (now,))
            return False
        due = (shown == 0 and now >= first + 5 * 86400 or
               shown == 1 and now >= dismissed + 7 * 86400)
        if due and action == "show":
            # Reserve atomically across windows. Abrupt exits use display time
            # until a normal close supplies the more precise dismissal time.
            db.execute("UPDATE reminder SET shown=shown+1,dismissed=? WHERE id=1", (now,))
        return due


def _site(exc):
    # Only a known source module and a line number. Never copy a traceback filename.
    site = ""
    tb = getattr(exc, "__traceback__", None)
    while tb:
        name = tb.tb_frame.f_globals.get("__name__", "")
        module = name.removeprefix("deskmemory.")
        if name.startswith("deskmemory.") and module in SOURCES and 0 < tb.tb_lineno < 100000:
            site = f"{module}.py:{tb.tb_lineno}"
        tb = tb.tb_next
    return site


def _valid_site(site):
    return site == "" or (isinstance(site, str) and site.split(".")[0] in SOURCES
                          and re.fullmatch(r"[a-z_]+\.py:[1-9][0-9]{0,4}", site))


def _code(exc):
    if getattr(exc, "winerror", None) in (32, 33):
        return "busy"
    for cls, code in ((TimeoutError, "timeout"), (PermissionError, "denied"),
                      (ConnectionError, "network"), (OSError, "storage"),
                      (KeyError, "missing"), (IndexError, "index"), (TypeError, "type"),
                      (ValueError, "invalid"), (RuntimeError, "runtime")):
        if isinstance(exc, cls):
            return code
    return "failure"


# A closed vocabulary inside the existing code field. Keep desktop and relay in sync.
_DRIVE_CODE = re.compile(
    r"drive\.(quota|list|upload|download|cleanup|other)\."
    r"(auth|permission|storage|rate|network|timeout|server|missing|invalid|other)\."
    r"(0|[45][0-9]{2})\.(failed|recovered)\.(unknown|lt24h|d1_7|gt7d|never)"
)


def _allowed_code(module, code):
    if code in CODES:
        return True
    match = _DRIVE_CODE.fullmatch(code) if module == "backup" and isinstance(code, str) else None
    return bool(match and (match[4] == "failed" or match[2] in {"rate", "network", "timeout", "server"}))


def _backup_age(store):
    # Keep precise timestamps local, including when the clock is wrong.
    try:
        from .cloud import LAST_DB
        with store.lock:
            last = store.get_meta(LAST_DB)  # Unlike LAST_CLOUD, excludes picture-only passes.
        if not last:
            return "never"
        elapsed = time.time() - float(last)
        if 0 <= elapsed < 86400:
            return "lt24h"
        if 86400 <= elapsed <= 7 * 86400:
            return "d1_7"
        if 7 * 86400 < elapsed < float("inf"):
            return "gt7d"
    except Exception:
        pass
    return "unknown"


def observe_drive(folder, store):
    """Count a successful retry per Drive operation, not per HTTP request or whole backup."""
    from . import drive
    return drive.observe_retries(lambda exc: record(folder, "backup", exc, store=store, recovered=True))


def record(folder, module, exc=None, *, code=None, store=None, recovered=False, stage=None):
    """Fail closed. Only enums, never exception strings, frames, paths or UI values."""
    try:
        if folder is None or not (Path(folder) / FILE).is_file():
            return False
        if module == "backup":
            from .cloud import NoDrive
            from .drive import DriveError
            if isinstance(exc, NoDrive):
                code = f"drive.other.permission.0.failed.{_backup_age(store)}"
            elif isinstance(exc, DriveError):
                http = exc.code if type(exc.code) is int and 400 <= exc.code <= 599 else 0
                result = "recovered" if recovered else "failed"
                code = f"drive.{stage or exc.stage}.{exc.reason}.{http}.{result}.{_backup_age(store)}"
        code = code or _code(exc)
        system = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "other")
        if module not in MODULES or not _allowed_code(module, code):
            return False
        with _state(folder) as db:
            if db.execute("SELECT enabled FROM choice").fetchone() != (1,):
                return False
            db.execute("DELETE FROM queue WHERE created < ?", (time.time() - 7 * 86400,))
            db.execute("INSERT INTO queue(module,code,version,os,site,n,created) VALUES(?,?,?,?,?,1,?) "
                       "ON CONFLICT(module,code,version,os,site) DO UPDATE SET n=min(n+1,1000)",
                       (module, code, __version__, system, _site(exc), time.time()))
            return True
    except Exception:
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(event):
    # Never use the authenticated relay_post, a user-supplied endpoint, or redirects.
    req = urllib.request.Request(DEFAULT_RELAY.rstrip("/") + "/v1/diagnostics",
                                 data=json.dumps(event).encode(),
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(_NoRedirect())
    with opener.open(req, timeout=6) as response:
        return json.loads(response.read(256)).get("ok") is True


def flush(folder):
    if not (Path(folder) / FILE).is_file() or not _flush.acquire(False):
        return
    try:
        with _state(folder) as db:
            db.execute("DELETE FROM queue WHERE created < ?", (time.time() - 7 * 86400,))
            ids = db.execute("SELECT id FROM queue ORDER BY id LIMIT 12").fetchall()
        for (key,) in ids:
            with _state(folder) as db:
                if db.execute("SELECT enabled FROM choice").fetchone() != (1,):
                    return
                row = db.execute("SELECT module,code,version,os,site,n FROM queue WHERE id=?", (key,)).fetchone()
                if not row:
                    continue
                module, code, version, system, site, n = row
                if not (module in MODULES and _allowed_code(module, code) and system in {"Windows", "macOS", "other"}
                        and re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){2}", version)
                        and _valid_site(site) and type(n) is int and 1 <= n <= 1000):
                    db.execute("DELETE FROM queue WHERE id=?", (key,))
                    continue
            event = dict(module=module, code=code, version=version, os=system, site=site, count=n)
            try:
                if not _post(event):
                    return
            except urllib.error.HTTPError as error:
                # A pre-upgrade relay rejects Drive codes. Keep reporting failures
                # in its legacy format without turning successful retries into errors.
                if error.code != 400 or not code.startswith("drive."):
                    raise
                if ".failed." in code and not _post(dict(event, code="runtime")):
                    return
            with _state(folder) as db:
                db.execute("UPDATE queue SET n=n-? WHERE id=?", (n, key))
                db.execute("DELETE FROM queue WHERE id=? AND n<=0", (key,))
    finally:
        _flush.release()


def start(folder, stop):
    def worker():
        delay = 5
        while not stop.wait(delay):
            try:
                flush(folder)
                delay = 60
            except Exception:
                delay = min(1800, max(60, delay * 2))
    threading.Thread(target=worker, name="diagnostics", daemon=True).start()
