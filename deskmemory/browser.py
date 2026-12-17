"""Browser history collector: Chrome and Edge visits and downloads.

Chrome and Edge already keep their history in a local SQLite file named
`History` (about 90 days). We copy it (the browser keeps it locked while
running), read only what's new since last time, and save it in our database.

Privacy rules applied here:
  * Private / Incognito windows are never in that file to begin with.
  * URL query strings are dropped (they can hold login tokens, reset links,
    session ids). Only a few "what did I search for" parameters are kept.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

# Chrome counts time in microseconds since 1601-01-01 (the Windows epoch).
# Unix time counts seconds since 1970-01-01. The gap is 11,644,473,600 seconds.
WEBKIT_TO_UNIX_SEC = 11_644_473_600

# Query parameters worth keeping: they are search words, not secrets.
KEEP_PARAMS = {"q", "query", "search_query", "wd", "keyword"}

# Chrome "transition" core types we skip: frames inside a page, not real visits.
SUBFRAME_TYPES = {3, 4}

BROWSERS = {
    "Chrome": Path("Google") / "Chrome" / "User Data",
    "Edge": Path("Microsoft") / "Edge" / "User Data",
}

IMPORT_EVERY_SEC = 300


def webkit_to_unix(t: int | None) -> float | None:
    if not t:
        return None
    return t / 1_000_000 - WEBKIT_TO_UNIX_SEC


def clean_url(url: str) -> str:
    """Drop the #fragment and every query parameter except search words.

    https://site.com/reset?token=8f3a&lang=en  ->  https://site.com/reset
    https://www.google.com/search?q=beamjobs&sca=x  ->  ...search?q=beamjobs
    """
    low = url[:5].lower()
    if low == "data:":
        # The WHOLE FILE is inside a data: URL (base64). Never store it: keep only
        # the type, e.g. "data:application/vnd.openxmlformats-...sheet".
        return url[: min(len(url), *(i for i in (url.find(";"), url.find(","), 120) if i > 0))]
    if low == "blob:":
        # blob:https://site.com/3f2a-... -> blob:https://site.com (the id means nothing later)
        inner = urlsplit(url[5:])
        return f"blob:{inner.scheme}://{inner.netloc}"
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if k.lower() in KEEP_PARAMS]
    # One-time ids hidden in the PATH (auth.cma-cgm.com/as/GnxXdv0BnY/...) -> ":id".
    from .redact import redact_path_segment
    path = "/".join(redact_path_segment(seg) for seg in parts.path.split("/"))
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(kept), ""))


# Login / single-sign-on redirect pages: not memories, and their paths often
# carry one-time session ids (e.g. auth.cma-cgm.com/as/GnxXdv0BnY/resume/...).
NOISE_HOST_PREFIXES = ("auth.", "login.", "sso.", "signin.", "accounts.", "idp.", "oauth.")
NOISE_PATH_PARTS = ("/oauth", "/authorize", "/saml", "authorization.ping", "/callback",
                    "/signin-oidc", "/sso/")
NOISE_TITLES = {"submit form", "page expired", "redirecting", "redirecting...", "loading...",
                "just a moment...", "signing in..."}


def is_noise_page(url: str, title: str) -> bool:
    parts = urlsplit(url)
    host, path = (parts.hostname or "").lower(), parts.path.lower()
    return (host.startswith(NOISE_HOST_PREFIXES)
            or any(p in path for p in NOISE_PATH_PARTS)
            or (title or "").strip().lower() in NOISE_TITLES)


def url_to_query(q: str) -> str:
    """Let people paste a URL: 'https://www.chatgpt.com/' -> 'chatgpt.com'."""
    q = q.strip()
    if q.lower().startswith(("http://", "https://")):
        parts = urlsplit(q)
        host = (parts.hostname or "").lower()
        host = host[4:] if host.startswith("www.") else host
        return (host + parts.path).rstrip("/")
    return q


def domain_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


@dataclass
class Visit:
    ts: float
    browser: str
    url: str          # already cleaned
    title: str
    domain: str
    duration: float   # seconds the page was open (0 if unknown)
    source_id: int = 0  # profile cursor, not saved in the activity row


@dataclass
class Download:
    ts: float
    browser: str
    target_path: str  # where the file was saved
    url: str          # where it came from (cleaned)
    page_url: str     # the page you were on when you clicked it (cleaned)
    size: int | None
    source_id: int = 0


MAC_BROWSERS = {                      # 12-13: under ~/Library/Application Support
    "Chrome": Path("Google") / "Chrome",
    "Edge": Path("Microsoft Edge"),
}


def find_profiles(local_appdata: str | None = None) -> list[tuple[str, str, Path]]:
    """[(browser, profile_name, path_to_History_file), ...] that exist on this PC."""
    mac = sys.platform == "darwin" and not local_appdata
    base = (Path.home() / "Library" / "Application Support" if mac
            else Path(local_appdata or os.environ.get("LOCALAPPDATA", "")))
    found = []
    for browser, rel in (MAC_BROWSERS if mac else BROWSERS).items():
        user_data = base / rel
        if not user_data.is_dir():
            continue
        # Profiles are folders like "Default", "Profile 1", "Profile 2"...
        for profile in sorted(user_data.iterdir()):
            hist = profile / "History"
            if profile.is_dir() and hist.is_file():
                found.append((browser, profile.name, hist))
    return found


def _open_copy(history: Path, tmpdir: str) -> sqlite3.Connection:
    """Copy the (locked) History file and open the copy read-only."""
    dst = Path(tmpdir) / "History"
    shutil.copy2(history, dst)
    journal = history.with_name("History-journal")
    if journal.exists():  # unfinished writes live here; copying keeps the copy consistent
        shutil.copy2(journal, Path(tmpdir) / "History-journal")
    return sqlite3.connect(f"file:{dst.as_posix()}?mode=ro", uri=True)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _excluded_url(url: str, settings) -> bool:
    if not url or settings is None:
        return False
    from .privacy import domain_excluded, in_folder, name_excluded
    try:
        parts = urlsplit(url[5:] if url.lower().startswith("blob:") else url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return True
    if domain_excluded(host, settings):
        return True
    if parts.scheme == "file":
        path = unquote(parts.path)
        if host and host.lower() != "localhost":
            path = "//" + host + path
        elif path.startswith("/") and path[2:3] == ":":  # file:///C:/...
            path = path[1:]
        return in_folder(path, settings.exclude_folders) or name_excluded(path, settings.exclude_file_words)
    return False


def _time_bounds(column, since, before):
    """Keep pre-consent rows out of the query results, including on the first poll."""
    import math
    sql, args = "", []
    for op, value in ((">=", since), ("<", before)):
        if value:
            sql += f" AND {column} {op} ?"
            args.append(WEBKIT_TO_UNIX_SEC * 1_000_000 + math.ceil(value * 1_000_000))
    return sql, args


def read_history(history: Path, browser: str, after_visit: int = 0, after_download: int = 0,
                 *, since=0, before=None, settings=None, active=None):
    """Read visits/downloads newer than the given ids.

    Returns (visits, downloads, last_visit_id, last_download_id).
    """
    from .privacy import in_folder, name_excluded
    with tempfile.TemporaryDirectory() as tmp:
        conn = _open_copy(history, tmp)
        try:
            if active:
                conn.set_progress_handler(lambda: int(not active()), 5000)
            visits, last_v = [], after_visit
            has_duration = "visit_duration" in _columns(conn, "visits")
            bounds, args = _time_bounds("v.visit_time", since, before)
            for vid, vtime, trans, dur, url, title, hidden in conn.execute(
                    f"""SELECT v.id, v.visit_time, v.transition,
                               {'v.visit_duration' if has_duration else '0'},
                               u.url, u.title, u.hidden
                        FROM visits v JOIN urls u ON u.id = v.url
                        WHERE v.id > ? {bounds} ORDER BY v.id""", (after_visit, *args)):
                last_v = vid
                if hidden or (trans & 0xFF) in SUBFRAME_TYPES:
                    continue
                if not url.startswith(("http://", "https://", "file://")):
                    continue  # chrome://settings and friends
                if _excluded_url(url, settings) or is_noise_page(url, title):
                    continue  # login redirects
                ts = webkit_to_unix(vtime)
                if ts is None:
                    continue
                clean = clean_url(url)
                visits.append(Visit(ts, browser, clean, title or "", domain_of(clean),
                                    (dur or 0) / 1_000_000, vid))

            downloads, last_d = [], after_download
            if "downloads" in {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}:
                cols = _columns(conn, "downloads")
                page = "tab_url" if "tab_url" in cols else "''"
                referrer = "referrer" if "referrer" in cols else "''"
                bounds, args = _time_bounds("start_time", since, before)
                for did, target, start, total, page_url, ref in conn.execute(
                        f"SELECT id, target_path, start_time, total_bytes, {page}, {referrer}"
                        f" FROM downloads WHERE id > ? {bounds} ORDER BY id", (after_download, *args)):
                    last_d = did
                    ts = webkit_to_unix(start)
                    if not target or ts is None:
                        continue
                    if settings and (in_folder(target, settings.exclude_folders)
                                     or name_excluded(target, settings.exclude_file_words)):
                        continue
                    chain = [r[0] for r in conn.execute(
                        "SELECT url FROM downloads_url_chains WHERE id = ? ORDER BY chain_index", (did,))]
                    if any(_excluded_url(u, settings) for u in (page_url, ref, *chain)):
                        continue
                    downloads.append(Download(ts, browser, target, clean_url(chain[-1] or "") if chain else "",
                                              clean_url(page_url or ref or ""), total, did))
            return visits, downloads, last_v, last_d
        finally:
            conn.close()


def _save_import(store, key, rows, last, add, active, *, past=False):
    """Commit a bounded batch, then checkpoint it before checking for a pause again."""
    from .store import norm_path
    saved = 0
    for start in range(0, len(rows), 250):
        if active and not active():
            return saved
        batch = rows[start:start + 250]
        cursor = batch[-1].source_id
        # A previous install or another PC may have imported these already.
        if past and key.endswith(":visit"):
            batch = [v for v in batch if not store.conn.execute(
                "SELECT 1 FROM web_visits WHERE ts=? AND browser=? AND url=? LIMIT 1",
                (v.ts, v.browser, v.url)).fetchone()]
        elif past:
            batch = [d for d in batch if not store.conn.execute(
                "SELECT 1 FROM web_downloads WHERE target_path=? AND ts=? AND browser=? LIMIT 1",
                (norm_path(d.target_path), d.ts, d.browser)).fetchone()]
        if active and not active():
            return saved
        if batch:
            saved += add(batch)
        store.set_meta(key, str(cursor))
    # Advance past filtered rows too, so removing an exclusion cannot bring them back.
    if (not rows or last != rows[-1].source_id) and last and (not active or active()):
        store.set_meta(key, str(last))
    return saved


def import_all(store, local_appdata: str | None = None, settings=None, *,
               since=0, before=None, active=None) -> tuple[int, int]:
    """Import everything new from every browser profile. Returns (visits, downloads).

    `settings` (privacy.Settings): visits/downloads from excluded sites are skipped.
    """
    n_visits = n_downloads = 0
    if active and not active():
        return 0, 0
    for browser, profile, hist in find_profiles(local_appdata):
        if active and not active():
            break
        key = f"browser:{browser}:{profile}"
        if before:
            key += ":past"
        after_v = int(store.get_meta(key + ":visit") or 0)
        after_d = int(store.get_meta(key + ":download") or 0)
        try:
            visits, downloads, last_v, last_d = read_history(
                hist, browser, after_v, after_d, since=since, before=before, settings=settings, active=active)
        except (OSError, sqlite3.Error) as e:
            if active and not active():
                break
            print(f"[browser] could not read {browser}/{profile}: {e}", file=sys.stderr)
            continue
        if last_v != after_v:
            n_visits += _save_import(store, key + ":visit", visits, last_v, store.add_web_visits,
                                     active, past=bool(before))
        if last_d != after_d:
            n_downloads += _save_import(store, key + ":download", downloads, last_d, store.add_web_downloads,
                                        active, past=bool(before))
    return n_visits, n_downloads


def import_past(store, *, since: float, settings, local_appdata: str | None = None, active=None) -> tuple[int, int]:
    """Explicitly import visits and downloads from before consent. Never advance the live cursor."""
    if not since or since <= 0 or settings is None or (active and not active()):
        return 0, 0
    store.redact_enabled = settings.safe_mode
    return import_all(store, local_appdata, settings, before=since, active=active)


class BrowserWatcher:
    """Imports browser history now, then every few minutes, on its own thread."""

    def __init__(self, db_path: Path, every: float = IMPORT_EVERY_SEC, settings=None, *,
                 control=None, since: float = 0) -> None:
        self.db_path = db_path
        self.settings = settings
        self.every = every
        self.control, self.since = control, since
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="browser-import", daemon=True)
        self.visits = self.downloads = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def _poll(self, store) -> tuple[int, int]:
        from .privacy import load_settings, settings_path
        pause = getattr(self.control, "paused", None)
        generation = getattr(pause, "generation", 0)
        path = settings_path(Path(self.db_path).parent)

        def inactive():
            return self._stop.is_set() or (pause is not None and (
                pause.is_set() or generation != getattr(pause, "generation", 0)))

        if inactive():
            return 0, 0
        def revision():
            if not path.exists():
                return None
            st = path.stat()
            return (st.st_ino, st.st_mtime_ns, st.st_size)

        try:
            stamp = revision()
            settings = load_settings(path.parent) if stamp is not None else self.settings
        except (OSError, ValueError):
            return 0, 0

        def active():
            try:
                return not inactive() and stamp == revision()
            except OSError:
                return False

        store.redact_enabled = bool(settings and settings.safe_mode)
        since = self.since
        resumed = getattr(pause, "resumed_at", 0)
        if resumed and not store.in_pause(resumed):
            # A quick pause/resume can precede the recorder writing its interval.
            since = max(since, resumed)
        return import_all(store, settings=settings, since=since, active=active)

    def _run(self) -> None:
        from .store import Store

        store = Store(self.db_path)
        try:
            first = True
            while True:
                try:
                    v, d = self._poll(store)
                except Exception as e:
                    if "locked" not in str(e).lower():
                        raise
                    if self._stop.wait(2):
                        break
                    continue
                self.visits += v
                self.downloads += d
                if first and (v or d):
                    print(f"[browser] imported {v} visits and {d} downloads")
                first = False
                # wait() returns early (True) as soon as stop() is called.
                if self._stop.wait(self.every):
                    break
        finally:
            store.close()


def page_text_for_search(title: str, url: str) -> str:
    """Title + domain + readable path, e.g. 'Resume Builder beamjobs.com /resume-builder'."""
    parts = urlsplit(url)
    return f"{title} {domain_of(url)} {unquote(parts.path)} {unquote(parts.query)}"

