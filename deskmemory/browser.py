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


@dataclass
class Download:
    ts: float
    browser: str
    target_path: str  # where the file was saved
    url: str          # where it came from (cleaned)
    page_url: str     # the page you were on when you clicked it (cleaned)
    size: int | None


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


def read_history(history: Path, browser: str, after_visit: int = 0, after_download: int = 0):
    """Read visits/downloads newer than the given ids.

    Returns (visits, downloads, last_visit_id, last_download_id).
    """
    with tempfile.TemporaryDirectory() as tmp:
        conn = _open_copy(history, tmp)
        try:
            visits, last_v = [], after_visit
            has_duration = "visit_duration" in _columns(conn, "visits")
            for vid, vtime, trans, dur, url, title, hidden in conn.execute(
                    f"""SELECT v.id, v.visit_time, v.transition,
                               {'v.visit_duration' if has_duration else '0'},
                               u.url, u.title, u.hidden
                        FROM visits v JOIN urls u ON u.id = v.url
                        WHERE v.id > ? ORDER BY v.id""", (after_visit,)):
                last_v = vid
                if hidden or (trans & 0xFF) in SUBFRAME_TYPES:
                    continue
                if not url.startswith(("http://", "https://", "file://")):
                    continue  # chrome://settings and friends
                if is_noise_page(url, title):
                    continue  # login redirects
                ts = webkit_to_unix(vtime)
                if ts is None:
                    continue
                clean = clean_url(url)
                visits.append(Visit(ts, browser, clean, title or "", domain_of(clean),
                                    (dur or 0) / 1_000_000))

            downloads, last_d = [], after_download
            if "downloads" in {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}:
                cols = _columns(conn, "downloads")
                page = "tab_url" if "tab_url" in cols else ("referrer" if "referrer" in cols else "''")
                for did, target, start, total, page_url in conn.execute(
                        f"SELECT id, target_path, start_time, total_bytes, {page}"
                        f" FROM downloads WHERE id > ? ORDER BY id", (after_download,)):
                    last_d = did
                    # The real file URL is the last link of the redirect chain.
                    row = conn.execute(
                        "SELECT url FROM downloads_url_chains WHERE id = ?"
                        " ORDER BY chain_index DESC LIMIT 1", (did,)).fetchone()
                    ts = webkit_to_unix(start)
                    if not target or ts is None:
                        continue
                    downloads.append(Download(ts, browser, target, clean_url(row[0]) if row else "",
                                              clean_url(page_url or ""), total))
            return visits, downloads, last_v, last_d
        finally:
            conn.close()


def import_all(store, local_appdata: str | None = None, settings=None) -> tuple[int, int]:
    """Import everything new from every browser profile. Returns (visits, downloads).

    `settings` (privacy.Settings): visits/downloads from excluded sites are skipped.
    """
    from .privacy import domain_excluded, name_excluded
    n_visits = n_downloads = 0
    for browser, profile, hist in find_profiles(local_appdata):
        key = f"browser:{browser}:{profile}"
        after_v = int(store.get_meta(key + ":visit") or 0)
        after_d = int(store.get_meta(key + ":download") or 0)
        try:
            visits, downloads, last_v, last_d = read_history(hist, browser, after_v, after_d)
        except (OSError, sqlite3.Error) as e:
            print(f"[browser] could not read {browser}/{profile}: {e}", file=sys.stderr)
            continue
        if last_v < after_v or last_d < after_d:
            # History was cleared (ids restarted). Start over for this profile.
            visits, downloads, last_v, last_d = read_history(hist, browser, 0, 0)
        if settings is not None:
            visits = [v for v in visits if not domain_excluded(v.domain, settings)]
            downloads = [d for d in downloads
                         if not domain_excluded(domain_of(d.url), settings)
                         and not domain_excluded(domain_of(d.page_url), settings)
                         and not name_excluded(d.target_path, settings.exclude_file_words)]
        n_visits += store.add_web_visits(visits)
        store.set_meta(key + ":visit", str(last_v))
        n_downloads += store.add_web_downloads(downloads)
        store.set_meta(key + ":download", str(last_d))
    return n_visits, n_downloads


class BrowserWatcher:
    """Imports browser history now, then every few minutes, on its own thread."""

    def __init__(self, db_path: Path, every: float = IMPORT_EVERY_SEC, settings=None) -> None:
        self.db_path = db_path
        self.settings = settings
        self.every = every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="browser-import", daemon=True)
        self.visits = self.downloads = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    def _run(self) -> None:
        from .store import Store

        store = Store(self.db_path)
        try:
            first = True
            while True:
                store.redact_enabled = bool(self.settings and self.settings.safe_mode)
                try:
                    v, d = import_all(store, settings=self.settings)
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

