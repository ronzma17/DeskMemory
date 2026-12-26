"""Local web UI (week 5, step 1): search and browse in the browser.

    python -m deskmemory ui          # opens http://127.0.0.1:8765/?t=...

Only Python's standard library (http.server): no web framework to install or
package. One HTML page (web/index.html) talks to a few JSON endpoints:

    GET /api/search?q=...        screen sightings + browser history + files
    GET /api/capture/<id>        one screenshot's text, and the ones before / after it
    GET /api/image/<id>          the screenshot itself, decrypted IN MEMORY
    GET /api/day?d=YYYY-MM-DD    a day as a timeline of window sessions
    GET /api/day/find?d=&q=      where in that day the words were on screen (timeline search)
    GET /api/changelog           the update log (what's new in each version)
    GET /api/update[?force=1]    is there a newer version on GitHub? (once a day unless forced)
    GET /api/ask?q=...           a question to the AI (only if you turned it on)
    GET /api/stats
    GET /api/today, /api/week (+ /summary, /report)   the diary pages
    GET /api/me                  signed in? plan, points, models   (12-03)
    GET /api/settings            language etc.
    POST /api/ask                {q, c(hat), model, attach{name,text}}
    POST /api/settings           {lang}
    POST /api/login | /api/logout

Security, because "a local server" is still a server:
* listens on 127.0.0.1 only: other computers can't reach it;
* every request needs a random TOKEN made at start-up (the opened URL carries it).
  Without it, any web page you visit could ask http://127.0.0.1:8765/api/search
  from your browser (that's how CSRF works) - and read your memory;
* the Host header must be 127.0.0.1 / localhost: blocks "DNS rebinding", a trick
  where evil.com is made to point at 127.0.0.1 after the page has loaded;
* screenshots are sent with Cache-Control: no-store, so the browser keeps no
  plain copy on disk.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import itertools
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import consent, diagnostics, memories, paused, projects, recall
from . import notes as notes_mod
from .config import Config
from .crash import submit_report
from .crypto import decrypt_bytes
from .live import Cut, Live
from .localserver import LocalThreadingServer
from .notebook import Notebook
from .notebook import keep as keep_memory
from .privacy import PACE_PREFS, STORAGE_PREFS, SettingsBusy
from .selfscreen import own_window
from .store import Store

PORT = 8765
MAX_POST = 300_000     # bytes: a question plus an attached text file
MAX_PICTURE = 40_000_000  # bytes: an edited screenshot being saved (12-10)
DRAIN_MAX = 5_000_000  # bytes: a too-large body up to this size is read and thrown away first
PAGE = Path(__file__).with_name("web") / "index.html"
THEMES = ("system", "light", "dark")
WELCOME_AFTER_MIN = 10


FONTS = ("s", "m", "l", "xl")     # text size (12-09)


def _keys_of(raw: str) -> dict:
    try:
        d = json.loads(raw or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def program_of(path: str) -> str:
    """A program the user picked in the file dialog -> its file name (WeChat.exe). A shortcut
    (.lnk, like the ones in the Start menu) is followed to the program it starts."""
    from pathlib import PurePosixPath, PureWindowsPath
    if sys.platform == "darwin" or str(path).rstrip("/").endswith(".app"):
        # 12-13: a Mac app (/Applications/WeChat.app) -> its name as the window list shows it
        p = PurePosixPath(str(path).rstrip("/"))
        if p.suffix.lower() != ".app":
            raise ValueError("pick a program (.app)")
        return p.stem
    p = PureWindowsPath(path)                     # Windows paths, also when tests run elsewhere
    if p.suffix.lower() == ".lnk" and sys.platform == "win32":
        import subprocess
        try:
            target = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "(New-Object -ComObject WScript.Shell).CreateShortcut($args[0]).TargetPath", str(p)],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            target = ""
        if not target.lower().endswith(".exe"):
            raise ValueError("shortcut: this shortcut doesn't start a program")
        p = PureWindowsPath(target)
    if p.suffix.lower() != ".exe":
        raise ValueError("pick a program (.exe) or its shortcut")
    return p.name


def mask_email(e: str) -> str:
    """r***a@gmail.com: enough to recognise your own address."""
    if "@" not in (e or ""):
        return ""
    name, dom = e.split("@", 1)
    return (name[0] + "***" + (name[-1] if len(name) > 2 else "") if name else "") + "@" + dom


def _data_location(folder) -> str:
    import tempfile
    path = Path(folder).resolve()
    if path.is_relative_to(Path(tempfile.gettempdir()).resolve()):
        return "temporary"
    if sys.platform == "darwin" and path != (Path.home() / "Library/Application Support/DeskMemory").resolve():
        return "custom"
    return "default"


SCRIPT = b'<script id="pageScript">'       # index.html: the page's own script, the last one
# 12-26: the page of a window that is made ahead of time (spare.py). Its script is there as text only, so no clock runs,
# nothing is asked and nothing of the user's is in it. deskGo makes it an ordinary page that was opened just now.
HELD = b"""<script>
window.deskGo = (url, theme, font) => {
  history.replaceState(null, "", url);
  document.documentElement.dataset.font = font;
  applyTheme(theme);
  const held = document.getElementById("pageScript"), now = document.createElement("script");
  now.textContent = held.textContent;
  held.replaceWith(now);
  window.dispatchEvent(new Event("pywebviewready"));      // it was too early for the script that runs only now
  return "ok";
};
</script>
<script id="pageScript" type="text/plain">"""


def page_html(data_dir, *, held: bool = False) -> bytes:
    """The page, told the chosen theme BEFORE it draws anything (<html data-theme=...>):
    asking for it afterwards would show the wrong colours for a moment.
    held: it does nothing yet (HELD)."""
    from .privacy import load_settings
    try:
        st = load_settings(data_dir)
        theme, font = st.theme, st.font_size
    except Exception:
        theme, font = "system", "m"
    theme = theme if theme in THEMES else "system"
    font = font if font in FONTS else "m"
    # Embed both shared assets locally. The desktop WebView never contacts the website.
    assets = PAGE.parents[2] / "site"
    page = PAGE.read_bytes()
    if not getattr(sys, "frozen", False):
        page = page.replace(b"<head>", b"<head data-source-run>", 1)
    page = page.replace(b'<link rel="stylesheet" href="../../site/plans.css">',
                        b"<style>" + (assets / "plans.css").read_bytes() + b"</style>")
    page = page.replace(b'<script src="../../site/plans.js"></script>',
                        b"<script>" + (assets / "plans.js").read_bytes() + b"</script>")
    if held:
        page = page.replace(SCRIPT, HELD, 1)
    return page.replace(b"<html ", f'<html data-theme="{theme}" data-font="{font}" '.encode(), 1)
ATTACH_CHARS = 20_000  # of an attached text file
WEB_CONFIRM_S = 60     # how long a question waits for "may the AI search for this?"
LOOKING = 8            # seconds: the page asks at least this often how things are while the user has it in front of them
RATE_MIN_DAYS = 7     # days with recordings before we ever ask for a rating
RATE_AFTER = 10       # ...and at least this many days after the first one
RATE_GAP = 45         # days between two asks
RATE_TIMES = 3        # asks at most, ever
STRIP = 7          # screens before and after, in the viewer's film strip
SESSION_GAP = 120  # seconds: same window again within 2 min = same session on the timeline
PHONE_WAIT = 600   # seconds the page waits for someone to open DeskMemory on the iPhone and import there


def qr_svg(text: str) -> str:
    """A QR code as an <svg> to scan with the authenticator app. Made on this PC, so the
    secret never goes to any QR website."""
    import io

    import qrcode
    import qrcode.image.svg
    buf = io.BytesIO()
    qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2).save(buf)
    svg = buf.getvalue().decode()
    svg = svg[svg.index("<svg"):]                       # drop the <?xml ...?> line
    return svg.replace("<svg ", '<svg role="img" aria-label="QR code" style="width:180px;height:180px;background:#fff" ', 1)


# ---- turning store results into JSON-friendly dicts ---------------------------------------
def hit_json(h) -> dict:
    item = {"id": h.id, "ts": h.ts, "last_ts": h.last_ts or h.ts, "frames": h.frames,
            "app": h.app, "title": h.window_title, "snippet": h.snippet.replace("\n", " "),
            "image": _kind(h.image_path)}
    if _has_detail(h.image_path):
        item["detail"] = True
    if h.match_image:
        pic = h.match_image
        item["near"] = {"id": pic.id, "ts": pic.ts, "image": _kind(pic.image_path),
                        "title": pic.window_title, "matched": True}
        if _has_detail(pic.image_path):
            item["near"]["detail"] = True
    return item


def _has_detail(rel: str) -> bool:
    return bool(rel and rel.endswith(".detail.preview.dmr.enc"))


def _kind(rel: str) -> str:
    if rel and ".preview." in rel:
        return "preview"
    return "" if not rel else ("key" if ".thumb." in rel else "full")


NEAR_S = 30 * 60      # 12-11: how far to look for a stand-in picture


def near_shot(conn, ts: float, app: str, title: str) -> dict | None:
    """12-11: a screenshot whose picture clean-up removed keeps its text; to show what it looked
    like, take the closest picture still kept of the SAME window (title and app) within half an
    hour: clean-up keeps one key screenshot per window per 10 minutes, so there almost always is
    one, and it costs no extra space. None if there isn't."""
    r = conn.execute(
        "SELECT id, ts FROM captures WHERE ts BETWEEN ? AND ? AND image_path != '' AND app = ? AND window_title = ?"
        " ORDER BY ABS(ts - ?) LIMIT 1", (ts - NEAR_S, ts + NEAR_S, app or "", title or "", ts)).fetchone()
    return {"id": r[0], "ts": r[1]} if r else None


def with_near(conn, items: list[dict]) -> list[dict]:
    """Adds "near" (see near_shot) to the ones without a picture of their own."""
    missing = []
    for i, x in enumerate(items):
        if not x.get("image") and x.get("ts") and not (x.get("near") or {}).get("matched"):
            x["near"] = None
            missing.append((i, x.get("last_ts") or x["ts"], x.get("app") or "", x.get("title") or ""))
    # Batch time-bounded probes for text-only results. The timestamp index
    # keeps each window lookup local even when most old pictures have expired.
    for start in range(0, len(missing), 200):
        batch = missing[start:start + 200]
        slots = ",".join("(?,?,?,?)" for _ in batch)
        args = [v for row in batch for v in row]
        for i, cid, ts in conn.execute(
                f"WITH wanted(i,ts,app,title) AS (VALUES {slots}), ranked AS ("
                " SELECT w.i, c.id, c.ts, ROW_NUMBER() OVER"
                " (PARTITION BY w.i ORDER BY ABS(c.ts - w.ts), c.ts, c.id) AS rank"
                " FROM wanted w CROSS JOIN captures c INDEXED BY idx_captures_ts"
                " WHERE c.ts BETWEEN w.ts - ? AND w.ts + ? AND c.image_path != ''"
                " AND c.app = w.app AND c.window_title = w.title)"
                " SELECT i, id, ts FROM ranked WHERE rank = 1", (*args, NEAR_S, NEAR_S)):
            items[i]["near"] = {"id": cid, "ts": ts}
    return items


def web_json(w) -> dict:
    return {"url": w.url, "title": w.title, "domain": w.domain, "first_ts": w.first_ts,
            "last_ts": w.last_ts, "visits": w.visits}


def file_json(t) -> dict:
    return {"name": t.name, "now": t.current_path, "exists": t.exists, "note": t.note,
            "events": [{"ts": ts, "kind": k, "path": p, "from": src}
                       for ts, k, p, src, _ in t.events]}


# ---- preview (12-08): `python -m deskmemory preview <state>` shows the pages as another
# plan would, to check them by eye. Only what the PAGE is told changes: the server still
# decides what you may really use (a "pro" preview on a free account still gets 402).
PREVIEW_HELP = {
    "free": "Preview: FREE plan (no AI). Try: Ask, the Today summary, the week draft, Subscription.",
    "welcome": "Preview: new account, 880 of 1,000 free Credits left. Gift Credits last 30 days.",
    "gift": "Preview: reach 10 minutes, then claim the gift on Today or from the top bar.",
    "pro": "Preview: Pro, 610 of this week's 2,500 Credits used.",
    "pro86": "Preview: Pro at 86% used: the notice bottom right, the orange 'Credits left'.",
    "out": "Preview: Pro with no Credits left: try asking -> the 'out of Credits' card.",
    "credits": "Preview: Pro, week used up, 2,998 bought Credits left.",
    "cancel": "Preview: Pro with renewal switched off (Subscription page).",
    "max": "Preview: Max, 5,000 of 25,000 Credits used in two weeks (5 times Pro's, and two bigger sizes to upgrade to).",
    "whatsnew": "Next start shows the 'DeskMemory is now v...' card once.",
    "update": "Preview: GitHub has v9.9.9 (corner notice, red dot, Settings > What's new).",
    "store": "Preview: installed from the Microsoft Store (What's new says the Store updates it).",
    "guest": "Preview: not signed in (what a new user sees before creating an account).",
    "off": "Preview off: your real account again.",
}
# what the admin's "View as" menu in the window offers (12-09)
VIEW_AS = ("off", "guest", "gift", "free", "welcome", "pro", "pro86", "out", "credits", "cancel", "max")


def zipfile_error():
    import zipfile
    return zipfile.BadZipFile


def _pending_gift(account: dict) -> bool:
    return bool(account.get("signed_in") and account.get("plan") == "free"
                and (account.get("welcome") or {}).get("pending"))


def _preview_me(state: str, base: dict) -> dict:
    now = time.time()
    month = datetime.now().replace(day=1)
    nxt = (month.replace(year=month.year + 1, month=1) if month.month == 12
           else month.replace(month=month.month + 1)).timestamp()
    pro = {"plan": "pro", "why": "paid", "ai": True, "per": "month", "points_days": 7, "points_limit": 2500,
           "points_used": 610, "resets_at": now + 4 * 86400, "plan_until": nxt, "diary_used": 5,
           "diary_limit": 6, "credits": 0, "cancels": False}
    # Automatic reload of Credits: off, or on with a pack bought two days ago
    first = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    pro["reload"] = {"on": False, "points": None, "cents": None, "below": None, "cap": None, "last": None, "spent": 0,
                     "full": False, "off": None, "month_ends": (first + timedelta(days=32)).replace(day=1).timestamp()}
    # A new member still has the free reset
    pro["reset"] = {"until": now + 80 * 86400, "points": pro["points_used"]}
    bought = {**pro["reload"], "on": True, "points": 8000, "cents": 1200, "below": 1000, "cap": 6000, "spent": 1200,
              "last": {"at": now - 2 * 86400, "points": 8000, "cents": 1200}}
    states = {
        "free": {"plan": "free", "why": "free", "ai": False, "per": "month", "points_limit": 0,
                 "points_used": 0, "credits": 0, "diary_limit": 0, "plan_until": None},
        "gift": {"plan": "free", "why": "free", "ai": False, "per": "month", "points_limit": 0,
                 "points_used": 0, "credits": 0, "diary_limit": 0, "plan_until": None,
                 "diary_until": None,
                 "welcome": {"pending": True, "days": 30, "points": 1000, "after_min": WELCOME_AFTER_MIN}},
        "welcome": {**pro, "plan": "welcome", "why": "welcome", "per": "gift", "points_limit": 1000,
                    "points_used": 120, "plan_until": now + 29 * 86400, "resets_at": None, "diary_until": now + 29 * 86400,
                    "diary_limit": 2, "diary_used": 1},
        "pro": pro,
        "pro86": {**pro, "points_used": 2150, "reset": {**pro["reset"], "points": 2150}},
        "out": {**pro, "points_used": 2500, "reset": {**pro["reset"], "points": 2500}},
        "credits": {**pro, "points_used": 2500, "credits": 2998, "credits_until": None, "reload": bought, "reset": None},
        "cancel": {**pro, "cancels": True, "reload": {**bought, "on": False, "off": "canceled"}, "reset": None},
        "max": {**pro, "plan": "max", "reset": None, "max_size": 100, "points_days": 14, "points_limit": 25000, "points_used": 5000,
                "resets_at": now + 9 * 86400, "diary_limit": 12},
    }
    if state == "guest":                       # signed out: only what the page needs to draw that
        return {"login": base.get("login"), "ai_enabled": base.get("ai_enabled"), "has_token": False,
                "signed_in": False, "own_key": False, "ai": False, "models": [{"id": "auto"}], "preview": "guest",
                "gift_fresh": True}                    # previewing a brand-new install
    if state not in states:
        return base
    plan = states[state]["plan"]
    newer = any(m.get("name") for m in base.get("models") or [])       # the server has the stronger models
    primary = {"welcome": "claude-haiku-5-5", "pro": "claude-sonnet-5-5" if newer else "gemini-3.8-flash",
               "max": "claude-opus-5-5" if newer else "gemini-4-carbon"}.get(plan, "")
    models = []
    for m in base.get("models") or []:
        allowed = plan == "max" or (plan == "pro" and m.get("needs") != "max") or (
            plan == "welcome" and m["id"] in ("claude-haiku-5-5", "gemini-3.5-flash-lite", "claude-sonnet-5-5"))
        models.append({**m, "locked": not allowed})
    return {**base, "signed_in": True, "user": base.get("user") or "preview@deskmemory.app", "intro_eligible": True,
            "models": models or [{"id": "auto"}], "auto_model": primary, "last_upgrade": None,
            **states[state], "preview": state}


def guard_refresh(fn):
    """Serialize each type of diary work without holding the store lock during AI calls."""
    from functools import wraps

    @wraps(fn)
    def run(self, *args, **kwargs):
        name = fn.__name__
        with self._refresh_lock:
            if name in self._refresh_running:
                return {"refresh_busy": True}
            wait = self._refresh_until.get(name, 0) - time.monotonic()
            if wait > 0:
                return {"retry_after": math.ceil(wait)}
            self._refresh_running.add(name)
        try:
            result = fn(self, *args, **kwargs)
            if result.get("retry_after") or ("error" not in result and result.get("checked", 1)):
                with self._refresh_lock:
                    self._refresh_until[name] = time.monotonic() + result.get("retry_after", 60)
            return result
        finally:
            with self._refresh_lock:
                self._refresh_running.remove(name)
    return run


# The corner notice when the server no longer accepts the sign-in: the title, with cloud backup on, without.
# The speaker says the same (exT, exBody, exBodyAI on the page).
SIGNIN_OVER = {
    "en": ("Your sign-in has expired",
           "Cloud backup and AI are paused. Sign in again and they carry on. Your records on this computer are safe.",
           "AI is paused. Sign in again to keep using it. Your records on this computer are safe."),
    "zh-Hans": ("登录已过期",
                "云备份和 AI 已暂停，重新登录后会自动恢复。本机的记录不受影响。",
                "AI 已暂停，重新登录后可以继续使用。本机的记录不受影响。"),
    "zh-Hant": ("登入已過期",
                "雲端備份和 AI 已暫停，重新登入後會自動恢復。本機的記錄不受影響。",
                "AI 已暫停，重新登入後可以繼續使用。本機的記錄不受影響。"),
}


# The corner notice when settings.json was damaged and nothing was left of it (stT, stBody on the page).
SETTINGS_LOST = {
    "en": ("Your settings file was damaged", "Recording is paused. Open DeskMemory to check your settings and resume."),
    "zh-Hans": ("设置文件损坏，已恢复默认设置", "录制已暂停。请打开 DeskMemory，检查设置后再继续录制。"),
    "zh-Hant": ("設定檔損壞，已恢復預設設定", "錄製已暫停。請開啟 DeskMemory，檢查設定後再繼續錄製。"),
}


class Api:
    """The logic, without any HTTP: easy to test."""

    def __init__(self, store: Store, data_dir: Path, recorder=None):
        self.store, self.data_dir = store, data_dir
        # the tray's recorder (status, pause), when the page runs inside the tray;
        # None for `deskmemory ui` / `app` on their own
        self.recorder = recorder
        self._capture = consent.choice(data_dir)
        self._sync_clips = None
        self._history_import = threading.Lock()
        self.snip_service = None
        self.clips = None
        self._session_guard = threading.RLock()
        self._update_guard = threading.RLock()
        self._queued_update: tuple[dict, bool] | None = None  # release and whether the user requested it
        self._switched = False
        self._corners: dict[str, tuple[str, str]] = {}  # what the corner of the screen still has to say (_corner)
        self._gift_seen = None
        self._gift_unsaved = 0.0
        from .applock import AppLock
        self.lock = AppLock(data_dir)          # 12-09: optional PIN / password for the window
        self._thumbs: dict = {}
        self._words_cache: dict = {}
        self._ocr = None
        self._ocr_guard = threading.Lock()
        # problems the page ran into but got past (12-04): never shown in the app; kept here
        # and in the log, and shown to an admin in a window of its own
        import collections
        self.problems = collections.deque(maxlen=200)
        self._me: tuple[float, bytes, dict] | None = None  # 60 s cache per relay session
        self._offered: list | None = None               # the apps that may be connected, as the server said last
        from .incoming import Incoming
        self.incoming = Incoming(self)
        self._cloud: dict = {}                          # 12-09: turning on cloud backup, step by step
        self._restore: dict = {}                        # 12-09: Settings > Backup & restore, step by step
        self._clean_status = {"running": False}
        self._estimated = {"at": 0}             # what storage_plan has worked out so far
        self._paused = paused.PausedAsks(data_dir)
        self._chat_progress = {}
        self._progress_lock = threading.Lock()
        self._drafts = {}                               # the summaries being written: {"day" or "week": (which, Draft)}
        self._refresh_lock = threading.Lock()
        self._refresh_running = set()
        self._refresh_until = {}
        self._settings_lock = threading.Lock()
        self._feedback_lock = threading.Lock()
        self._feedback_server_key = None
        self._job_lock = threading.Lock()               # 12-10: claiming the one long job (see _claim)
        import shutil
        shutil.rmtree(Path(data_dir) / "opened", ignore_errors=True)   # 12-10: uploaded files opened last time
        from . import retention
        with self.store.lock:
            retention.default_on(self.store)
        try:
            from .restore import take_done
            done = take_done(data_dir)                  # just restored (swapped at start-up): say so once
            if done is not None:
                self._restored_note = done
            from . import cloud
            if store.get_meta(cloud.UPLOAD_PENDING) == "1":   # merged with the account: send it up
                threading.Thread(target=self._upload_merged, name="account-upload", daemon=True).start()
        except Exception:
            pass
        self.login_state = {"running": False, "error": ""}
        from .learn import Learner
        self.memory = Learner(store, self._memory_ai, self._memory_told)   # 12-23: what the AI notes down by itself, and Undo
        from .team import Team
        self.team = Team(self)                          # what chats of a project do for its main chat
        self._looked = -1e9                             # when the user had the app in front of them (time.monotonic)
        self._outside: dict = {}                        # 12-23: connecting another app's to-dos and calendar
        self._outside_tried: dict = {}
        self._signing_in: dict = {}                     # 12-24: a sign-in to an app that waits for the browser
        self._phone_guard = threading.Lock()
        self._phone = None
        self._phone_closed = False
        self.settings_mended()
        # Off by default. Only an explicit local opt-in creates this file.
        if (Path(data_dir) / "phone-sync-v1.dpapi").is_file():
            threading.Thread(target=self.phone, name="phone-resume", daemon=True).start()

    def phone(self):
        with self._phone_guard:
            if self._phone_closed:
                raise ValueError("Closing")
            if self._phone is None:
                from .phone_sync import Phone
                self._phone = Phone(self)
            return self._phone

    def stop_phone(self, *, forget=False):
        with self._phone_guard:
            self._phone_closed = not forget
            if self._phone is not None:
                self._phone.close(forget=forget)
                self._phone = None
            elif forget:
                (Path(self.data_dir) / "phone-sync-v1.dpapi").unlink(missing_ok=True)

    # ---- something stopped, and the user has to know (12-25) ---------------------------------
    def _corner(self, kind: str = "", title: str = "", message: str = "") -> None:
        """A notice in the corner of the screen. Not now (a talk, a game)? Then WebUI._sessions tries again."""
        if kind:
            self._corners[kind] = (title, message)
        show = getattr(self.recorder, "notify", None)
        for kind, (title, message) in list(self._corners.items()):
            if show and not show(message, title):
                return
            self._corners.pop(kind, None)

    def settings_mended(self) -> None:
        """settings.json was damaged and privacy.py put it right: say so, once. When nothing was left of it, recording
        waits until the user has answered: what they never want recorded is gone, too."""
        from . import privacy
        how = privacy.take_mended(self.data_dir)
        if not how:
            return
        capture = consent.choice(self.data_dir)
        if capture is not self._capture:
            self._capture = capture
            if self._sync_clips:
                self._sync_clips()
        if how == "defaults" and capture is None:
            with self.store.lock:
                self.store.set_meta("settings:lost", "1")
            self._corner("settings", *(SETTINGS_LOST.get(self._settings().ui_lang) or SETTINGS_LOST["en"]))
        self.notice_op({"op": "add", "kind": "settings", "args": [how]})

    def _settings_lost(self) -> bool:
        with self.store.lock:
            return self._capture is None and self.store.get_meta("settings:lost") == "1"

    # ---- account and settings (12-03) -------------------------------------------------------
    def _settings(self):
        from .privacy import load_settings
        return load_settings(self.data_dir)

    def capture_allowed(self) -> bool:
        return self._capture is True

    def set_capture(self, body: dict) -> dict:
        enabled = body.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("recording choice required")
        with self._settings_lock:
            consent.configure(self.data_dir, enabled)
            self._capture = enabled
            with self.store.lock:
                if self.store.get_meta("settings:lost"):
                    self.store.set_meta("settings:lost", "")
            self._corners.pop("settings", None)
            if self.recorder:
                self.recorder.consent_changed()
            if self._sync_clips:
                self._sync_clips()
        return {"capture_enabled": enabled, "clipboard": self.clips is not None}

    def import_past(self, body: dict) -> dict:
        """Separate affirmative action, limited to history before the *first* agreement.
        12-23: no button calls this for now, it may come back."""
        from . import browser
        cutoff = consent.first(self.data_dir)
        session = consent.since(self.data_dir)
        if not cutoff or body.get("confirmed") is not True or not self.capture_allowed():
            return {"error": "consent"}
        generation = self.recorder.state().get("generation") if self.recorder else None
        settings = self._settings()
        def active():
            state = self.recorder.state() if self.recorder else {}
            return (self.capture_allowed() and not state.get("paused") and state.get("generation") == generation
                    and consent.first(self.data_dir) == cutoff and consent.since(self.data_dir) == session
                    and self._settings() == settings)
        if not active():
            return {"error": "paused"}
        if not self._history_import.acquire(blocking=False):
            return {"error": "busy"}
        try:
            # A long import must not monopolize the UI connection.
            store = Store(self.store.db_path, self.store.key)
            try:
                visits, downloads = browser.import_past(store, since=cutoff, settings=settings, active=active)
            finally:
                store.close()
            if not active():
                return {"error": "paused"}
            return {"visits": visits, "downloads": downloads}
        finally:
            self._history_import.release()

    # ---- what the AI remembers (12-23) -------------------------------------------------------
    def _memory_ai(self, asked: bool):
        """For learn.py: (the AI to ask, what the account includes). `asked`: the user just sent a question.
        With automatic AI turned off, nothing is sent at any other time."""
        from . import ask
        s = self._settings()
        if not (s.ai_enabled or asked) or self._preview():
            return None, ()
        if s.ai_provider != "relay":
            key = ask.load_ai_key(self.data_dir)
            return (ask.GeminiProvider(key, "gemini-3.5-flash-lite"), ("memory",)) if key else (None, ())
        me, token = self._me_real(), ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if not me.get("signed_in") or not token:
            return None, ()
        return ask.RelayProvider(s.ai_relay_url, token), me.get("features") or ()

    def _memory_told(self, noted: int, waiting: int) -> None:
        """The chats from before have been read, and something was found in them."""
        self.notice_op({"op": "add", "kind": "learned", "args": [noted, waiting]})

    @staticmethod
    def _memory_row(row: dict) -> dict:
        return {k: row[k] for k in ("id", "text", "kind", "source", "pinned", "status")} | {
            "day": row["source_date"] or datetime.fromtimestamp(row["created"]).strftime("%Y-%m-%d")}

    def _memory_view(self, mem: dict) -> dict:
        """Under an answer: the memories it used and what was noted. The words come from the memories
        themselves, so one that was deleted since is gone here too, as is a note that a later one replaced."""
        used = [self._memory_row(row) for i in mem.get("used") or [] if (row := memories.get(self.store, i))]
        changes = []
        for c in mem.get("changes") or []:
            row = memories.get(self.store, c["id"]) or projects.memory(self.store, c["id"])
            was = self.memory.was.get(c.get("was"))
            if c["op"] == "forgot":
                if not row:                    # not when it was taken back
                    changes.append({**c, "text": was["text"] if was else "", "undo": bool(was)})
            elif row and (row["hash"].startswith(c.get("says", "")) or row["source"] == "manual"):
                changes.append({**c, "text": row["text"], "status": row["status"], "undo": c["op"] == "new" or bool(was)})
        return {"used": used, "sent": mem.get("sent") or [], "changes": changes}

    @staticmethod
    def _in_play(turns: list) -> list[str]:
        """Memories that a follow-up still needs: what the last answers used, and all that went along with the last one."""
        mems = [t["mem"] for t in turns[-3:] if t.get("mem")]
        return [x["id"] for m in mems for x in m["used"]] + (mems[-1]["sent"] if mems and turns[-1].get("mem") else [])

    def _unmark(self, chat: str, was: str) -> None:
        """A change was taken back: it is no longer shown under the answer."""
        with self.store.lock, self.store.conn:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
            turns = json.loads(row[0]) if row else []
            for mem in (t["mem"] for t in turns if t.get("mem")):
                mem["changes"] = [c for c in mem.get("changes") or [] if c.get("was") != was]
            if row:
                self.store.conn.execute("UPDATE chats SET turns = ? WHERE id = ?", (json.dumps(turns, ensure_ascii=False), chat))

    def memories_get(self) -> dict:
        """Settings > AI memory, on every plan: what was saved can always be seen, changed and deleted."""
        return {"memories": [self._memory_row(r) for r in memories.rows(self.store)],
                "pending": [self._memory_row(r) for r in memories.rows(self.store, "pending")],
                "prefs": memories.prefs(self.store),
                "full": self.memory.full == datetime.now(timezone.utc).strftime("%Y-%m")}

    def memories_noted(self, chat: str, ts: float) -> dict:
        """Was anything noted from this message? The page asks for a short while after the answer."""
        with self.store.lock:                  # both at once: it can be done in between
            busy = self.memory.waiting(chat)
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
        turn = next((t for t in json.loads(row[0]) if t.get("ts") == ts), {}) if row else {}
        return {"busy": busy, "mem": self._memory_view(turn.get("mem") or {})}

    def memories_set(self, body: dict) -> dict:
        op, id, today = body.get("op"), str(body.get("id") or "")[:40], datetime.now().strftime("%Y-%m-%d")
        undo = ""
        if op in ("add", "edit"):
            text, hidden = memories.clean(body.get("text"))
            if hidden:
                return {"error": "private"}
            if not text:
                raise ValueError("text")
            if op == "add":
                row, _ = memories.add(self.store, text, recall.kind(text), "manual", source_date=today)
                id = row["id"]
            elif not memories.change(self.store, id, text=text, source="manual", source_date=today, status="active"):
                return {"error": "gone"}
            self.memory.wake()                 # when does it matter? (cues)
        elif op == "pin":
            memories.change(self.store, id, pinned=body.get("on") is True)
        elif op == "accept":
            memories.change(self.store, id, status="active")
        elif op == "delete":
            if row := memories.get(self.store, id):
                undo = keep_memory(self.memory.was, row)
                memories.remove(self.store, [id])
        elif op == "undo":                     # a change by the AI, or a deletion here
            if body.get("what") == "new":
                projects.leave(self.store, id) if projects.memory(self.store, id) else memories.remove(self.store, [id])
            elif row := self.memory.was.pop(str(body.get("was") or ""), None):
                if row.get("project"):
                    projects.remember(self.store, row["project"], row["text"], row["id"])
                else:
                    memories.put_back(self.store, row)
                self._unmark(str(body.get("c") or "")[:40], str(body["was"]))
        elif op == "clear":
            memories.clear(self.store)
            self.memory.was.clear()
            self.memory.leave_old()
        elif op == "prefs":
            memories.set_prefs(self.store, body.get("prefs") if isinstance(body.get("prefs"), dict) else {})
            self.memory.wake()
        else:
            raise ValueError("op")
        return {**self.memories_get(), "id": id, **({"undo": undo} if undo else {})}

    def import_data(self, body: dict) -> dict:
        """Bring in what another AI remembers (the page shows it before it's saved), and to-dos and
        calendars from other apps (outside.py), which are kept up to date afterwards."""
        from . import importing, outside
        action, source = body.get("action"), str(body.get("source"))
        if action == "clipboard":
            return importing.from_clipboard(self.store)
        if action == "text":
            return importing.preview(self.store, str(body.get("text") or ""))
        if action == "memories":
            result = importing.save_memories(self.store, body.get("items"), source, str(body.get("import_id") or ""))
            self.memory.wake()                                   # when does each of them matter? (learn.py)
            return result
        if action == "undo" and body.get("import_id"):
            return importing.undo(self.store, str(body["import_id"]))
        if action in ("connect", "stop", "undo"):
            if source not in outside.SOURCES:
                raise ValueError("unknown source")
            if action == "connect":
                return self._connect_outside(source)
            self._outside = {}                                   # a sign-in still waiting for the browser ends here
            result = outside.undo(self.store, source) if action == "undo" else {}
            outside.stop(self.store, source)
            if source in outside.ACCOUNTS:
                outside.account(source).forget(self.data_dir)
            return {**result, **self.outside_status()}
        if action == "refresh":
            return {"changed": self.refresh_outside()}
        if action == "sources":
            return self.outside_status()
        raise ValueError("unknown action")

    def outside_status(self) -> dict:
        from . import google, microsoft, outside
        from .phone_sync import APP_STORE_ID
        here = {"apple": sys.platform == "darwin", "microsoft": microsoft.READY, "google": google.READY,
                "iphone": self._phone_paired()}
        offer = [x for x in outside.SOURCES if here.get(x, x not in outside.UNTRIED)]
        connected, job = outside.summary(self.store), self._outside
        if job.get("source") == "iphone" and job["running"]:     # until it's all here, or nobody opened the phone
            got = connected.get("iphone", {}).get("at", 0) >= job["since"]
            if got or not 0 <= time.time() - job["since"] < PHONE_WAIT:
                job.update(running=False, state="ok" if got else "")
        return {"offer": offer, "connected": connected, "job": job, "scan": bool(APP_STORE_ID)}

    def _phone_paired(self) -> bool:
        try:
            return (Path(self.data_dir) / "phone-sync-v1.dpapi").is_file() and self.phone().mirror.progress()["paired"]
        except ValueError:                                       # closing
            return False

    def _connect_outside(self, source: str) -> dict:
        """In the background: the computer or the browser asks the person first. The page polls "sources"."""
        from . import outside
        if source not in self.outside_status()["offer"]:
            raise ValueError("not available")
        if source == "iphone":                                   # the click that starts it is on the phone
            self._outside = {"source": source, "running": True, "state": "", "since": time.time()}
            outside.ask_phone(self.store)
            return self.outside_status()
        job = self._outside = {"source": source, "running": True, "state": ""}
        account = outside.account(source) if source in outside.ACCOUNTS else None

        def work() -> None:
            conn = outside.new_id()
            try:
                if account:
                    account.sign_in(self.data_dir, conn)
                if self._outside is job:                         # not started again meanwhile, or undone
                    found = outside.refresh(self.store, self.data_dir, source, self._settings().ui_lang or "en", connect=conn)
                else:
                    found = {"state": "off"}
                if account and outside.connections(self.store).get(source, {}).get("id") != conn:
                    account.forget(self.data_dir, conn)          # nothing uses it
                job.update(state=found["state"], denied=found.get("denied", []), new=found.get("todos", 0))
            except Exception as e:                               # noqa: BLE001 (said on the page)
                print(f"[outside] connecting {source}: {type(e).__name__}")
                job.update(state="offline" if getattr(e, "offline", False) else "denied" if "access_denied" in str(e)
                           else "timeout" if "timed out" in str(e) else "error")
            finally:
                job["running"] = False
        threading.Thread(target=work, name="outside-connect", daemon=True).start()
        return self.outside_status()

    def refresh_outside(self, background: bool = False) -> bool:
        """Every connected app that wasn't read just now. True if anything changed."""
        from . import outside
        now, changed = time.time(), False
        for source, conn in outside.summary(self.store).items():
            if source not in outside.FRESH:                      # an iPhone sends its own (phone_import.py)
                continue
            older = outside.FRESH[source][background]
            if not 0 <= now - conn["at"] < older and now - self._outside_tried.get(source, 0) >= older:
                self._outside_tried[source] = now
                changed |= outside.refresh(self.store, self.data_dir, source, self._settings().ui_lang or "en")["changed"]
        return changed

    # ---- Settings > Connections (12-24): mailboxes, calendars and apps, where the AI may look when you ask something (connect.py)
    def connect(self, body: dict) -> dict:
        from . import connect, microsoft
        action, id, error = body.get("action"), str(body.get("id") or ""), ""
        if action == "open":
            return connect.open_item(self.data_dir, id, str(body.get("ref") or ""))
        if action == "add":
            error = connect.add(self.data_dir, *(str(body.get(k) or "") for k in ("source", "address", "password", "like")))
        elif action == "connect":
            self._sign_in_to(str(body.get("source")))
        elif action == "cancel":
            self._signing_in = {}
        elif action == "disconnect":
            connect.disconnect(self.data_dir, id)
            with self.store.lock:
                self._paused.forget_app(self.store.key, id)
        elif action != "list":
            raise ValueError("unknown action")
        offered = connect.scope.OFFERED if self._offered is None else self._offered
        return {"offer": [x for x in connect.SOURCES if x in offered and (x != "outlook" or microsoft.CLIENT_ID)],
                "connected": connect.connected(self.data_dir), "job": self._signing_in, **({"error": error} if error else {})}

    def _sign_in_to(self, source: str) -> None:
        """In the background: the browser asks the person first. The page polls "list"."""
        from . import connect
        if source not in connect.LOGINS:
            raise ValueError("unknown app")
        job = self._signing_in = {"source": source, "running": True, "state": ""}

        def work() -> None:
            try:
                connect.add_app(self.data_dir, source, lambda: self._signing_in is job)
                job["state"] = "ok"
            except Exception as e:                               # noqa: BLE001 (said on the page)
                print(f"[connect] {source}: {type(e).__name__}")
                job["state"] = "error"
            finally:
                job["running"] = False
        threading.Thread(target=work, name=f"connect-{source}", daemon=True).start()

    def events(self, first: str, last: str, words: str = "") -> dict:
        from . import outside
        return {"events": outside.search(self.store, words) if words else outside.between(self.store, first, last)}

    def settings(self) -> dict:
        from .tray import offer_mac_login
        s = self._settings()
        return {"offer_mac_login": self._capture is None and bool(self.recorder) and offer_mac_login(),
                "capture_enabled": self._capture, "capture_supported": bool(self.recorder or self._sync_clips),
                "settings_lost": self._settings_lost(), "rescue": self.flag("rescue")["value"],
                "clipboard": self.clips is not None, "lang": s.ui_lang or "en", "ai_enabled": s.ai_enabled,
                "provider": s.ai_provider, "diary_model": s.diary_model, "skip_login": s.skip_login,
                "theme": s.theme if s.theme in THEMES else "system", "auto_todos": s.auto_todos,
                "font": s.font_size if s.font_size in FONTS else "m", "shortcuts": _keys_of(s.shortcuts),
                "quick_limit": s.quick_limit, "quick_full": s.quick_full, "quick_clear": s.quick_clear,
                "capture_every": s.capture_every, "cloud_auto": s.cloud_auto,
                **{k: getattr(s, k) for k in PACE_PREFS}, "suits": self._suits()}

    def _suits(self) -> dict:
        """12-11: the choices that suit this PC (advice.py), looked at once a minute at most."""
        from . import advice
        at, val = getattr(self, "_suits_at", (0.0, {}))
        if time.time() - at > 60:
            try:
                f = advice.facts(Path(self.data_dir))
                val = {**advice.suggest(f), "_pc": f}
            except Exception as e:
                print(f"[advice] {e}")
                val = {}
            self._suits_at = (time.time(), val)
        return val

    def set_settings(self, body: dict) -> dict:
        with self._settings_lock:
            return self._apply_settings(body)

    def _apply_settings(self, body: dict) -> dict:
        from .diary import LANGS
        from .privacy import save_settings
        s = self._settings()
        lang = s.ui_lang
        if body.get("lang") in LANGS:
            s.ui_lang = body["lang"]
        if isinstance(body.get("diary_model"), str):
            account = self._me_real()
            choice = body["diary_model"]
            if account.get("plan") in ("pro", "max") and (not choice or any(
                    m["id"] == choice and not m.get("locked") for m in account["models"])):
                s.diary_model = choice
        if type(body.get("ai_enabled")) is bool:
            s.ai_enabled = body["ai_enabled"]
            if not s.ai_enabled:
                s.hint_member = ""
        if type(body.get("hint_member")) is bool:
            if body["hint_member"]:
                m = self._me_real()
                if (not s.ai_enabled or self._preview() or not m.get("signed_in") or
                        m.get("user") != body.get("owner") or m.get("why") != "paid" or
                        m.get("plan") not in ("pro", "max")):
                    return {"error": "not_paid"}
                s.hint_member = self._hint_key(m["user"])
            else:
                s.hint_member = ""
        if isinstance(body.get("skip_login"), bool):
            s.skip_login = body["skip_login"]
        if body.get("theme") in THEMES:
            s.theme = body["theme"]
        if isinstance(body.get("auto_todos"), bool):
            s.auto_todos = body["auto_todos"]
        if body.get("font") in FONTS:
            s.font_size = body["font"]
        from .privacy import CAPTURE_EVERY
        if body.get("capture_every") in CAPTURE_EVERY:
            s.capture_every = body["capture_every"]
        if isinstance(body.get("cloud_auto"), bool):
            s.cloud_auto = body["cloud_auto"]
        for k, allowed in PACE_PREFS.items():              # 12-10: Settings > Smooth
            v = body.get(k)
            if v in allowed and type(v) is type(allowed[0]):
                setattr(s, k, v)
        for name in ("quick_clear", "quick_full"):
            if isinstance(body.get(name), bool):
                setattr(s, name, body[name])
        if body.get("quick_limit") in (3, 5, 7):
            s.quick_limit = int(body["quick_limit"])
        before = s.shortcuts
        if isinstance(body.get("shortcut"), dict):
            # Both settings windows can be open. Merge just the edited action
            # under _settings_lock so neither overwrites the other's changes.
            from .hotkey import valid_shortcut_edit
            edit = body["shortcut"]
            action, value = edit.get("action"), edit.get("value")
            if (not isinstance(action, str) or not action.isalnum() or len(action) > 24
                    or "value" not in edit or (value is not None and
                    (not isinstance(value, str) or len(value) > 32))):
                raise ValueError("shortcut_conflict")
            keys = _keys_of(before)
            if value is None:
                keys.pop(action, None)
            else:
                keys[action] = value
            s.shortcuts = json.dumps(keys)
            if len(keys) > 40 or not valid_shortcut_edit(s.shortcuts, action, mac=sys.platform == "darwin"):
                raise ValueError("shortcut_conflict")
        elif isinstance(body.get("shortcuts"), dict):      # {action: "Ctrl+K"}; "" = no shortcut
            keys = {str(k)[:24]: str(v)[:32] for k, v in list(body["shortcuts"].items())[:40]}
            s.shortcuts = json.dumps(keys)
        save_settings(self.data_dir, s)
        clips = self.clips
        if before != s.shortcuts and clips:
            clips.update_shortcuts(s.shortcuts)
        if lang != s.ui_lang and self.recorder:
            self.recorder.language_changed()       # the tray's right-click menu
        self._me = None
        return self.settings()

    # ---- what used to be in the tray menu (12-04): recording, backup, troubleshooting ----------
    # ---- "how are we doing?" (12-04): asked rarely, and never again once answered ------------
    def rating_status(self, now: float | None = None) -> dict:
        """Due only for someone who has really used it: 7+ days with recordings, the first
        10+ days ago. Then at most every RATE_GAP days, RATE_TIMES times, and never again
        after a rating or "don't ask again"."""
        now = now or time.time()
        with self.store.lock:
            done = self.store.get_meta("rate_done")
            asked = float(self.store.get_meta("rate_asked_at") or 0)
            times = int(self.store.get_meta("rate_times") or 0)
            first = self.store.conn.execute("SELECT MIN(ts) FROM captures").fetchone()[0]
            days = self.store.conn.execute(
                "SELECT COUNT(DISTINCT date(ts, 'unixepoch', 'localtime')) FROM captures").fetchone()[0]
        due = (not done and times < RATE_TIMES and days >= RATE_MIN_DAYS and first is not None
               and now - first >= RATE_AFTER * 86400 and now - asked >= RATE_GAP * 86400)
        return {"due": bool(due)}

    def rating_answer(self, body: dict) -> dict:
        action = body.get("action")
        with self.store.lock:
            if action == "shown":                       # counted as asked the moment it shows
                self.store.set_meta("rate_asked_at", str(time.time()))
                self.store.set_meta("rate_times", str(int(self.store.get_meta("rate_times") or 0) + 1))
            elif action == "never":
                self.store.set_meta("rate_done", "never")
        if action == "rated":
            stars = body.get("rating")
            if stars not in (1, 2, 3, 4, 5):
                raise ValueError("rating 1-5")
            r = self._send_feedback({
                "kind": "feedback", "rating": stars, "topic": "rating",
                "contact": body.get("contact", ""), "text": str(body.get("text", ""))[:2000]})
            if r.get("error"):
                return r
            with self.store.lock:
                self.store.set_meta("rate_done", "rated")
        return {"ok": True}

    def add_problem(self, body: dict) -> dict:
        from .redact import redact_report
        p = {"time": time.time(), "where": redact_report(str(body.get("where", "")))[:60],
             "message": redact_report(str(body.get("message", "")))[:600]}
        self.problems.appendleft(p)
        print("[page] problem")
        return {"ok": True}

    def problem_list(self) -> dict:
        return {"problems": list(self.problems)}

    def system(self) -> dict:
        from . import hotkey
        from .tray import autostart_enabled
        s = self._settings()
        try:
            auto = autostart_enabled()
        except Exception:
            auto = None
        rec = self.recorder.state() if self.recorder else None
        mac = None
        if sys.platform == "darwin":                # 12-14: what macOS lets us do (see open_thing)
            try:
                from . import mac_native
                mac = {"screen": mac_native.screen_access(), "accessibility": mac_native.accessibility_trusted()}
            except Exception as e:
                mac = {"error": str(e)}
        return {"recorder": rec, "safe_mode": s.safe_mode, "record_private": s.record_private, "autostart": auto, "mac": mac, "can_autostart": sys.platform in ("win32", "darwin") and auto is not None,
                "recovery": (Path(self.data_dir) / "key.recovery").exists(),
                "backup_folder": s.backup_folder, "cloud": s.cloud_mode == "convenient",
                "data_location": _data_location(self.data_dir),
                "data_dir": str(self.data_dir), "pause_key": dict(hotkey.STATE) if self.recorder else None,
                "quick_key": dict(hotkey.QUICK_STATE) if self.recorder else None,
                "snip_key": dict(hotkey.SNIP_STATE) if (self.recorder or self.snip_service) and sys.platform in ("win32","darwin") else None}

    def set_system(self, body: dict) -> dict:
        from .privacy import save_settings
        # Reject the whole request before applying any change. In particular,
        # a string such as "false" must never enable private-window capture.
        for key in ("safe_mode", "record_private", "paused"):
            if key in body and not isinstance(body[key], bool):
                raise ValueError(f"{key} must be a boolean")
        if "safe_mode" in body or "record_private" in body:
            s = self._settings()
            if "safe_mode" in body:
                s.safe_mode = body["safe_mode"]
            if "record_private" in body:
                s.record_private = body["record_private"]
            save_settings(self.data_dir, s)         # the recorder notices the file change itself
        if "autostart" in body:
            from .tray import set_autostart
            set_autostart(bool(body["autostart"]))
        if "paused" in body and self.recorder:
            self.recorder.pause(body["paused"])
        return self.system()

    def open_thing(self, body: dict) -> dict:
        """Open the data folder or the log in Explorer / Notepad (this PC only)."""
        import os
        what = body.get("what")
        path = {"folder": Path(self.data_dir), "log": Path(self.data_dir) / "deskmemory.log"}.get(what)
        if what in ("phoneSync", "phoneSyncReceived"):
            path = self.phone().open_folder(what)
        if sys.platform == "darwin" and what in ("mac_screen", "mac_accessibility", "mac_reminders", "mac_calendar"):
            from . import mac_native                # 12-14: the System Settings pane to allow it
            if what == "mac_screen" and not mac_native.screen_access():
                mac_native.screen_access(ask=True)   # macOS's own prompt adds us to the list
            mac_native.open_privacy(what[4:])
            return {"ok": True}
        if path is None:
            raise ValueError("folder or log")
        if not path.exists():
            return {"error": "There is no log yet." if what == "log" else "The data folder is missing."}
        from .osopen import open_path
        open_path(path)                     # 12-14: Finder on the Mac (os.startfile is Windows-only)
        return {"ok": True}

    def backup_now(self) -> dict:
        s = self._settings()
        busy = self._busy()
        if busy:
            return busy
        try:
            if s.backup_folder:
                from . import backup
                r = backup.auto_backup(self.store, self.data_dir, Path(self.data_dir) / "screenmemory.db", s)
                return {"ok": True, "where": str(r["path"]), "mb": round(r["bytes"] / 1e6)}
            if s.cloud_mode == "convenient":
                from . import cloud
                cloud.cloud_backup(self.store, self.data_dir, Path(self.data_dir) / "screenmemory.db", s, gentle=False)
                return {"ok": True, "where": "Google Drive"}
        except Exception as e:                          # a full disk, no network...
            from . import jobs
            if isinstance(e, jobs.Busy):
                return {"error": "busy", "busy_with": e.what}
            diagnostics.record(self.data_dir, "backup", e, store=self.store)
            return {"error": f"{type(e).__name__}: {e}"}
        return {"error": "no_backup_place"}

    def setup_recovery(self) -> dict:
        from .tray import open_terminal
        open_terminal("python -m deskmemory recovery")
        return {"ok": True}

    def _ai_ok(self, opening: bool = False) -> bool:
        """May the app use AI right now? (12-08) AI is on and set up, and, through our server,
        the plan includes AI (welcome / Pro; the free plan doesn't). Own key: always.
        Can't reach the server: say yes, and let the server answer (402) if not."""
        st = self._settings()
        if not (st.ai_enabled and st.ai_provider):
            return False
        if st.ai_provider != "relay":
            from . import ask
            return ask.load_ai_key(self.data_dir, ask.AI_KEY_FILE) is not None
        m = self.me(opening=opening)
        if _pending_gift(m) or (m.get("preview") and _pending_gift(self._me_real(opening=opening))):
            return False
        if m.get("error"):
            return True
        if m.get("plan") == "welcome" and m.get("diary_until") and m["diary_until"] <= time.time():
            return False
        return bool(m.get("signed_in")) and m.get("ai", True) is not False

    def _signin_needed(self, opening: bool = False) -> bool:
        """AI is off only because nobody is signed in (or the sign-in has expired)."""
        st = self._settings()
        if st.ai_provider != "relay":
            return False
        if not st.ai_enabled:
            from . import ask
            return not ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        m = self.me(opening=opening)
        return not m.get("signed_in") and not m.get("error")

    def _no_ai(self, why: str) -> str:
        """Why AI can't answer, for the page: "signin" when nobody is signed in (it shows a sign-in button)."""
        from . import ask
        s = self._settings()
        if s.ai_provider == "relay" and not ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE):
            return "signin"
        if not s.ai_enabled:
            return "ai_disabled"
        return why

    def _preview(self) -> str:
        with self.store.lock:
            return self.store.get_meta("dev:preview") or ""

    GIFT_FRESH_DAYS = 7   # a computer counts as newly installed for this long after its first screenshot

    def gift_fresh(self, now: float | None = None) -> bool:
        """12-10: the "sign in to claim your gift" invitation is for new installs only.

        Shown while this computer has never had anyone signed in and DeskMemory was
        installed recently (first screenshot under GIFT_FRESH_DAYS ago). Once anyone
        signs in, it never comes back, even after signing out, so a returning user
        isn't promised a gift their account can't get."""
        from .uploads import UPLOAD_APP
        now = time.time() if now is None else now
        with self.store.lock:
            if self.store.get_meta("acct:ever") == "1":
                return False
            (first,) = self.store.conn.execute(
                "SELECT MIN(ts) FROM captures WHERE app IS NOT ?", (UPLOAD_APP,)).fetchone()
        return first is None or now - first < self.GIFT_FRESH_DAYS * 86400

    def me(self, *, fresh=False, opening=False) -> dict:
        p = self._preview()
        real = self._me_real(fresh=fresh, opening=opening)
        if real.get("signed_in") or real.get("has_token"):
            with self.store.lock:
                if self.store.get_meta("acct:ever") != "1":
                    self.store.set_meta("acct:ever", "1")    # someone signed in here: no more guest gift
        real["gift_fresh"] = self.gift_fresh()
        out = _preview_me(p, real) if p else dict(real)
        with self.store.lock:
            out["can_preview"] = self.store.get_meta("dev:admin") == "1"
        out["preview"] = p
        return out

    def set_preview(self, body: dict) -> dict:
        """12-09: an admin switches what the window shows (View as). Only the page changes:
        the server still decides what this account may really use."""
        state = str(body.get("state", "off"))
        with self.store.lock:
            if state != "off" and self.store.get_meta("dev:admin") != "1":   # turning it off: anyone
                raise PermissionError("admins only")
            if state not in VIEW_AS:
                raise ValueError("state")
            self.store.set_meta("dev:preview", "" if state == "off" else state)
        return self.me()

    def _me_known(self, session: bytes, info: dict | None = None, forget: bool = False) -> dict | None:
        """What the server said about this account last time, also before DeskMemory was started again."""
        with self.store.lock:
            saved = self.store.get_meta("acct:last") or ""
            text = json.dumps([session.hex(), info]) if info else "" if forget else saved
            if text != saved:
                self.store.set_meta("acct:last", text)
        try:
            owner, info = json.loads(text)
        except ValueError:
            return None
        return info if owner == session.hex() else None

    def _me_real(self, *, fresh=False, opening=False) -> dict:
        """Who is signed in, the plan and the models it allows (from the relay).
        opening (12-25): the window doesn't wait for the server, which can take seconds. It gets the last
        answer, marked "old", and asks again by itself (catchUp in index.html). The server still decides
        what the account may do."""
        from . import ask
        s = self._settings()
        base = {"login": self.login_state, "ai_enabled": s.ai_enabled,
                # signed in on this PC, even when the server can't be reached right now:
                # then the app opens normally instead of sending you to the sign-in window
                "has_token": (Path(self.data_dir) / ask.RELAY_TOKEN_FILE).exists()}
        if s.ai_provider != "relay":
            has_key = ask.load_ai_key(self.data_dir, ask.AI_KEY_FILE) is not None
            return {**base, "signed_in": False, "own_key": has_key, "ai": has_key,
                    "models": [{"id": "auto"}] + ([{"id": s.ai_model}] if has_key and s.ai_model
                                                  and s.ai_model != "auto" else [])}
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if not token:
            return {**base, "signed_in": False}
        session = hashlib.sha256(f"{s.ai_relay_url}\0{token}".encode()).digest()
        cached = self._me
        if not fresh and cached and time.time() - cached[0] < 60 and cached[1] == session:
            info = cached[2]
        elif opening and not fresh and (info := self._me_known(session)):
            base["old"] = True
            if 0 < (info.get("resets_at") or 0) <= time.time():     # those Credits were for a time that is over
                info = {**info, "points_used": 0, "resets_at": None}
        else:
            try:
                info = ask.RelayProvider(s.ai_relay_url, token).me()
            except ask.ProviderError as e:
                if getattr(e, "code", None) == 401:      # the server no longer accepts this sign-in
                    self._me_known(session, forget=True)
                    return {**base, "signed_in": False, "expired": True}
                return {**base, "signed_in": False, "error": str(e)}
            if token != ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE):
                return {**base, "signed_in": False, "error": "session_changed"}
            self._me = (time.time(), session, info)
            self._me_known(session, info)
        offered = None                            # the apps where the AI may look (connect.py). "more_apps": those that 1.0.8 doesn't hear of
        if isinstance(info.get("apps"), list):
            offered = self._offered = info["apps"] + (info.get("more_apps") or [])
        allowed = info.get("models") or []
        everything = info.get("all_models") or {}
        def price(m):
            rate = everything[m] or {}
            return (rate.get("usd_per_m_in", rate.get("relative", float("inf"))),
                    rate.get("usd_per_m_out", 0))

        ordered = sorted(everything, key=price)
        if info.get("plan") not in ("welcome", "pro", "max"):
            allowed = [m for m in ordered if m in allowed][:1]
        # Plans and saved choices keep a model's id when the server moves it on to a newer version. That one
        # is asked, and shown.
        newer = info.get("newer_models") if isinstance(info.get("newer_models"), dict) else {}
        models = [{"id": m, "locked": m not in allowed, "needs": (everything[m] or {}).get("plan") or "pro",
                   **({"name": newer[m]} if isinstance(newer.get(m), str) else {})} for m in ordered]
        admin, web = bool(info.get("admin")), info.get("web")
        with self.store.lock:                     # remembered, so View as stays while previewing "signed out"
            if (self.store.get_meta("dev:admin") == "1") != admin:
                self.store.set_meta("dev:admin", "1" if admin else "")
                if not admin:
                    self.store.set_meta("dev:preview", "")
        return {**base, "signed_in": True, "user": info.get("user"), "plan": info.get("plan"),
                "max_size": info.get("max_size"), "product": info.get("product"),
                "ai": info.get("ai", bool(allowed)),     # False: free plan, AI features show "Pro"
                "why": info.get("why"), "plan_until": info.get("plan_until"),
                "intro_eligible": info.get("intro_eligible"), "billing_cycle": info.get("billing_cycle", "month"),
                "points_used": info.get("points_used"), "points_limit": info.get("points_limit"),
                "points_days": info.get("points_days"), "points_days_next": info.get("points_days_next"),
                "resets_at": info.get("resets_at"), "diary_used": info.get("diary_used"),
                "diary_resets_at": info.get("diary_resets_at"), "diary_until": info.get("diary_until"),
                "cancels": bool(info.get("cancels")), "next_plan": info.get("next_plan"),
                "last_upgrade": info.get("last_upgrade"),
                "pack_review": info.get("pack_review") is True,
                "reload": info.get("reload") if isinstance(info.get("reload"), dict) else None,
                "reset": info.get("reset") if isinstance(info.get("reset"), dict) else None,
                "billing_until": info.get("billing_until"), "payment_pending": bool(info.get("payment_pending")),
                "pending_to": info.get("pending_to"), "payment_failed": bool(info.get("payment_failed")),
                "dup_refund_pending": bool(info.get("dup_refund_pending")), "dup_refund": info.get("dup_refund") or 0,
                "lesson_left": info.get("lesson_left") or 0,
                "credits": info.get("credits") or 0, "credits_until": info.get("credits_until"),
                "memory": info.get("memory"),       # 12-09: the account already has a memory (key, last upload)
                "welcome": info.get("welcome") or {"pending": False},
                "diary_limit": info.get("diary_limit"),
                "diary_budget_reached": info.get("diary_budget_reached") is True,
                "per": info.get("per"), "models": models,
                "auto_model": info.get("assistant_model") or info.get("auto_model", ""),
                "chat": info.get("chat") if isinstance(info.get("chat"), dict) else None,     # conversation.py
                "team": info.get("team") if isinstance(info.get("team"), dict) else None,     # team.py
                # how much one question may look up online
                "web": web if isinstance(web, dict) and all(type(web.get(k)) is int for k in ("searches", "pages")) else None,
                "apps": offered,
                "features": [f for f in info.get("features") or [] if isinstance(f, str)],
                "admin": bool(info.get("admin"))}

    # ---- the server no longer accepts this computer's sign-in (12-25) ---------------------------
    # It ends after 90 days without use, or when the password is changed on another computer. Backups and AI wait
    # for the user then, and nobody would notice: the corner of the screen and the speaker say it, once.
    def _signin_id(self) -> str:
        """Different for every sign-in, "" when signed out. The token stays closed: the backup page asks often."""
        from . import ask
        try:
            st = (Path(self.data_dir) / ask.RELAY_TOKEN_FILE).stat()
        except OSError:
            return ""
        return f"{st.st_mtime_ns}:{st.st_size}"

    def _signin_over(self) -> bool:
        """Still true after a restart, before the server has been asked again."""
        mine = self._signin_id()
        with self.store.lock:
            return bool(mine) and self.store.get_meta("signin:over") == mine

    def _signin_refused(self) -> None:
        mine, s = self._signin_id(), self._settings()
        if not mine:
            return
        self._me = None
        self._me_known(b"", forget=True)
        backup = s.cloud_mode == "convenient"
        with self.store.lock:
            told = self.store.get_meta("signin:over") == mine
            if not told:
                self.store.set_meta("signin:over", mine)
                self.notice_op({"op": "add", "kind": "expired", "args": ["backup"] if backup else []})
        if not told:
            title, *body = SIGNIN_OVER.get(s.ui_lang) or SIGNIN_OVER["en"]
            self._corner("expired", title, body[0] if backup else body[1])

    def _signin_settled(self) -> None:
        """Signed in again, or out on purpose: the note goes, and the backup needn't sit out its hour."""
        from . import cloud
        with self.store.lock:
            if self.store.get_meta("signin:over"):
                self.store.set_meta("signin:over", "")
                self.store.set_meta(cloud.RETRY_AT, "")
                self.store.set_meta("notices", json.dumps([x for x in self._notices_raw() if x["kind"] != "expired"]))
        self._corners.pop("expired", None)

    @staticmethod
    def _version_of(account: dict, model: str) -> str:
        """The version the server offers now for a model the user picked."""
        return next((m["name"] for m in account.get("models") or [] if m.get("id") == model and m.get("name")), model)

    # ---- Local usage toward the welcome gift includes time before sign-in. ----
    WELCOME_GAP = 120   # a gap between screenshots counts as use up to this many seconds

    def welcome_progress(self, now: float | None = None, *, visible: bool = False) -> dict:
        """Count recorded time plus visible window use outside the recording intervals.

        Local heartbeats supply no duration. Ignore long gaps (sleep or hidden
        window), and count overlapping windows and recording only once.
        """
        from .uploads import UPLOAD_APP
        secs, prev = 0.0, None
        with self.store.lock:
            now = time.time() if now is None else now
            # Imported photos carry their original timestamps, sometimes years ago.
            for (ts,) in self.store.conn.execute(
                    "SELECT ts FROM captures WHERE ts <= ? AND app IS NOT ? ORDER BY ts", (now, UPLOAD_APP)):
                if prev is not None:
                    secs += min(max(0.0, ts - prev), self.WELCOME_GAP)
                prev = ts
                if secs >= 3600:
                    break
            if prev is not None and secs < 3600:
                secs += min(max(0.0, now - prev), self.WELCOME_GAP)
            extra = float(self.store.get_meta("gift:window_seconds") or 0)
            if visible:
                last, self._gift_seen = self._gift_seen, now
                if last is not None and 0 < now - last <= 3 and secs + extra < 3600:
                    covered = prev + self.WELCOME_GAP if prev is not None else last
                    self._gift_unsaved += max(0.0, now - max(last, covered))
                # Persist the last partial batch at unlock, when heartbeats stop.
                unlock = secs + extra < WELCOME_AFTER_MIN * 60 <= secs + extra + self._gift_unsaved
                if self._gift_unsaved >= 10 or unlock:
                    extra += self._gift_unsaved
                    self.store.set_meta("gift:window_seconds", str(extra))
                    self._gift_unsaved = 0.0
            secs += extra + self._gift_unsaved
        return {"minutes": round(secs / 60, 3), "seconds": int(secs),
                "next_ms": round(1000 * (1 - secs % 1))}

    def flush_gift_time(self) -> None:
        with self.store.lock:
            if self._gift_unsaved:
                saved = float(self.store.get_meta("gift:window_seconds") or 0)
                self.store.set_meta("gift:window_seconds", str(saved + self._gift_unsaved))
                self._gift_unsaved = 0.0

    def pc_id(self) -> str:
        """12-11: one id for this computer that a new data folder or another e-mail doesn't
        change (Windows' MachineGuid; else /etc/machine-id; else the app's own device id).
        Only a hash leaves the PC: the server keeps one welcome gift per computer."""
        raw = ""
        if sys.platform == "win32":
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                    winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                    raw = str(winreg.QueryValueEx(k, "MachineGuid")[0])
            except OSError:
                raw = ""
        elif sys.platform == "darwin":              # 12-14: the Mac's hardware UUID
            try:
                import re
                import subprocess
                out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                                     capture_output=True, text=True, timeout=5).stdout
                m = re.search(r'"IOPlatformUUID" = "([^"]+)"', out)
                raw = m.group(1) if m else ""
            except (OSError, subprocess.SubprocessError):
                raw = ""
        if not raw:
            for f in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                try:
                    raw = Path(f).read_text().strip()
                except OSError:
                    continue
                if raw:
                    break
        if not raw:
            from . import cloud
            with self.store.lock:
                raw = "dev:" + cloud.device(self.store)[0]
        return hashlib.sha256(("deskmemory-pc:" + raw).encode()).hexdigest()

    def learned(self, tool):
        if tool == "luck":
            with self.store.lock:
                return self.store.get_meta("luck:first") == "pending"
        if tool == "clip":
            return bool(self.clips and self.clips.history.prefs.get("learned") == "1")
        if tool != "snip":
            return False
        if (self.data_dir / "snip.used").exists():
            return True
        if not hasattr(self, "_prior_snip"):
            with self.store.lock:
                self._prior_snip = bool(self.store.conn.execute(
                    "SELECT 1 FROM captures WHERE app='DeskMemory.Snip' LIMIT 1").fetchone())
        return self._prior_snip

    def lesson(self, tool):
        if not self.learned(tool):
            return {"claimed": False, "why": "incomplete"}
        # Never send copied content or a screenshot as proof.
        result = self._relay_post("/v1/lesson", {"tool": tool, "pc": self.pc_id()})
        if tool == "luck" and (result.get("claimed") or result.get("why") in ("already", "ineligible")):
            with self.store.lock:
                self.store.set_meta("luck:first", "done")
        if result.get("claimed") or result.get("why") == "already":
            self._me = None
        return result

    _hint_words = {
        "homework": ("homework", "assignment", "作业", "作業"),
        "study": ("lecture", "syllabus", "coursework", "study", "学习", "學習", "课程", "課程", "课件", "課件", "复习", "複習"),
        "code": ("python", "javascript", "typescript", "traceback", "debug", "编程", "程式碼"),
        "meeting": ("agenda", "meeting notes", "会议纪要", "會議紀要"),
        "sheet": ("excel", "spreadsheet", "worksheet", "电子表格", "試算表"),
        "recipe": ("recipe", "ingredients", "食谱", "食譜", "食材"),
        "math": ("math", "数学", "數學"), "calculus": ("calculus", "微积分", "微積分"),
        "physics": ("physics", "物理"), "chemistry": ("chemistry", "化学", "化學"),
        "biology": ("biology", "生物"), "writing": ("essay", "写作", "寫作"),
        "presentation": ("powerpoint", "slides", "演示文稿", "簡報"),
        "interview": ("interview", "面试", "面試"), "resume": ("resume", "简历", "履歷"),
        "design": ("figma", "design", "设计", "設計"), "travel": ("flight", "航班"),
        "project": ("project", "项目", "專案"), "reading": ("chapter", "章节", "章節"),
        "schedule": ("schedule", "日程"), "statistics": ("statistics", "统计学", "統計學"),
        "python": ("python",), "javascript": ("javascript",), "typescript": ("typescript",),
        "excel": ("excel",), "lecture": ("lecture",), "assignment": ("assignment",),
    }

    @staticmethod
    def _sensitive_screens(texts):
        return any(re.search(
                r"password|passcode|verification code|bank account|medical record|patient id|"
                r"密码|密碼|验证码|驗證碼|银行卡|銀行卡|病历|病歷", t) for t in texts)

    @staticmethod
    def _hint_key(owner):
        return hashlib.sha256(owner.encode()).hexdigest()

    def _hint_tags(self, since, now, first):
        """Reduce recent activity to repeated, non-personal vocabulary on device."""
        from .uploads import UPLOAD_APP
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT id,ts FROM captures WHERE ts>? AND ts<=? AND app IS NOT ? ORDER BY ts DESC LIMIT 4000",
                (since, now, UPLOAD_APP)).fetchall()
            if len(rows) < 2 or now - rows[0][1] > 600:
                return []
            if not first and sum(min(a[1] - b[1], self.WELCOME_GAP) for a, b in zip(rows, rows[1:])) < 600:
                return []
            texts = [self.store.capture_text(row[0])[:8000].lower() for row in rows[:24]]
        if self._sensitive_screens(texts):
            return []
        tags = []
        for topic, words in self._hint_words.items():
            pattern = re.compile("|".join(r"\b" + w + r"\b" if w.isascii() else w for w in words))
            count = sum(bool(pattern.search(text)) for text in texts)
            if count >= 2 and count * 4 >= len(texts):
                tags.append((count, topic))
        return [tag for _, tag in sorted(tags, reverse=True)[:8]]

    def suggestions(self, body):
        from . import cloud
        owner = body.get("owner")
        if not isinstance(owner, str) or not owner or self._preview():
            return {}
        cfg = self._settings()
        if cfg.ai_provider != "relay":
            return {}
        me = self._me_real()
        if not me.get("signed_in") or me.get("user") != owner:
            return {}
        key = self._hint_key(owner)
        lang = body.get("lang")
        if lang not in ("en", "zh-Hans", "zh-Hant"):
            return {}
        now = time.time()
        since = consent.since(self.data_dir)
        with self.store.lock:
            if self.store.get_meta(cloud.OWNER) not in (None, "", owner):
                return {}
            state = json.loads(self.store.get_meta("suggestions") or "{}")
        if state.get("owner") != key:
            state = {"owner": key}
        pairs = state.get("pairs", []) if state.get("lang") == lang else []
        cached = {"pairs": pairs, "member": cfg.hint_member == key}
        if not since or not cfg.ai_enabled or body.get("refresh") is not True:
            return cached
        gift = (me.get("welcome") or {}).get("gift_until") or 0
        if gift > now:
            source = "gift"
        elif (cfg.hint_member == key and me.get("plan") in ("pro", "max") and me.get("why") == "paid"
              and (me.get("plan_until") or 0) > now and (me.get("points_limit") or 0) >
              (me.get("points_used") or 0) + (me.get("lesson_left") or 0)):
            source = "member"
        else:
            return cached
        last = state.get("last", 0)
        today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        count = state.get("count", 0) if last >= today else 0
        if count >= 2 or now - last < 14400 or now < state.get("retry", 0):
            return cached
        first = source == "gift" and not last and gift - 30 * 86400 <= now < gift - 30 * 86400 + 600
        tags = self._hint_tags(max(since, last, now - 600 if first else today), now, first)
        if not tags or (set(tags) == set(state.get("tags", [])) and state.get("lang") == lang):
            return cached
        # A second window may already be generating, or Forget may have cleared the cache.
        with self.store.lock:
            current = json.loads(self.store.get_meta("suggestions") or "{}")
            if current.get("owner") == key and current != state:
                return cached
            if not current and last:
                return {}
            state["retry"] = now + 900
            reservation = json.dumps(state)
            self.store.set_meta("suggestions", reservation)
        result = self._relay_post("/v1/suggestions", {"owner": owner, "source": source, "lang": lang, "tags": tags})
        fresh = result.get("pairs")
        if not (isinstance(fresh, list) and len(fresh) == 5 and all(
                isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and 0 < len(x) <= 64
                                                                 for x in pair) for pair in fresh)):
            return cached
        if result.get("points"):
            self._me = None
        with self.store.lock:
            if self.store.get_meta("suggestions") != reservation or consent.since(self.data_dir) != since:
                return {}
            state.update(pairs=fresh, last=now, count=count + 1, lang=lang, tags=tags)
            self.store.set_meta("suggestions", json.dumps(state))
        return {**cached, "pairs": fresh, "charged": bool(result.get("points"))}

    def _gift_example(self, owner: str) -> dict | None:
        """Use recent local OCR only. Never return free-form OCR or window titles."""
        from . import cloud
        from .uploads import UPLOAD_APP
        since = consent.since(self.data_dir)
        if not since:
            return None
        now = time.time()
        with self.store.lock:
            if self.store.get_meta(cloud.OWNER) not in (None, "", owner):
                return None
            rows = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts BETWEEN ? AND ? AND coalesce(app,'') != ?"
                " ORDER BY ts DESC LIMIT 12", (max(since, now - 600), now, UPLOAD_APP)).fetchall()
            texts = [self.store.capture_text(cid)[:8000].lower() for cid, in rows]
        # Only offer a known search term present on multiple screens. Avoid guessing
        # about personal topics, and use the neutral lesson if the activity is mixed.
        if len(texts) < 2 or self._sensitive_screens(texts):
            return None
        topics = {k: self._hint_words[k] for k in ("homework", "study", "code", "meeting", "sheet", "recipe")}
        matches = []
        for topic, terms in topics.items():
            for term in terms:
                pattern = re.compile(r"\b" + term + r"\b" if term.isascii() else term)
                count = sum(bool(pattern.search(t)) for t in texts)
                if count >= 2 and count * 2 > len(texts):
                    matches.append((count, topic, term))
        if not matches:
            return None
        matches.sort(key=lambda item: -item[0])
        count, topic, term = matches[0]
        if any(n == count and other != topic for n, other, _ in matches):
            return None
        return {"topic": topic, "term": term}

    def welcome_claim(self, *, manual: bool = False, owner: str = "") -> dict:
        # Old pages post {} at sign-in. Only a new manual action can claim, and
        # only this local clock decides readiness. Report the threshold alone.
        required = WELCOME_AFTER_MIN * 60
        if manual is not True or self._preview() or self.welcome_progress()["seconds"] < required:
            return {"claimed": False, "why": "not_ready"}
        # A second window may have signed into a different account.
        if not owner or owner != self._me_real().get("user"):
            return {"claimed": False, "why": "account_changed"}
        r = self._relay_post("/v1/welcome/claim", {"pc": self.pc_id(), "manual": True, "used_seconds": required})
        self._me = None                               # the plan just changed
        if isinstance(r, dict) and r.get("claimed") is True:
            r.pop("lesson", None)
            try:
                example = self._gift_example(owner)
                if example:
                    r["lesson"] = example
            except Exception:
                pass  # A local read failure must never undo a successful grant.
        return r if isinstance(r, dict) else {"claimed": False}

    # ---- help: feedback and crash reports (12-03) --------------------------------------------
    def _relay_post(self, path: str, body: dict | None) -> dict:
        from . import crash
        result = crash.relay_post(self.data_dir, path, body)
        if (path.startswith(("/v1/auth/", "/v1/billing/")) and result.get("error")
                and (not result.get("status") or result["status"] >= 500)):
            module = "login" if path.startswith("/v1/auth/") else "billing"
            diagnostics.record(self.data_dir, module, code="service" if result.get("status") else "network")
        return result

    def _feedback_key(self) -> str:
        from . import ask
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE) if s.ai_provider == "relay" else None
        return "feedback:" + hashlib.sha256(f"{s.ai_relay_url}\0{token or ''}".encode()).hexdigest()

    def _local_feedback_usage(self, key: str, now: float) -> dict:
        """Older relays don't expose counts. Count only receipts on this device and session."""
        with self.store.lock:
            data = _keys_of(self.store.get_meta(key))
        day = int(now) // 86400
        used = data.get("used", 0) if data.get("day") == day else 0
        reset_at = (day + 1) * 86400
        wait = max(0, math.ceil(data.get("last", 0) + 60 - now))
        if used >= 3:
            wait = max(wait, math.ceil(reset_at - now))
        return dict(local=True, used=used, limit=3, remaining=max(0, 3 - used),
                    retry_after=wait, reset_at=reset_at)

    def feedback_usage(self) -> dict:
        key = self._feedback_key()
        r = self._relay_post("/v1/feedback/usage", None)
        fields = ("used", "limit", "remaining", "retry_after", "reset_at")
        if (isinstance(r, dict) and not r.get("error")
                and all(type(r.get(k)) is int and r[k] >= 0 for k in fields)
                and r["remaining"] == r["limit"] - r["used"]):
            self._feedback_server_key = key
            return {k: r[k] for k in fields}
        self._feedback_server_key = None
        return self._local_feedback_usage(key, time.time())

    def _send_feedback(self, report: dict) -> dict:
        # Serialize the two entry points without holding a database lock over the network.
        with self._feedback_lock:
            key = self._feedback_key()
            now = time.time()
            usage = self._local_feedback_usage(key, now)
            # When the server supports quotas it owns the clock and the limit (including
            # after a relay upgrade or a change of network for an anonymous user).
            if key != self._feedback_server_key and usage["retry_after"]:
                reason = "feedback_cooldown" if usage["remaining"] else "feedback_limit"
                return dict(error=reason, status=429, retry_after=usage["retry_after"])
            result = submit_report(self._relay_post, report)
            if result.get("ok") is True:
                receipt = dict(day=int(now) // 86400, used=usage["used"] + 1, last=now)
                with self.store.lock:
                    self.store.set_meta(key, json.dumps(receipt))
            return result

    def feedback(self, body: dict) -> dict:
        import platform

        from . import __version__
        text = str(body.get("text", "")).strip()
        rating = body.get("rating")
        if not text and rating not in (1, 2, 3, 4, 5):
            raise ValueError("write something or pick a rating")
        return self._send_feedback({
            "kind": "feedback", "rating": rating if rating in (1, 2, 3, 4, 5) else None,
            "text": text[:4000], "topic": str(body.get("topic", ""))[:40],
            "contact": body.get("contact", ""), "version": __version__,
            "os": f"{platform.system()} {platform.release()}"})

    @staticmethod
    def error_preview(body: dict) -> dict:
        """One rendering for both the local preview and the final, independently cleaned send."""
        import platform
        from . import __version__
        from .redact import redact_report
        def clean(field):
            return redact_report(str(body.get(field, "")))
        detail = clean("detail")[:2000]
        note = clean("note").strip()[:600]
        lines = [x for x in detail.splitlines()[1:] if x.strip()]
        frames = ([f"note: {note[i:i + 150]}" for i in range(0, len(note), 150)][:4]
                  + [x.strip()[:160] for x in lines])[:15]
        return {"kind": "crash", "where": "window:" + clean("where")[:30],
                "type": clean("title")[:80], "message": (detail.splitlines() or [""])[0][:400],
                "frames": frames, "version": __version__, "python": platform.python_version(),
                "os": f"{platform.system()} {platform.release()}"}

    def report_error(self, body: dict) -> dict:
        r = submit_report(self._relay_post, self.error_preview(body))
        return {"sent": r.get("ok") is True and not r.get("error")}

    def crashes(self) -> dict:
        from . import crash
        return {"reports": crash.to_ask(self.data_dir)}     # only kinds not asked about yet

    def crashes_seen(self, body: dict) -> dict:
        from . import crash
        crash.mark_asked(self.data_dir, [str(i) for i in body.get("ids", [])][:50])
        return {"ok": True}

    def send_crashes(self, body: dict) -> dict:
        from . import crash
        return crash.send(self.data_dir, [str(i) for i in body.get("ids", [])][:20], self._relay_post)

    def dismiss_crashes(self, body: dict) -> dict:
        from . import crash
        crash.remove(self.data_dir, [str(i) for i in body.get("ids", [])][:50])
        return {"ok": True}

    def billing(self) -> dict:
        if self._preview():                     # buttons enabled, pointing nowhere real
            demo = "https://example.com/deskmemory-preview"
            sizes = [{"id": size, "times": times, "updates": updates, "days": days, "month": month, "year": year,
                      "each": each, "checkout": demo, "checkout_year": demo}
                     for size, times, updates, days, month, year, each in (
                         (100, 5, 12, 14, "$100", "$1,068", "$89"), (200, 10, 24, 14, "$200", "$2,136", "$178"),
                         (500, 25, 48, None, "$500", "$5,340", "$445"))]
            pro = {"id": "pro20", "month": "$20", "year": "$204", "each": "$17", "checkout": demo, "checkout_year": demo,
                   "intro": True}
            return {"price": "$16.99/month", "pro": pro, "pro_year": demo, "max_year": demo, "intro": True, "checkout": demo, "portal": demo, "max_price": "$100/month",
                    "max_checkout": demo, "max_sizes": sizes, "credits": [{"points": points, "price": price, "url": demo} for points, price in (
                        (2000, "$5"), (8000, "$20"), (20000, "$50"), (40000, "$100"))],
                    "reload": {"packs": [{"points": points, "cents": cents, "price": f"${cents // 100}", "usual": usual}
                                         for points, cents, usual in ((2000, 300, "$5"), (8000, 1200, "$20"),
                                                                      (20000, 3000, "$50"), (40000, 6000, "$100"))],
                               "below": [200, 500, 1000, 2500, 5000], "times": [1, 2, 5, 10]}}
        return self._billing_real()

    # 12-10: one long job at a time. A restore and an account merge both build the same
    # ".restore" folder, turning backup off mid-upload deletes what is being uploaded, and a
    # restart mid-job cuts it off. The page says which job to wait for.
    def _busy_with(self, update: bool = True) -> str | None:
        from . import cloud, jobs
        if self._restore.get("running"):
            return "google" if self._restore.get("step") == "google" else "restore"
        if self._cloud.get("running"):
            return self._cloud.get("kind") or "now"
        # 12-11: what the app does by itself counts too: the automatic upload, clean-up and backup
        if cloud._ONE_AT_A_TIME.locked():
            return "auto_upload"
        if jobs.running():
            return jobs.running()
        if update and getattr(self, "_upd", None) and self._upd.snapshot()["phase"] in ("downloading", "checking", "installing"):
            return "update"
        return None

    def _stop_auto_upload(self) -> dict | None:
        """12-11: before cloud backup goes off (off, sign out, delete the account): stop an
        automatic upload that's running (it may be waiting hours for a game to end), so no new
        copy lands in Drive after. Another job still running: {"error": "busy", ...}."""
        from . import cloud
        busy = self._busy()
        if busy and busy["busy_with"] == "auto_upload":
            cloud.stop_running()
            busy = self._busy()
        return busy

    def _busy(self) -> dict | None:
        what = self._busy_with()
        return {"error": "busy", "busy_with": what} if what else None

    def _claim(self, which: str, state: dict) -> dict | None:
        """Start a job (which = "_cloud" | "_restore"), or say which one is still running.
        An automatic upload doesn't stop a cloud job: that one queues behind it (cloud_backup)."""
        with self._job_lock:
            busy = self._busy()
            if busy and busy["busy_with"] == "auto_upload" and which == "_cloud":
                busy = None
            if busy is None:
                setattr(self, which, state)
            return busy

    # ---- cloud backup from the window (12-09; before: only `deskmemory cloud on`) --------------
    def cloud_status(self) -> dict:
        """12-11: the page polls this for a job's progress bar every second or so. A merge holds
        the database for minutes, so this never waits for it: the database part is the last one
        read, and the job's progress is always fresh."""
        from . import cloud
        s = self._settings()
        if self.store.lock.acquire(timeout=0.3):
            try:
                last = self.store.get_meta(cloud.LAST_CLOUD)
                size = self.store.get_meta("cloud_last_bytes")
                full = self.store.get_meta(cloud.FULL_AT)
                dev, dev_name = cloud.device(self.store)
                behind = self.store.get_meta("acct_behind") == "1"
                expired = self._signin_over()
                try:
                    st = self.storage()
                    estimate = int(st.get("drive_files", st.get("shots_key", 0)) + st.get("data", 0))
                except Exception:
                    estimate = None
            finally:
                self.store.lock.release()
            self._cloud_seen = {"last": float(last) if last else None, "device": dev, "device_name": dev_name,
                                "behind": behind, "expired": expired,
                                "full": bool(full) and (not last or float(full) > float(last)),
                                "last_bytes": int(size) if size else None, "estimate": estimate}
        seen = getattr(self, "_cloud_seen", None) or {"last": None, "device": "", "device_name": "", "behind": False,
                                                      "expired": False, "full": False, "last_bytes": None, "estimate": None}
        return {"on": s.cloud_mode == "convenient", "drive": (Path(self.data_dir) / cloud.REFRESH_FILE).exists(), **seen,
                "busy": bool(self._cloud.get("running")), "step": self._cloud.get("step"), "kind": self._cloud.get("kind"),
                "error": self._cloud.get("error"), "detail": self._cloud.get("detail"), "done": self._cloud.get("done"),
                "full_upload": self._cloud.get("full_upload", False), "canceling": bool(self._cloud.get("cancel")),
                "result": self._cloud.get("result"), **_progress(self._cloud),
                "wait_for": self._waiting_for() if self._cloud.get("phase") == "wait" else None}

    def _cloud_why(self, e: Exception) -> str:
        from . import cloud, drive
        reason = Api._classify_cloud_error(e)
        if self is not None and (isinstance(e, (drive.DriveError, cloud.NoDrive))
                                 or reason in {"publish_unavailable", "identity_unavailable", "offline", "failed"}):
            codes = {"publish_unavailable": "service", "identity_unavailable": "service", "offline": "network"}
            diagnostics.record(self.data_dir, "backup", e, code=codes.get(reason), store=getattr(self, "store", None))
        return reason

    @staticmethod
    def _classify_cloud_error(e: Exception) -> str:
        from . import cloud, drive
        if isinstance(e, cloud.PublishUnavailable):
            return "publish_unavailable"
        if isinstance(e, cloud.AccountMismatch):
            return "account_mismatch"
        if isinstance(e, cloud.IdentityUnavailable):
            return "identity_unavailable"
        if isinstance(e, cloud.NewerMemory):
            return "behind"
        if isinstance(e, cloud.Stopped):
            return "stopped"
        if isinstance(e, cloud.LowSpace):
            return "drive_low"
        text = str(e)
        if text.startswith("Drive backup incomplete"):
            return "incomplete"
        if isinstance(e, drive.DriveError):
            hint = {"auth": "signin", "permission": "need_drive", "network": "offline",
                    "timeout": "offline", "storage": "drive_full"}.get(e.reason)
            if hint:
                return hint
        if drive.is_full(e):
            return "drive_full"
        if "not enough free disk space" in text:          # 12-11: this PC's disk (jobs.need_room)
            return "disk_full"
        if "wasn't allowed" in text or "access_denied" in text:
            return "denied"
        if "no Drive permission" in text or "insufficient authentication scopes" in text.lower() or "insufficientPermissions" in text:
            return "need_drive"
        if " 409" in text:
            return "other_pc"
        if "can't reach" in text or "timed out" in text.lower():
            return "offline"
        if "sign in" in text.lower():
            return "signin"
        return "failed"

    def cloud_on(self) -> dict:
        """Turn on cloud backup: Google asks for the hidden backup folder (in the browser), the
        key goes to our server, then the first backup. In the background; the page polls."""
        import threading
        busy = self._claim("_cloud", {"running": True, "kind": "on", "step": "google", "error": None, "done": False, "result": None})
        if busy:
            return busy

        def work() -> None:
            from . import ask, cloud, login
            from .privacy import save_settings
            st = self._cloud
            was = None
            try:
                s = self._settings()
                token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
                if not token or not s.ai_relay_url:
                    raise cloud.CloudError("sign in first")
                if not s.google_client_id:                     # signed in with email: ask the server
                    cfg = login._json(f"{s.ai_relay_url.rstrip('/')}/v1/config")
                    s.google_client_id = cfg.get("google_client_id", "")
                    s.google_client_secret = cfg.get("google_client_secret", "")
                    save_settings(self.data_dir, s)
                if not cloud.has_drive(self.data_dir, s):      # none yet, or only the sign-in one (12-10)
                    cloud.save_google(self.data_dir, login.drive_consent(s.google_client_id, s.google_client_secret))
                was = s.cloud_mode
                s.cloud_mode = "convenient"
                save_settings(self.data_dir, s)
                with diagnostics.observe_drive(self.data_dir, self.store):
                    self._link(st)
                st["done"] = True
            except Exception as e:                              # noqa: BLE001 (said on the page)
                st["error"] = "stopped" if isinstance(e, JobStopped) else self._cloud_why(e)
                st["detail"] = "" if isinstance(e, JobStopped) else _short_error(e)
                print(f"[cloud] turning on: {e}")
                # 12-10: it didn't work, so it isn't on: the card said "On" while the dialog said
                # it wasn't. A full Drive is the exception: on, and the card says what to fix.
                if st["error"] not in ("drive_full", "drive_low") and was not in (None, "convenient"):
                    s2 = self._settings()
                    s2.cloud_mode = was
                    save_settings(self.data_dir, s2)
            finally:
                st["running"] = False
        threading.Thread(target=work, name="cloud-on", daemon=True).start()
        return self.cloud_status()

    def cloud_space(self, review=False) -> dict:
        """On demand, never in the progress poll. No names, IDs or tokens leave the backend."""
        from . import cloud, drive
        s = self._settings()
        if s.cloud_mode != "convenient":
            return {"error": "off"}
        try:
            token = cloud.drive_token(self.data_dir, s)
            with diagnostics.observe_drive(self.data_dir, self.store):
                free = drive.free_bytes(token)
            st = self.storage()
            estimate = sum(st.get(k, 0) for k in ("shots_full", "shots_key", "uploads", "pics"))
            for name in ("screenmemory.db", "screenmemory.db-wal", "settings.json"):
                try:
                    estimate += (Path(self.data_dir) / name).stat().st_size
                except FileNotFoundError:
                    pass
            info = {"free": free, "reserve": cloud.DRIVE_RESERVE, "estimate": estimate}
            if review:
                info["cleanup"] = cloud.cleanup_plan(token)[0]
            return info
        except Exception as e:
            return {"error": self._cloud_why(e)}

    def cloud_cleanup(self, body: dict) -> dict:
        """Only a confirmed, unchanged set of older account copies can be removed."""
        from . import cloud, drive
        if body.get("confirmed") is not True or not body.get("version"):
            return {"error": "confirmation_required"}
        s = self._settings()
        if s.cloud_mode != "convenient":
            return {"error": "off"}
        with self._job_lock:
            busy = self._busy()
            if busy:
                return busy
            if not cloud._ONE_AT_A_TIME.acquire(blocking=False):
                return {"error": "busy", "busy_with": "auto_upload"}
        removed = 0
        try:
            with cloud._FolderLock(self.data_dir):
                token = cloud.drive_token(self.data_dir, s)
                plan, ids = cloud.cleanup_plan(token)
                if not ids or plan["version"] != body["version"]:
                    return {"error": "changed"}
                for fid in ids:  # never accept a file id from the page
                    drive.delete(token, fid)
                    removed += 1
                with self.store.lock:
                    self.store.set_meta(cloud.FULL_AT, "")
                return {"removed": removed, "bytes": plan["bytes"]}
        except Exception as e:
            return {"error": self._cloud_why(e), "removed": removed}
        finally:
            cloud._ONE_AT_A_TIME.release()

    def cloud_cancel(self, body: dict) -> dict:
        """A stale Cancel button must never interrupt a later or automatic backup."""
        with self._job_lock:
            st = self._cloud
            if (not st.get("running") or st.get("kind") != "now" or st.get("phase") == "tidy"
                    or (st.get("phase") == "upload" and st.get("of") and st["n"] >= st["of"])
                    or not st.get("job") or st["job"] != body.get("job")):
                return {"error": "finished"}
            st["cancel"] = True
            return {"canceling": True}

    def cloud_now(self, body: dict | None = None) -> dict:
        """A full upload always needs explicit confirmation and a cancellable job."""
        body = body or {}
        s = self._settings()
        if s.cloud_mode != "convenient":
            return {"error": "off"}
        full = body.get("full") is True
        if full and body.get("confirmed") is not True:
            return {"error": "confirmation_required"}
        busy = self._busy()
        if busy:
            return busy
        if full or body.get("bg"):
            return self._cloud_now_bg(s, full)
        try:
            return self._manual_upload(s)
        except Exception as e:
            return self._cloud_now_failed(e)

    def _manual_upload(self, s, full=False, progress=None, cancel=None):
        from . import cloud
        with diagnostics.observe_drive(self.data_dir, self.store):
            safe = cloud.safe_to_upload(self.store, cloud.drive_token(self.data_dir, s))
        if not safe:
            with self.store.lock:
                self.store.set_meta("acct_behind", "1")
            return {"error": "behind"}
        return self._cloud_backup_once(s, full=full, progress=progress, cancel=cancel)

    def _cloud_now_failed(self, e: Exception) -> dict:
        from . import cloud
        print(f"[cloud] backup now: {type(e).__name__}")
        why = self._cloud_why(e)
        if why == "drive_full":
            with self.store.lock:
                cloud.note_full(self.store)
        return {"error": why, "detail": _short_error(e)}

    def _cloud_now_bg(self, s, full: bool) -> dict:
        import threading
        st = {"running": True, "kind": "now", "step": "backup", "error": None, "done": False,
              "job": next(_JOBS), "full_upload": full, "result": None}
        busy = self._claim("_cloud", st)
        if busy:
            return busy

        def work() -> None:
            try:
                r = self._manual_upload(s, full, _meter(st), lambda: st.get("cancel"))
                if r.get("error"):
                    st["error"] = r["error"]
                else:
                    st.update(result=r, done=True)
            except Exception as e:                          # noqa: BLE001 (said on the page)
                r = self._cloud_now_failed(e)
                st["error"], st["detail"] = r["error"], r["detail"]
            finally:
                st["running"] = False
        threading.Thread(target=work, name="cloud-now", daemon=True).start()
        return self.cloud_status()

    def cloud_rename(self, body: dict) -> dict:
        """This computer's name (shown when restoring: "Work PC", "Home PC")."""
        from . import ask, cloud
        name = " ".join(str(body.get("name", "")).split())[:60]
        if not name:
            raise ValueError("name")
        with self.store.lock:
            dev, _ = cloud.device(self.store)
            self.store.set_meta(cloud.DEVICE_NAME, name)
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if s.cloud_mode == "convenient" and token:
            try:
                cloud.relay_call(s.ai_relay_url, token, "POST", {"device": dev, "name": name}, path="/v1/devices/rename")
            except cloud.CloudError:
                pass                                            # the next backup tells Drive the new name anyway
        return self.cloud_status()

    def cloud_off(self) -> dict:
        """Disconnect this device. Other devices can still reference its packs."""
        from .privacy import save_settings
        busy = self._stop_auto_upload()
        if busy:
            return busy
        s = self._settings()
        s.cloud_mode = "off"
        save_settings(self.data_dir, s)
        self.incoming.clear()
        return {**self.cloud_status(), "removed": 0}

    # ---- restore (12-09): Settings > Backup & restore ----------------------------------------
    def restore_list(self) -> dict:
        """The computers on this account with a backup in Drive (or: connect Google first)."""
        from . import ask, cloud, drive
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if not token or not s.ai_relay_url:
            return {"error": "signin"}
        with self.store.lock:
            dev, _ = cloud.device(self.store)
        try:
            t = cloud.drive_token(self.data_dir, s)
        except cloud.CloudError:
            return {"need_google": True, "this": dev}
        try:
            comps = cloud.computers(t, s.ai_relay_url, token)
        except (cloud.CloudError, drive.DriveError) as e:
            return {"error": self._cloud_why(e)}
        return {"computers": comps, "this": dev}

    def restore_google(self) -> dict:
        """Let DeskMemory see its backup folder in Drive (Google asks, in the browser)."""
        import threading
        busy = self._claim("_restore", {"running": True, "step": "google", "error": None, "ready": None})
        if busy:
            return busy

        def work() -> None:
            from . import cloud, login
            st = self._restore
            try:
                s = self._settings()
                if not s.google_client_id:
                    cfg = login._json(f"{s.ai_relay_url.rstrip('/')}/v1/config")
                    s.google_client_id, s.google_client_secret = cfg.get("google_client_id", ""), cfg.get("google_client_secret", "")
                    from .privacy import save_settings
                    save_settings(self.data_dir, s)
                cloud.save_google(self.data_dir, login.drive_consent(s.google_client_id, s.google_client_secret))
                st["step"] = "listed"
            except Exception as e:                          # noqa: BLE001
                st["error"] = self._cloud_why(e)
                st["detail"] = _short_error(e)
            finally:
                st["running"] = False
        threading.Thread(target=work, name="restore-google", daemon=True).start()
        return self.restore_state()

    def restore_start(self, body: dict) -> dict:
        """Unpack a backup NEXT TO the live memory (data folder + ".restore"); the swap
        happens at the next start. From a computer's cloud backup, or from a backup file."""
        import threading
        from . import restore
        device, path, code = body.get("device"), body.get("file"), str(body.get("code", "")).strip()
        if not device and not path:
            raise ValueError("device or file")
        busy = self._claim("_restore", {"running": True, "step": "download" if device else "unpack", "error": None, "ready": None})
        if busy:
            return busy

        def work() -> None:
            from . import ask, backup, cloud, drive
            from .privacy import load_settings, save_settings
            st = self._restore
            report = _meter(st)
            unpack = lambda n, of: report("unpack", n, of)   # noqa: E731
            target = restore.start_fresh(self.data_dir)
            try:
                s = self._settings()
                # A local recovery code works even if this PC's sign-in cannot be decrypted.
                if device or not code:
                    token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
                if device:
                    with diagnostics.observe_drive(self.data_dir, self.store):
                        r = cloud.restore(target, token, s.ai_relay_url, s, device=str(device),
                                          drive_tok=cloud.drive_token(self.data_dir, s), progress=report)
                    label = str(body.get("name") or device)
                else:
                    src = Path(str(path))
                    if not src.is_file():
                        raise FileNotFoundError("file")
                    if code:
                        r = backup.import_all(src, target, code, progress=unpack)
                    else:                                   # a cloud-style file: try this account's computer keys
                        r = None
                        for dev in ([d["id"] for d in cloud.server_devices(s.ai_relay_url, token)] if token else []):
                            try:
                                key = cloud.get_key(s.ai_relay_url, token, None if dev == "main" else dev)
                                r = backup.import_all(src, target, master=key, progress=unpack)
                            except (ValueError, cloud.CloudError):
                                continue
                            # The key worked. A missing pack must abort staging, not try another
                            # key or let an incomplete database pass through as a successful restore.
                            dtok = cloud.drive_token(self.data_dir, s) if r.get("packs") else None
                            r = cloud.finish_unpack(target, key, r, dtok, progress=report)
                            break
                        if r is None:
                            raise PermissionError("need_code")
                    label = src.name
                # this PC stays signed in, keeps its connection settings and stays "this computer"
                try:
                    from .store import Store
                    ts_ = Store(target / "screenmemory.db")
                    with self.store.lock:
                        dev, name = cloud.device(self.store)
                    ts_.set_meta(cloud.DEVICE_ID, dev)
                    ts_.set_meta(cloud.DEVICE_NAME, name)
                    ts_.close()
                except Exception:
                    pass
                got = load_settings(target)
                for k in ("ai_provider", "ai_relay_url", "ai_model", "google_client_id", "google_client_secret",
                          "ui_lang", "theme", "font_size"):
                    setattr(got, k, getattr(s, k))
                save_settings(target, got)
                restore.finish_prepare(self.data_dir, target, {"from": label, "screenshots": r.get("screenshots", 0)})
                st["ready"] = {"from": label, "screenshots": r.get("screenshots", 0)}
            except Exception as e:                          # noqa: BLE001 (said on the page)
                restore.cancel(self.data_dir)
                msg = str(e)
                st["error"] = ("need_code" if "need_code" in msg else "bad_code" if isinstance(e, ValueError) and code
                               else "bad_file" if isinstance(e, (ValueError, FileNotFoundError, zipfile_error())) or "not a DeskMemory" in msg
                               else self._cloud_why(e))
                st["detail"] = _short_error(e)
                print(f"[restore] {e}")
            finally:
                st["running"] = False
        threading.Thread(target=work, name="restore", daemon=True).start()
        return self.restore_state()

    def restore_state(self) -> dict:
        from . import restore
        ready = restore.is_ready(self.data_dir)
        st = self._restore
        return {"busy": bool(st.get("running")), "step": st.get("step"), "error": st.get("error"), "detail": st.get("detail"),
                "ready": ready and {"from": ready.get("from"), "screenshots": ready.get("screenshots", 0),
                                    "account": bool(ready.get("account")), "merged": ready.get("merged")},   # 12-10: a merge says so
                **_progress(st)}

    def restore_cancel(self) -> dict:
        from . import restore
        busy = self._busy()
        if busy:                                        # it would delete the folder being written
            return busy
        merged = (restore.is_ready(self.data_dir) or {}).get("account")
        restore.cancel(self.data_dir)
        if merged and self.recorder and not restore.is_ready(self.data_dir):
            self.recorder.pause(False, reason="merge")
        self._restore = {}
        return self.restore_state()

    def restore_apply(self, incoming="") -> dict:
        """Restart DeskMemory; the prepared restore is swapped in as it starts."""
        from . import restore
        ready = restore.is_ready(self.data_dir)
        if not ready or (incoming and ready.get("incoming") != incoming):
            return {"error": "not_ready"}
        busy = self._busy()
        if busy:
            return busy
        restore.relaunch()
        quit_app = getattr(self.recorder, "quit", None) if self.recorder else None
        import threading
        threading.Timer(0.6, quit_app or (lambda: os._exit(0))).start()
        return {"ok": True}

    def cloud_folder(self, body: dict) -> dict:
        """Drive is full: back up to a folder on this PC this time (the user picked it)."""
        from . import cloud
        folder = str(body.get("folder", "")).strip()
        if not folder:
            raise ValueError("folder")
        busy = self._busy()
        if busy:
            return busy
        if sys.platform == "win32" and not os.path.isdir(folder):
            raise ValueError("folder: not found")
        from . import jobs
        try:
            with jobs.heavy("backup", wait=False):
                r = cloud.folder_backup(self.store, self.data_dir, Path(self.data_dir) / "screenmemory.db", folder)
        except jobs.Busy as e:
            return {"error": "busy", "busy_with": e.what}
        except OSError as e:                            # that drive is full too, or read-only
            return {"error": "folder_failed", "detail": str(e)[:200]}
        return {"ok": True, **r}

    def _upload_merged(self, delay: float = 20) -> None:
        """After a merge was swapped in: the merged memory goes up to the account. 12-11: as a
        job the page shows (it ran unseen, and "From the cloud" queued behind it, saying only
        "waiting for another task")."""
        from . import cloud
        time.sleep(delay)
        st = {"running": True, "kind": "merged_up", "step": "backup", "error": None, "done": False, "result": None}
        if self._claim("_cloud", st) is not None:
            return
        try:
            settings = self._settings()
            if settings.cloud_mode != "convenient":
                return
            st["result"] = self._cloud_backup_once(settings, gentle=True, progress=_meter(st))
            st["done"] = True
            with self.store.lock:
                self.store.set_meta(cloud.UPLOAD_PENDING, "")
        except Exception as e:                          # tried again by the daily backup
            st["error"], st["detail"] = self._cloud_why(e), _short_error(e)
            print(f"[account] upload after merge: {e}")
        finally:
            st["running"] = False

    def _waiting_for(self) -> str | None:
        """12-11: a job that waits says for what (it used to say only "another task")."""
        from . import cloud, jobs
        return jobs.running() or ("auto_upload" if cloud._ONE_AT_A_TIME.locked() else None)

    def _cloud_backup_once(self, s, full: bool = False, progress=None, gentle: bool = False, cancel=None) -> dict:
        """gentle (12-10): the automatic ones wait for games and calls and send at half speed;
        the ones the user started (Upload now, turning backup on) go straight ahead."""
        from . import cloud
        r = cloud.cloud_backup(self.store, self.data_dir, Path(self.data_dir) / "screenmemory.db", s, full=full,
                               progress=progress, gentle=gentle, cancel=cancel)
        with self.store.lock:
            self.store.set_meta("cloud_last_bytes", str(r["bytes"]))
            self.store.set_meta(cloud.OWNER, self._my_email())
            self.store.set_meta("acct_behind", "")
            dev, _ = cloud.device(self.store)
        self._relay_post("/v1/device/beat", {"device": dev, "uploaded": True})
        return {"bytes": r["bytes"], "screenshots": r["screenshots"], "name": r["name"], "full": full}

    # ---- one account, one memory, one computer at a time (12-09) -------------------------------
    def account_beat(self, *, background=False) -> dict:
        with self._session_guard:
            return self._check_device(background)

    def _check_device(self, background):
        from . import ask, cloud
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE) if s.ai_provider == "relay" else None
        if not token:
            return {"active": None, "signed_in": False, "switched": self._switched}
        if self.login_state.get("running"):
            return {"active": None}
        self._switched = False
        with self.store.lock:
            dev, name = cloud.device(self.store)
        claimed = getattr(self, "_claimed", False)
        r = self._relay_post("/v1/device/beat" if claimed else "/v1/device/claim",
                             {"device": dev} if claimed else {"device": dev, "name": name})
        if self.login_state.get("running") or token != ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE):
            return {"active": None}
        if r.get("status") == 401 and r.get("error") == "device_switched":
            self.logout(remote=True)
            return {"active": None, "signed_in": False, "switched": True}
        if r.get("status") == 401:
            if self.recorder:
                self.recorder.pause(False, reason="device")     # as after signing out
            self._signin_refused()
            return {"active": None, "signed_in": False, "expired": True}
        if claimed and r.get("active") is False and not r.get("by"):
            self._claimed = False
            return self._check_device(background)
        if r.get("ok") or r.get("active") is True:
            self._claimed = True
            self._signin_settled()
            if self.recorder:
                self.recorder.pause(False, reason="device")
            if background:
                return {"active": True}
            info = self._acct_info()
            if info["cloud"] and not info["other_owner"]:
                self.incoming.start()
            return {"active": True, **info}
        if r.get("status") == 409 or r.get("active") is False:
            self._claimed = False
            by = (r.get("active") or {}).get("name") if isinstance(r.get("active"), dict) else (r.get("by") or {}).get("name")
            if by == name and self._rescued_now():
                taken = self._takeover()
                if taken.get("active"):
                    return taken
            if self.recorder:
                self.recorder.pause(True, reason="device")
            return {"active": False, "by": by or ""}
        return {"active": None}                             # offline or the server is busy

    def _rescued_now(self) -> bool:
        """This computer's memory was replaced a moment ago (rescue.py). To the server the new one is another
        computer, and the old one, by the same name, was in use until then."""
        with self.store.lock:
            at = float(self.store.get_meta("rescued_at") or 0)
        return 0 <= time.time() - at < 900

    def account_takeover(self) -> dict:
        with self._session_guard:
            return self._takeover()

    def _takeover(self) -> dict:
        """"Use it on this computer": the old session is revoked; then this memory
        and the account's are brought together."""
        from . import cloud
        with self.store.lock:
            dev, name = cloud.device(self.store)
        r = self._relay_post("/v1/device/claim", {"device": dev, "name": name, "force": True})
        if not r.get("ok"):
            return {"error": r.get("error") or "failed"}
        self._claimed = True
        if self.recorder:
            self.recorder.pause(False, reason="device")
        if self._settings().cloud_mode == "convenient":
            if self.incoming.context():
                self.incoming.start()
                return {"active": True, "checking": True}
            return self.account_sync()
        return {"active": True, **self._acct_info()}

    def account_release(self) -> None:
        from . import cloud
        try:
            with self.store.lock:
                dev, _ = cloud.device(self.store)
            self._relay_post("/v1/device/release", {"device": dev})
        except Exception:
            pass
        self._claimed = False

    def _acct_info(self) -> dict:
        from . import cloud
        from .privacy import save_settings
        with self.store.lock:
            owner = self.store.get_meta(cloud.OWNER) or ""
            n = self.store.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
        me = self._my_email()
        other = bool(owner and me and owner.lower() != me.lower())
        s = self._settings()
        if other and s.cloud_mode == "convenient":         # never upload one account's memory to another's
            s.cloud_mode = "off"
            save_settings(self.data_dir, s)
        return {"owner": owner, "me": me, "other_owner": other, "local_screens": n,
                "cloud": s.cloud_mode == "convenient"}

    def account_sync(self, incoming: str = "") -> dict:
        """Bring this computer and the account memory together (in the background)."""
        import threading
        from . import restore
        if incoming and (not isinstance(incoming, str) or restore.is_ready(self.data_dir)
                         or self.incoming.status().get("version") != incoming):
            return {"error": "behind"}
        busy = self._claim("_cloud", {"running": True, "incoming": incoming, "kind": "sync", "step": "check", "error": None, "done": False, "result": None})
        if busy:
            return busy

        def work() -> None:
            st = self._cloud
            try:
                with diagnostics.observe_drive(self.data_dir, self.store):
                    self._link(st)
                st["done"] = True
            except Exception as e:                          # noqa: BLE001 (said on the page)
                st["error"] = "stopped" if isinstance(e, JobStopped) else self._cloud_why(e)
                st["detail"] = "" if isinstance(e, JobStopped) else _short_error(e)
                print(f"[account] sync: {e}")
            finally:
                st["running"] = False
        threading.Thread(target=work, name="account-sync", daemon=True).start()
        return self.cloud_status()

    def account_separate(self) -> dict:
        """12-10: "Keep separate": this computer keeps its own memory and doesn't take the
        account's. Stops a sync that is still downloading (not once it's merging) and turns
        cloud backup off here, so this memory is never uploaded over the account's."""
        from .privacy import save_settings
        st = self._cloud
        if st.get("running") and st.get("kind") in ("on", "sync"):
            if st.get("step") == "merge":
                return {"error": "merging"}
            st["stop"] = True
        s = self._settings()
        s.cloud_mode = "off"
        save_settings(self.data_dir, s)
        return {"ok": True}

    def _link(self, st: dict) -> None:
        """This computer's memory and the account's become one:
          no account memory yet          -> this one becomes it (upload)
          it's ours and nobody uploaded  -> upload
          otherwise                      -> download it, merge this computer's records into it,
                                            and swap it in at the next start (then upload)."""
        from . import ask, backup, cloud, drive, merge, restore
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        if not token or not s.ai_relay_url:
            raise cloud.CloudError("sign in first")
        with self.store.lock:
            owner = self.store.get_meta(cloud.OWNER)
        if owner:
            cloud.verify_owner(owner, {"user": self._my_email()}, s.ai_relay_url, token)
        dt = cloud.drive_token(self.data_dir, s)
        st["step"] = "check"
        try:
            key = cloud.get_key(s.ai_relay_url, token)
        except cloud.CloudError as e:
            if " 404" not in str(e):
                raise
            key = None
        backs = cloud.account_backups(dt)
        newest = backs[0] if backs else None
        mine = self.store.key
        if st.get("incoming"):
            # A stale notification must never start an upload or apply a different copy.
            if not newest or key != mine or not self.incoming.cached(newest, st["incoming"]):
                raise cloud.CloudError("Cloud memory changed")
        if key is None and newest:
            raise cloud.CloudError("The cloud backup key is unavailable. No records were replaced.")
        if newest is None:
            dev, name = cloud.device(self.store)
            if not self._relay_post("/v1/device/claim", {"device": dev, "name": name}).get("ok"):
                raise cloud.CloudError("server 409: other_pc")
            cloud.put_key(s.ai_relay_url, token, mine, replace=False)
            st["step"] = "backup"
            st["result"] = self._cloud_backup_once(s, progress=_meter(st))
            return
        if not st.get("incoming") and key == mine and cloud.safe_to_upload(self.store, dt):
            st["step"] = "backup"
            st["result"] = self._cloud_backup_once(s, progress=_meter(st))
            return
        # bring the account memory here, merge this computer's into it, swap at the next start
        try:
            self._link_merge(st, s, dt, key, newest)
        except BaseException:
            # A failed download never paused recording. A failed merge can
            # release only its own pause, even if the user paused mid-merge.
            restore.cancel(self.data_dir)
            if self.recorder and st.get("step") == "merge":
                self.recorder.pause(False, reason="merge")
            raise

    def _link_merge(self, st: dict, s, dt: str, key: bytes, newest: dict) -> None:
        from . import ask, backup, cloud, drive, merge, restore
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)
        st["step"] = "download"
        report = _meter(st)
        target = restore.start_fresh(self.data_dir)
        tmp = Path(str(self.data_dir) + ".download.smbak")
        from . import jobs
        cached = self.incoming.cached(newest, st.get("incoming"))
        jobs.need_room(tmp.parent, (1 if cached else 2) * int(newest.get("size") or 0))
        try:
            if not cached:
                drive.download(dt, newest["id"], tmp, progress=lambda n, of: report("download", n, of),
                               total=int(newest.get("size") or 0))
            got = backup.import_all(cached or tmp, target, master=key, progress=lambda n, of: report("unpack", n, of))
        finally:
            tmp.unlink(missing_ok=True)
        cloud.finish_unpack(target, key, got, dt, progress=report)        # 12-16: its screenshots, from the packs
        if st.get("incoming") and not self.incoming.cached(newest, st["incoming"]):
            raise cloud.CloudError("Cloud memory changed")
        st["step"] = "merge"
        report("merge")
        # 12-10: recording carried on while it downloaded (that can take minutes); from here
        # nothing new until the swap, so nothing recorded after the merge is lost
        if self.recorder:
            self.recorder.pause(True, reason="merge")
        from .store import Store
        t_store = Store(target / "screenmemory.db", key=key)
        # 12-11: this computer's memory is read through a connection of its own, so the merge
        # (minutes on a big memory) doesn't hold the shared one: the page and its progress bar
        # keep answering meanwhile
        mine = Store(Path(self.data_dir) / "screenmemory.db", key=self.store.key)
        try:
            counts = merge.merge(mine, Path(self.data_dir), t_store, target,
                                 progress=lambda k, n: report("merge", k, n))
            with self.store.lock:
                dev, name = cloud.device(self.store)
            for k, v in ((cloud.DEVICE_ID, dev), (cloud.DEVICE_NAME, name), (cloud.ACCT_SYNCED, newest["name"]),
                         (cloud.OWNER, self._my_email()), (cloud.UPLOAD_PENDING, "1")):
                t_store.set_meta(k, v)                      # still THIS computer; upload once swapped in
        finally:
            mine.close()
            t_store.close()
        self._keep_this_pc_settings(target, s, cloud_on=True)
        by = (newest.get("appProperties") or {}).get("device_name", "")
        info = {"from": by or "account", "merged": counts, "account": True}
        if st.get("incoming"):
            self.incoming.cached(newest, st["incoming"])  # recheck ownership after a long merge
            info["incoming"] = st["incoming"]
        current = (cloud.account_backups(dt) or [{}])[0]
        if (current.get("id"), current.get("name")) != (newest.get("id"), newest.get("name")):
            raise cloud.NewerMemory("Cloud memory changed")
        if token != ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE):
            raise cloud.CloudError("sign in again")
        if not self._relay_post("/v1/device/claim", {"device": dev, "name": name}).get("ok"):
            raise cloud.CloudError("server 409: other_pc")
        restore.finish_prepare(self.data_dir, target, info)
        st["result"] = {"merged": counts, "restart": True, "from": by}
        if st.get("incoming"):
            st["result"]["incoming"] = st["incoming"]

    def _keep_this_pc_settings(self, target: Path, s, cloud_on: bool = False) -> None:
        """12-11: everything you set on this computer stays as it was after signing in (it was:
        language, theme and size only, and the rest flipped to the account's old copy). What you
        keep out of the memory adds up: the account's exclusions stay too."""
        import dataclasses

        from .privacy import load_settings, save_settings
        got = load_settings(target)
        for f in dataclasses.fields(s):
            mine, theirs = getattr(s, f.name), getattr(got, f.name)
            if isinstance(mine, list) and f.name.startswith("exclude_"):
                setattr(got, f.name, mine + [x for x in theirs if x not in mine])
            else:
                setattr(got, f.name, mine)
        if cloud_on:
            got.cloud_mode = "convenient"
        save_settings(target, got)

    def promo_check(self, body: dict) -> dict:
        """12-09: is this promo code good, and what does it give? (the server asks Stripe)"""
        code = str(body.get("code", "")).strip()[:40]
        if self._preview():                           # View as: one code that works, for trying the box
            return {"ok": True, "code": code.upper(), "percent_off": 100, "duration": "once", "single": True,
                    "left": 1, "expires_at": time.time() + 7 * 86400} if code.upper() == "PREVIEW100" \
                else {"ok": False, "why": "invalid"}
        return self._relay_post("/v1/promo/check", {"code": code})

    def billing_switch(self, body: dict) -> dict:
        """Forward quotes, confirmation and pending invoices without opening a second checkout."""
        if self._preview():
            return {"url": "https://example.com/deskmemory-preview-portal", "direct": True}
        payload = {"to": str(body.get("to", "")), "parts": True}          # this app shows Credits in parts of a month
        if body.get("from_plan") in ("pro", "max", "max200", "max500"):
            payload["from_plan"] = body["from_plan"]
        if "confirmation" in body:
            payload["confirmation"] = body["confirmation"]
        result = self._relay_post("/v1/billing/switch", payload)
        if not result.get("preview"):
            self._me = None
        return result

    def billing_reload(self, body: dict) -> dict:
        """Automatic reload of Credits: on, with exactly what the member agreed to, or off."""
        if self._preview():
            return {"error": "preview"}
        on = body.get("on") is True
        choice = {k: body.get(k) for k in ("points", "cents", "below", "cap", "agreed", "lang")} if on else {}
        result = self._relay_post("/v1/billing/reload", {"on": on, **choice})
        self._me = None                          # a pack may have been bought, even if the reply was lost
        return result

    def billing_reset(self, body: dict) -> dict:
        """The free reset. "points" is how many Credits the window said would come back."""
        if self._preview():
            return {"error": "preview"}
        result = self._relay_post("/v1/credits/reset", {"points": body.get("points")})
        self._me = None
        return result

    def billing_balance(self) -> dict:
        """Fetch the signed-in customer's current invoice credit without caching it."""
        from . import ask
        if self._preview():
            return {"error": "preview"}
        s = self._settings()
        token = ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE) if s.ai_provider == "relay" else None
        if not token or self.login_state.get("running"):
            return {"error": "sign_in"}
        result = self._relay_post("/v1/billing/balance", {})
        if (self._preview() or self.login_state.get("running")
                or token != ask.load_ai_key(self.data_dir, ask.RELAY_TOKEN_FILE)):
            return {"error": "session_changed"}
        if result.get("error"):
            return result
        balance = result.get("remaining_credit")
        if result.get("currency") != "usd" or type(balance) is not int or balance < 0:
            return {"error": "balance_unavailable"}
        return {"currency": "usd", "remaining_credit": balance, "last_upgrade": result.get("last_upgrade")}

    def billing_portal(self) -> dict:
        """Manage subscription: a direct link into your own Stripe portal (no second sign-in)."""
        if self._preview():
            return {"url": "https://example.com/deskmemory-preview-portal", "direct": True}
        r = self._relay_post("/v1/billing/portal", {})
        if r.get("gone"):
            self._me = None
            return r
        return r if r.get("url") else {"url": self._billing_real().get("portal", ""), "direct": False}

    def _billing_real(self) -> dict:
        """Price and the upgrade / manage links, from the server's /v1/config."""
        import urllib.request

        from .config import DEFAULT_RELAY
        url = (self._settings().ai_relay_url or DEFAULT_RELAY).rstrip("/") + "/v1/config"
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                return json.loads(r.read()).get("billing") or {}
        except (OSError, ValueError) as exc:
            diagnostics.record(self.data_dir, "billing", exc)
            return {}

    def login(self) -> dict:
        """Start Google sign-in in the background (the browser opens); the page polls /api/me."""
        if self.login_state["running"]:
            return {"started": False, **self.login_state}
        from .__main__ import google_login
        from .config import DEFAULT_RELAY
        url = self._settings().ai_relay_url or DEFAULT_RELAY
        # stage (12-09), so the page can say what's happening: opening the browser ->
        # "pick your account in the browser" -> "signed in, getting things ready"
        self.login_state = {"running": True, "error": "", "stage": "opening"}

        def stage(s: str) -> None:
            self.login_state = {**self.login_state, "stage": s}
            self._me = None

        def run() -> None:
            import contextlib
            import io
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    # 12-10: the backup folder is asked for on the same Google page, so the
                    # account's memory can come to this computer right after signing in
                    ok = google_login(Config(data_dir=self.data_dir), url, drive=True, progress=stage)
                if ok:
                    self._drop_paused(account=True)
                    self._claimed = self._switched = False
                    self.login_state = {"running": False, "error": ""}
                else:
                    self.login_state = {"running": False,
                                        "error": out.getvalue().strip().splitlines()[-1:][0]
                                        if out.getvalue().strip() else "sign-in failed"}
            except Exception as e:                  # never kill the server
                diagnostics.record(self.data_dir, "login", e)
                self.login_state = {"running": False, "error": str(e)}
            self._me = None
        threading.Thread(target=run, name="login", daemon=True).start()
        return {"started": True}

    # ---- email + password, phone (12-04): the page talks to the server through here -------
    def _signed_in(self, r: dict) -> dict:
        """The server gave us a token: keep it like Google sign-in does."""
        from . import ask
        from .config import DEFAULT_RELAY
        from .privacy import save_settings
        if r.get("token"):
            with self._session_guard:
                self._drop_paused(account=True)
                ask.save_relay_token(self.data_dir, r["token"])
                self._claimed = self._switched = False
            s = self._settings()
            s.ai_provider = "relay"
            s.ai_relay_url = s.ai_relay_url or DEFAULT_RELAY
            save_settings(self.data_dir, s)
            self._me = None
            r = {k: v for k, v in r.items() if k != "token"}    # the page never sees it
        return r

    def auth(self, action: str, body: dict) -> dict:
        allowed = {"login": "/v1/auth/login", "email-code": "/v1/auth/email-code",
                   "set-password": "/v1/auth/set-password", "change-password": "/v1/auth/change-password",
                   "2fa-setup": "/v1/auth/2fa-setup", "2fa-enable": "/v1/auth/2fa-enable",
                   "2fa-disable": "/v1/auth/2fa-disable", "status": "/v1/auth/status"}
        if action not in allowed:
            raise ValueError("unknown sign-in action")
        fields = ("email", "password", "purpose", "code", "totp", "old", "new")
        clean = {k: str(body[k])[:300] for k in fields if k in body}
        if action == "email-code":
            clean["lang"] = self._settings().ui_lang or "en"     # 12-12: the email comes in the app's language
        r = self._relay_post(allowed[action], None if action == "status" else clean)
        if action == "2fa-setup" and r.get("uri"):
            r = {"secret": r["secret"], "qr": qr_svg(r.pop("uri"))}    # drawn here, on this PC
        return self._signed_in(r) if "token" in r else r

    # ---- forgetting (12-09): one screen, several, some hours, some days, or everything ----------
    def _invalidate_previews(self) -> None:
        with self.store.lock:
            self._thumbs.clear()
            self._words_cache.clear()
            self._storage = None

    def _gone_files(self, paths) -> int:
        from .retention import managed_media
        n = 0
        parents = set()
        base = self.data_dir.resolve()
        for rel in paths:
            if not rel:
                continue
            try:
                path = managed_media(base, rel)
                path.unlink()
                parents.add(path.parent)
                if path.is_relative_to(base / "shots"):
                    n += 1
            except (OSError, ValueError):
                continue
        # Do not recursively erase a folder named by an image row. A new capture
        # might already be there, or a user might have saved another file there.
        for folder in sorted(parents | {base / "shots", base / "uploads"},
                             key=lambda path: len(path.parts), reverse=True):
            try:
                folder.rmdir()
            except OSError:
                pass
        return n

    # Deleting asks who you are (12-09): the app-lock PIN / password if there is one, otherwise
    # Windows Hello (the Windows PIN, fingerprint or face). That gives a ticket for ONE deletion,
    # good for two minutes. So a deletion can't happen by a stray click, or by someone at your desk.
    TICKET_S = 120

    def delete_ticket(self, body: dict) -> dict:
        """Deleting asks for the app PIN every time (12-09). No PIN yet: {"error": "no_pin"},
        and the page helps set one first."""
        import secrets
        if body.get("proof"):
            # 12-09, signed in: the email address typed + the code sent to it (checked by
            # pin_prove, which gave this proof). No PIN.
            if str(body.get("email", "")).strip().lower() != self._my_email().lower() or not self._my_email():
                return {"error": "wrong_email"}
            self._use_proof(body.get("proof"))
        elif not self.lock.has_pin and self._who()["free"]:
            pass        # not signed in, no Windows Hello: anyone could reset a PIN, so typing is the check
        else:
            r = self.lock.check(str(body.get("secret", "")))
            if not r.get("ok"):
                return r
        tk = secrets.token_urlsafe(18)
        self._tickets = {k: t for k, t in getattr(self, "_tickets", {}).items() if t > time.time()}
        self._tickets[tk] = time.time() + self.TICKET_S
        return {"ticket": tk}

    # ---- "is it really you?" before setting / changing / removing the PIN (12-09) --------------
    # So someone at your unlocked computer can't set a PIN and lock you out. Windows Hello first;
    # a code to the sign-in email as the last line. Neither (not signed in, no Hello): free.
    PROOF_S = 300

    def _my_email(self) -> str:
        te = os.environ.get("DESKMEMORY_TEST_EMAIL")
        if te is not None:
            return te
        from . import ask
        if not (Path(self.data_dir) / ask.RELAY_TOKEN_FILE).exists():
            return ""
        return self._me_real().get("user") or ""

    def _who(self) -> dict:
        from . import ask
        from .applock import hello_available
        hello = (getattr(self, "hello", None) or hello_available)()
        signed = (Path(self.data_dir) / ask.RELAY_TOKEN_FILE).exists() and self._settings().ai_provider == "relay"
        email = ""
        if signed:
            m = self._me_real()
            email = m.get("user") or ""
        # trying each case by hand (see docs): DESKMEMORY_TEST_HELLO=0 | 1 | fake (pretend, always OK),
        # DESKMEMORY_TEST_EMAIL=you@x.com (pretend signed in; the code is printed, not emailed)
        th, te = os.environ.get("DESKMEMORY_TEST_HELLO"), os.environ.get("DESKMEMORY_TEST_EMAIL")
        if th in ("0", "1", "fake"):
            hello = th != "0"
        if te is not None:
            signed, email = bool(te), te
        return {"hello": bool(hello), "email": bool(signed), "to": mask_email(email), "free": not hello and not signed}

    # ---- how much room the memory takes (12-09: About) ------------------------------------------
    def storage(self) -> dict:
        import shutil
        from . import budget, retention
        hit = getattr(self, "_storage", None)
        if hit and time.time() - hit[0] < 60:
            return hit[1]
        from . import packs, uploads
        total = full = keys = up_bytes = drive_files = 0
        linked = set()
        with self.store.lock:
            kept = {os.path.normpath(os.path.join(self.data_dir, rel)) for rel in packs.kept_images(self.store)}
        per_day: dict = {}
        stack = [str(self.data_dir)]
        shots = os.path.join(str(self.data_dir), "shots")
        ups = os.path.join(str(self.data_dir), "uploads") + os.sep
        while stack:
            try:
                with os.scandir(stack.pop()) as it:
                    for e in it:
                        try:
                            if e.is_dir(follow_symlinks=False):
                                stack.append(e.path)
                            elif e.is_file(follow_symlinks=False):
                                st = e.stat(follow_symlinks=False)
                                n = st.st_size
                                if e.path.startswith(shots + os.sep) and os.name == "nt":
                                    st = os.stat(e.path, follow_symlinks=False)
                                size = n
                                if st.st_nlink > 1 and st.st_ino:
                                    identity = st.st_dev, st.st_ino
                                    if identity in linked:
                                        size = 0
                                    linked.add(identity)
                                total += size
                                if (e.path.endswith(".enc") and (
                                        (e.path.startswith(ups) and n <= uploads.BIG + 64)
                                        or (e.path.startswith(shots + os.sep) and
                                            (e.path in kept or packs.eligible("shots/" + e.name))))):
                                    drive_files += n
                                n = size
                                if e.path.startswith(ups) or (e.path.startswith(shots) and e.name.startswith("up_")):
                                    up_bytes += n                   # 12-10: what you uploaded, on its own
                                elif e.path.startswith(shots):      # screenshots: full or key
                                    day = os.path.basename(os.path.dirname(e.path))
                                    per_day[day] = per_day.get(day, 0) + n
                                    if retention.is_keyframe_path(e.name):
                                        keys += n
                                    else:
                                        full += n
                        except OSError:
                            pass
            except OSError:
                pass
        try:
            du = shutil.disk_usage(self.data_dir)
            free, disk = du.free, du.total
        except OSError:
            free = disk = 0
        with self.store.lock:
            on = self.store.get_meta(retention.CONFIRMED) == "1"
            try:
                last = float(self.store.get_meta(retention.LAST_AUTO) or 0)
            except ValueError:
                last = 0
            every, every_auto = retention.stored_interval(self.store)
            recommended = retention.recommended_every(free if disk else None, every if every_auto else None)
            if every_auto and recommended is not None:
                every = recommended
            every_by = self.store.get_meta(retention.EVERY_BY) or ""
            warn_low = self.store.get_meta("warn_low_disk") != "0"
        s = self._settings()
        with self.store.lock:
            lst = uploads.listing(self.store, Path(self.data_dir))
        up_n = sum(1 for x in lst if x["kind"] == "file")
        pic = [x for x in lst if x["kind"] == "picture"]
        adjusted = budget.pressure_adjusted(s, free if disk else None)
        projection = budget.project_for_store(self.store, self.data_dir, s, every if on else 0)
        estimate = projection["projected_gb"] if on and s.keep_screenshots_days else None
        exceeded = bool(s.smart_storage and s.storage_limit_gb and total > s.storage_limit_gb * budget.GB)
        r = {"bytes": total, "drive_files": drive_files, "shots_full": full, "shots_key": keys, "data": total - full - keys - up_bytes,
             **{k: getattr(s, k) for k in STORAGE_PREFS},
             "today_shot_bytes": budget.recent_today(self.data_dir),
             "effective_recent_budget_mb": adjusted.recent_budget_mb,
             "disk_pressure": adjusted != s,
             "effective_key_budget_mb": projection["effective_key_mb"],
             "storage_over_target": exceeded or (estimate is not None and projection["budget_warning"]),
             "uploads": sum(x["disk"] for x in lst if x["kind"] == "file"), "uploads_n": up_n,
             "pics_n": len(pic), "pics": sum(x["disk"] for x in pic),
             "free": free, "disk": disk, "tidy": on,
             "tidy_next": (last + every * 86400) if on else 0, "every": every, "warn_low": warn_low,
             "every_by": every_by, "low_disk": retention.LOW_DISK,
             "every_auto": every_auto, "recommended_every": recommended,
             "keep_text": s.keep_text_days,
             "top_days": [{"day": d, "bytes": b} for d, b in sorted(per_day.items(), key=lambda x: -x[1])[:5]
                          if len(d) == 10],
             "keep_shots": s.keep_screenshots_days, "keep_keys": s.keep_keyframes_days,
             "kept_pictures": s.kept_pictures}
        self._storage = (time.time(), r)
        return r

    def storage_earlier(self, body: dict | None = None) -> dict:
        """12-26: the memories from before a restore or a merge, beside the data folder (restore.py).
        {"id", "ticket"} deletes one: it may hold screenshots that are nowhere else, so it asks for the PIN."""
        from . import restore
        if body is not None:
            if body.get("id") not in {x["id"] for x in restore.earlier(self.data_dir)}:
                raise ValueError("id")
            self._use_ticket(body.get("ticket"))
            try:
                restore.drop_earlier(self.data_dir, body["id"])
            except OSError:
                return {"error": "in_use"}
            finally:
                self._storage = None              # the drive has more room soon
                threading.Thread(target=restore.clear_dropped, args=(self.data_dir,), name="earlier", daemon=True).start()
        return {"earlier": restore.earlier(self.data_dir)}

    # ---- one-click clean-up (12-09): old full screenshots become a few small key ones ----------
    def _keeps(self) -> list[int]:
        k = self._settings().keep_screenshots_days or 7
        return [x for x in sorted({k, 3, 1}, reverse=True) if x <= k]

    def _picture_plan(self, settings, keep, now, *, preview_costs=None, preview_days=None, check=False):
        """One-off cleanup must never apply the age limits for keys or history."""
        import contextlib
        import dataclasses
        from . import budget, retention
        s = dataclasses.replace(settings, keep_screenshots_days=keep, keep_keyframes_days=0, keep_text_days=0)
        if s.smart_storage:
            # Ranking can touch many days of OCR lines. Leave search and
            # favorites responsive on the UI's connection throughout.
            with contextlib.closing(Store(self.store.db_path, self.store.key)) as reader:
                every = retention.auto_every(reader) if reader.get_meta(retention.CONFIRMED) == "1" else 0
                mb = budget.project_for_store(reader, self.data_dir, settings, every)["effective_key_mb"]
                return retention.make_plan(reader, Path(self.data_dir), s, now, measure=False, key_mb=mb,
                                           preview_costs=preview_costs, preview_days=preview_days, check=check)
        with self.store.lock:
            return retention.make_plan(self.store, Path(self.data_dir), s, now, measure=False)

    @staticmethod
    def _plan_digest(plan, s):
        """Bind smart cleanup confirmation to the exact set of affected files."""
        prefs = [getattr(s, k) for k in STORAGE_PREFS]
        prefs.extend([s.keep_screenshots_days, s.keep_keyframes_days, s.keep_text_days, s.kept_pictures])
        return hashlib.sha256(json.dumps([prefs, plan.to_keyframe, plan.to_drop]).encode()).hexdigest()

    def storage_plan(self, keep: int | None = None, at: float = 0) -> dict:
        """Estimate savings under the same policy used to carry out each choice.

        With a lot of pictures each choice takes seconds. So the page asks for one at a time and shows
        what it has: keep=0 is the first, "more" says which are left, and those are asked for with the
        "preview_at" of the first. What was worked out for one is used again for the next."""
        from . import retention
        s, keeps, now = self._settings(), self._keeps(), time.time()
        if keep:
            if keep not in keeps or not now - 3600 <= at <= now:
                raise ValueError("Preview cleanup again.")
            now = at
        known = self._estimated
        if known["at"] != now:
            # For this preview only. Cleanup remeasures independently.
            known = self._estimated = {"at": now, "costs": {}, "days": {}, "sizes": {}}
        sizes = known["sizes"]
        todo = keeps if keep is None else [keep or keeps[0]]
        more = [k for k in keeps if k < todo[-1]]
        out = []
        for k in todo:
            plan = self._picture_plan(s, k, now, preview_costs=known["costs"], preview_days=known["days"])
            est = retention.thumb_estimate(plan.width)

            def size(rel):
                if rel not in sizes:
                    try:
                        sizes[rel] = (Path(self.data_dir) / rel).stat().st_size
                    except OSError:
                        sizes[rel] = 0
                return sizes[rel]
            if plan.smart:
                free = max(0, plan.bytes_now - plan.bytes_kept)
            else:
                free = sum(size(r) for _, r in plan.to_drop) + sum(
                    max(0, size(r) - est) for _, r in plan.to_keyframe if r.lower().endswith((".jpg.enc", ".jpeg.enc")))
            out.append({"keep": k, "shots": len(plan.to_keyframe) + len(plan.to_drop), "free": free})
            if plan.smart:
                out[-1].update(preview_at=now, preview=self._plan_digest(plan, s))
        if not more and self._estimated is known:
            self._estimated = {"at": 0}
        return {"choices": out, "more": more, "preview_at": now, "smart_storage": s.smart_storage}

    def clean_status(self) -> dict:
        # Snapshots are replaced as a unit, never blocked behind a database query.
        return dict(self._clean_status)

    def storage_clean(self, body: dict) -> dict:
        """The request worker owns the job even if the user navigates away."""
        from . import jobs, retention
        k = int(body.get("keep", 0))
        if k not in self._keeps():
            raise ValueError("keep")
        s = self._settings()
        if body.get("smart_storage", False) is not s.smart_storage:
            raise ValueError("Storage policy changed. Preview cleanup again.")
        now = time.time()
        if s.smart_storage:
            ts = float(body.get("preview_at", 0))
            if not now - 3600 <= ts <= now:
                raise ValueError("Preview cleanup again.")
            now = ts
        busy = self._busy()
        if busy and busy["busy_with"] != "auto_upload":
            return busy
        try:
            with jobs.heavy("clean", wait=False):
                start = time.time()
                def report(done, total, phase="clean"):
                    self._clean_status = dict(running=True, phase=phase, done=done, total=total, start=start)
                report(0, 0, "scan")
                try:
                    plan = self._picture_plan(s, k, now, check=True)
                    current = self._settings()

                    def previewed(p):
                        return self._plan_digest(p, current) == body.get("preview")
                    # The preview doesn't open the pictures. One found damaged now isn't a change:
                    # what goes is still among the pictures that were counted.
                    if current.smart_storage != s.smart_storage or (
                            plan.smart and not previewed(plan) and not previewed(self._picture_plan(s, k, now))):
                        raise ValueError("Storage policy changed. Preview cleanup again.")
                    r = retention.apply_screenshots(self.store, Path(self.data_dir), plan, report)
                    self._invalidate_previews()
                    report(self._clean_status["done"], self._clean_status["total"], "finish")
                    result = {**r, **self.storage()}
                except Exception:
                    self._clean_status = dict(running=False, start=start, error="failed")
                    self._invalidate_previews()
                    raise
                freed = max(0, r["bytes_before"] - r["bytes_after"])
                self._clean_status = dict(running=False, start=start, freed=freed)
                return {**result, "freed": freed}
        except jobs.Busy as e:
            return {"error": "busy", "busy_with": e.what}

    KEEP_SHOTS, KEEP_KEYS, KEEP_TEXT = (3, 7, 14, 30), (365, 1095, 1825), (365, 1825, 0)

    def storage_settings(self, body: dict) -> dict:
        """12-09 Storage page: how often to clean up, how long things are kept, low-disk warning."""
        from . import retention
        from .privacy import KEPT_PICTURES, save_settings
        s = self._settings()
        changed = False
        if "every" in body and (type(body["every"]) is not int or body["every"] not in retention.EVERY_CHOICES):
            raise ValueError("every")
        if "every_auto" in body and (body["every_auto"] is not True or "every" in body):
            raise ValueError("every_auto")
        # Older clients must not silently rewrite policy or the cleanup schedule.
        for key in STORAGE_PREFS:
            if key in body:
                raise ValueError(key)
        for key, attr, allowed in (("keep_shots", "keep_screenshots_days", self.KEEP_SHOTS),
                                   ("keep_keys", "keep_keyframes_days", self.KEEP_KEYS),
                                   ("keep_text", "keep_text_days", self.KEEP_TEXT)):
            if key in body:
                v = int(body[key])
                if v not in allowed:
                    raise ValueError(key)
                setattr(s, attr, v)
                changed = True
        if "kept_pictures" in body:
            if body["kept_pictures"] not in KEPT_PICTURES:
                raise ValueError("kept_pictures")
            s.kept_pictures = body["kept_pictures"]
            changed = True
        if changed:
            save_settings(self.data_dir, s)
        with self.store.lock:
            if "every" in body:
                self.store.set_meta(retention.EVERY, str(int(body["every"])))
                self.store.set_meta(retention.EVERY_BY, "user")
            elif body.get("every_auto"):
                from . import jobs
                previous, automatic = retention.stored_interval(self.store)
                if not automatic:
                    # A fixed daily choice is not a low-space override.
                    days = retention.recommended_every(jobs.free_bytes(self.data_dir))
                    self.store.set_meta(retention.AUTO_DAYS, str(days or previous))
                    self.store.set_meta(retention.EVERY_BY, "auto")
            if "warn_low" in body:
                self.store.set_meta("warn_low_disk", "1" if body["warn_low"] else "0")
        self._storage = None
        return self.storage()

    def storage_auto(self, body: dict) -> dict:
        """Restart the interval on enable, keeping the user's fixed or adaptive schedule."""
        from . import retention
        with self.store.lock:
            if body.get("on"):
                self.store.set_meta(retention.CONFIRMED, "1")
                self.store.set_meta(retention.LAST_AUTO, str(time.time()))
            else:
                self.store.set_meta(retention.CONFIRMED, "0")
        self._storage = None
        return self.storage()

    def pin_who(self) -> dict:
        return self._who()

    def pin_prove(self, body: dict) -> dict:
        import secrets
        how = str(body.get("method", ""))
        who = self._who()
        if how == "free":
            if not who["free"]:
                return {"error": "not_free"}
        elif how == "hello":
            from .applock import windows_verify
            v = "ok" if os.environ.get("DESKMEMORY_TEST_HELLO") == "fake" else (getattr(self, "verify", None) or windows_verify)()
            if v != "ok":
                return {"error": v}
        elif how == "email_send":
            if not who["email"]:
                return {"error": "not_signed_in"}
            if os.environ.get("DESKMEMORY_TEST_EMAIL"):
                self._test_code = f"{secrets.randbelow(10 ** 6):06d}"
                print(f"[test] PIN code for {who['to']}: {self._test_code}")
                return {"sent": True}
            lang = self._settings().ui_lang or "en"               # 12-12: the email in the app's language
            return self._relay_post("/v1/pin/code", {"for": "delete", "lang": lang} if body.get("for") == "delete"
                                    else {"lang": lang})
        elif how == "email":
            if not who["email"]:
                return {"error": "not_signed_in"}
            if os.environ.get("DESKMEMORY_TEST_EMAIL"):
                ok = str(body.get("code", "")).strip() == getattr(self, "_test_code", None)
                r = {"ok": True} if ok else {"error": "wrong_code"}
                self._test_code = None if ok else self._test_code
            else:
                r = self._relay_post("/v1/pin/check", {"code": str(body.get("code", ""))[:12]})
            if not r.get("ok"):
                return {"error": r.get("error") or "wrong_code"}
        else:
            raise ValueError("method")
        pf = secrets.token_urlsafe(18)
        self._proofs = {k: t for k, t in getattr(self, "_proofs", {}).items() if t > time.time()}
        self._proofs[pf] = time.time() + self.PROOF_S
        return {"proof": pf}

    def _use_proof(self, pf) -> None:
        exp = getattr(self, "_proofs", {}).pop(str(pf or ""), 0)
        if exp < time.time():
            raise PermissionError("confirm it's you first")

    def _use_ticket(self, tk) -> None:
        exp = getattr(self, "_tickets", {}).pop(str(tk or ""), 0)
        if exp < time.time():
            raise PermissionError("confirm it's you first")

    def forget(self, body: dict, ticket_ok: bool = False) -> dict:
        """{"ids": [...]} | {"start": ts, "end": ts} | {"ranges": [[s, e], ...]} | {"all": true};
        "preview": true only counts. Deleting needs a "ticket" from delete_ticket().
        12-11: not while a clean-up, backup or upload is packing (it would pack half of it):
        {"error": "busy", "busy_with": ...} then, and the ticket stays valid."""
        if body.get("preview"):
            return self._forget(body, ticket_ok)
        from . import jobs
        busy = self._busy_with(update=False)
        if busy and busy not in ("auto_upload", "now", "on"):
            return {"error": "busy", "busy_with": busy}
        try:
            with jobs.heavy("delete", wait=False):
                return self._forget(body, ticket_ok)
        except jobs.Busy as e:
            return {"error": "busy", "busy_with": e.what}

    def _forget(self, body: dict, ticket_ok: bool = False) -> dict:
        from . import diary
        preview = bool(body.get("preview"))
        if not preview and not ticket_ok:
            self._use_ticket(body.get("ticket"))
        if not preview:
            with self.store.lock:
                self.store.set_meta("suggestions", "")
                self._drop_paused()
        if isinstance(body.get("ranges"), list) and not body.get("all"):
            ranges = [(float(a), float(b)) for a, b in body["ranges"][:2000] if float(b) > float(a)]
            if preview:
                with self.store.lock:
                    return {"screens": len({i for a, b in ranges for i in self.store.captures_between(a, b)})}
            tot = {"deleted": 0, "pictures": 0}
            for a, b in ranges:
                r = self._forget({"start": a, "end": b}, ticket_ok=True)
                tot = {k: tot[k] + r[k] for k in tot}
            return tot
        st = self.store
        with st.lock:
            st.conn.execute("PRAGMA secure_delete = ON")       # deleted text is overwritten
            if body.get("all"):
                screens = st.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0]
                if preview:
                    return {"screens": screens, "cloud": self._settings().cloud_mode == "convenient"}
                # On a partial Drive failure keep the local source intact for retry.
                if body.get("cloud") and self._drive_backups_gone() is None:
                    return {"error": "cloud_delete"}
                for job in self.team.jobs():
                    self.team.let_go(job["chat"], deleted=True)
                paths = st.delete_everything()
                self.memory.was.clear()
                self.memory.leave_old()
                from . import connect, outside
                for source in outside.ACCOUNTS:
                    outside.account(source).forget(self.data_dir)
                connect.forget_all(self.data_dir)
                start = end = None
                if body.get("cloud"):
                    st.set_meta("acct_synced", "")
                elif self._settings().cloud_mode == "convenient":
                    # kept in Drive on purpose: stop uploading from here, or an empty memory would
                    # replace it. "Sync now" later brings it back.
                    from .privacy import save_settings
                    s2 = self._settings()
                    s2.cloud_mode = "off"
                    save_settings(self.data_dir, s2)
                    st.set_meta("acct_synced", "!deleted-here")   # turning it on again brings the copy back
            else:
                if isinstance(body.get("ids"), list):
                    ids = [int(i) for i in body["ids"][:5000]]
                    start = end = None
                else:
                    start, end = float(body["start"]), float(body["end"])
                    if not end > start:
                        raise ValueError("end must be after start")
                    ids = st.captures_between(start, end)
                if preview:
                    return {"screens": len(ids)}
                days = {datetime.fromtimestamp(ts).strftime("%Y-%m-%d") for (ts,) in st.conn.execute(
                    f"SELECT ts FROM captures WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
                paths = st.delete_captures(ids)
                if start is not None:
                    st.delete_activity_between(start, end)
                    d = datetime.fromtimestamp(start).date()
                    while datetime.combine(d, datetime.min.time()).timestamp() < end:
                        days.add(d.isoformat())
                        d += timedelta(days=1)
                for d in days:                      # day notes written from what's now gone
                    st.conn.execute("DELETE FROM meta WHERE key = ?", (diary.META + d,))
                    memories.withdraw(st.conn, "diary", d)
                    monday = (datetime.strptime(d, "%Y-%m-%d") - timedelta(
                        days=datetime.strptime(d, "%Y-%m-%d").weekday())).strftime("%Y-%m-%d")
                    st.conn.execute("DELETE FROM meta WHERE key = ?", (diary.META + "week:" + monday,))
                st.conn.commit()
                screens = len(ids)
            # A staged upload may contain the deleted records. Never resume it.
            from . import cloud
            if st.get_meta(cloud.PENDING):
                cloud._drop_pending(st, self.data_dir)
        self._invalidate_previews()
        files = self._gone_files(paths)
        if body.get("all"):
            import shutil
            from . import restore
            shutil.rmtree(self.data_dir / "opened", ignore_errors=True)
            try:
                restore.drop_earlier(self.data_dir)       # 12-26: what was there before a restore is this memory too
            except OSError:
                print("[forget] an earlier memory is in use: it goes within the hour")
            threading.Thread(target=restore.clear_dropped, args=(self.data_dir,), name="earlier", daemon=True).start()
        print(f"[forget] deleted {screens} screens, {files} pictures")
        return {"deleted": screens, "pictures": files}

    # ---- never record (12-09): apps, title words, websites, folders --------------------------
    PRIV_KINDS = {"app": "exclude_apps", "title": "exclude_title_words",
                  "site": "exclude_domains", "folder": "exclude_folders", "file": "exclude_file_words"}

    def privacy(self) -> dict:
        s = self._settings()
        since = time.time() - 30 * 86400
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT app, COUNT(*) FROM captures WHERE ts >= ? AND app != '' GROUP BY LOWER(app)"
                " ORDER BY 2 DESC LIMIT 40", (since,)).fetchall()
        excluded = {a.lower() for a in s.exclude_apps}
        seen = [{"app": a, "n": n} for a, n in rows
                if a.lower() not in excluded and not own_window(a, "")][:24]
        missing = [f for f in s.exclude_folders if sys.platform == "win32" and not os.path.isdir(f)]
        added = self._priv_added()
        day = time.time() - 86400
        recent = {kind: sorted([v for v in getattr(s, attr) if added.get(f"{kind}|{v.lower()}", 0) > day],
                               key=lambda v: -added[f"{kind}|{v.lower()}"])
                  for kind, attr in self.PRIV_KINDS.items()}
        return {"apps": s.exclude_apps, "titles": s.exclude_title_words, "sites": s.exclude_domains,
                "folders": s.exclude_folders, "files": s.exclude_file_words, "missing": missing, "recent": recent, "seen": seen, "safe_mode": s.safe_mode}

    def _priv_added(self) -> dict:
        try:
            with self.store.lock:
                d = json.loads(self.store.get_meta("privacy_added") or "{}")
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def _priv_mark(self, kind: str, value: str, old: str | None = None) -> None:
        d = self._priv_added()
        if old:
            d.pop(f"{kind}|{old.lower()}", None)
        d[f"{kind}|{value.lower()}"] = time.time()
        with self.store.lock:
            self.store.set_meta("privacy_added", json.dumps(d))

    def _norm_rule(self, kind: str, value: str) -> str:
        value = str(value or "").strip().strip('"')[:300]
        if kind == "site":
            from .browser import url_to_query
            value = url_to_query(value).split("/")[0]
        elif kind == "app" and value:
            if "\\" in value or "/" in value:              # a file the user picked (12-09)
                value = program_of(value)
            elif "." not in value and sys.platform != "darwin":   # 12-13: Mac app names have no .exe
                value += ".exe"
        elif kind == "folder" and value:
            value = value.rstrip("\\/") or value
        return value

    def _past(self, kind: str, value: str) -> list[int] | None:
        st = self.store
        if kind == "app":
            return st.captures_of_app(value)
        if kind == "title":
            return st.captures_with_title_word(value)
        return None

    def set_privacy(self, body: dict) -> dict:
        """{"op": "add"|"remove"|"count", "kind": app|title|site|folder, "value": ..., "purge": bool}"""
        from .privacy import save_settings
        kind, op = str(body.get("kind", "")), str(body.get("op", ""))
        if kind not in self.PRIV_KINDS or op not in ("add", "remove", "count", "rename"):
            raise ValueError("kind / op")
        value = self._norm_rule(kind, body.get("value"))
        if not value:
            raise ValueError("empty")
        def must_exist(f):
            if kind == "folder" and sys.platform == "win32" and not os.path.isdir(f):
                raise ValueError("folder: not found")
        if op in ("add", "count"):
            must_exist(value)                              # 12-09: a wrong folder is said at once
        if op == "rename":                                 # edit one entry in place (12-09)
            new = self._norm_rule(kind, body.get("to"))
            if not new:
                raise ValueError("empty")
            must_exist(new)
            s = self._settings()
            items = getattr(s, self.PRIV_KINDS[kind])
            low = [x.lower() for x in items]
            if value.lower() in low:
                i = low.index(value.lower())
                if new.lower() in low and low.index(new.lower()) != i:
                    del items[i]                           # became the same as another one
                else:
                    items[i] = new
                save_settings(self.data_dir, s)
            return self.privacy()
        if op == "count":
            with self.store.lock:
                ids = self._past(kind, value)
                if ids is not None:
                    return {"past": len(ids)}
                if kind == "file":
                    rows, downloads = self.store.file_rows_named(value)
                elif kind == "site":
                    rows, downloads = self.store.web_rows_by_domains([value])
                else:
                    rows, downloads = self.store.file_rows_under(value)
                return {"past": len(rows) + len(downloads)}
        s = self._settings()
        items = getattr(s, self.PRIV_KINDS[kind])
        lowered = [x.lower() for x in items]
        if op == "remove":
            if value.lower() in lowered:
                del items[lowered.index(value.lower())]
        elif value.lower() not in lowered:
            items.append(value)
        save_settings(self.data_dir, s)
        if op == "add":
            self._priv_mark(kind, value)
        deleted = 0
        if op == "add" and body.get("purge"):
            self._use_ticket(body.get("ticket"))
            with self.store.lock:
                self._drop_paused()
                self.store.conn.execute("PRAGMA secure_delete = ON")
                ids = self._past(kind, value)
                if ids is not None:
                    paths = self.store.delete_captures(ids)
                    deleted = len(ids)
                elif kind == "site":
                    deleted = self.store.delete_web_by_domains([value])
                    paths = []
                elif kind == "file":
                    deleted = self.store.delete_files_named(value)
                    paths = []
                else:
                    deleted = self.store.delete_file_events_under(value)
                    paths = []
            self._invalidate_previews()
            self._gone_files(paths)
        return {**self.privacy(), "deleted": deleted}

    # ---- delete account (12-09) ------------------------------------------------------------------
    def delete_account(self, body: dict) -> dict:
        """Ask our server to delete the account (it cancels a subscription too), then sign out
        here. "local": also delete everything recorded on this computer."""
        busy = self._stop_auto_upload()
        if busy:
            return busy
        r = self._relay_post("/v1/account/delete", {"confirm": str(body.get("confirm", ""))[:200],
                                               "feedback": str(body.get("feedback", ""))[:40],
                                               "comment": str(body.get("comment", ""))[:300]})
        if r.get("error"):
            return r
        self._drive_backups_gone()            # 12-09: nobody can open them now; don't leave them taking space
        from .privacy import save_settings
        s = self._settings()
        s.cloud_mode = "off"
        save_settings(self.data_dir, s)
        self.logout()
        if body.get("local"):
            self.forget({"all": True}, ticket_ok=True)     # the typed email was the check
        return {"deleted": True}

    def _drive_backups_gone(self) -> int | None:
        """Delete this app's backups in the user's Google Drive (the hidden folder)."""
        from . import cloud, drive
        try:
            t = cloud.drive_token(self.data_dir, self._settings())
            n = 0
            for f in drive.list_backups(t):
                drive.delete(t, f["id"])
                n += 1
            from . import packs
            n += packs.delete_all(t)                                # 12-16: the screenshot packs too
            return n
        except (cloud.CloudError, drive.DriveError) as e:
            print(f"[delete] Drive backups not removed: {type(e).__name__}")
            return None

    def logout(self, *, remote=False) -> dict:
        with self._session_guard:
            return self._sign_out(remote)

    def _sign_out(self, remote):
        self.stop_phone(forget=True)
        self._stop_auto_upload()                # signing out never waits; this just stops it
        self.incoming.clear()
        self._switched = remote
        if not remote:
            self.account_release()
        self._claimed = False
        if self.recorder:
            self.recorder.pause(False, reason="device")
        # 12-09: the Drive connection and cloud backup are the account's: signing in as someone
        # else must never upload this memory into THEIR Drive. Signing in again offers it again.
        from . import cloud
        from .privacy import save_settings
        (Path(self.data_dir) / cloud.REFRESH_FILE).unlink(missing_ok=True)
        s = self._settings()
        if s.cloud_mode == "convenient":
            s.cloud_mode = "off"
            save_settings(self.data_dir, s)
        with self.store.lock:
            self.store.set_meta("ui:cloud_ask", "")
            self._drop_paused(account=True)
        from . import ask
        p = Path(self.data_dir) / ask.RELAY_TOKEN_FILE
        if p.exists():
            p.unlink()
        self._me = None
        self._me_known(b"", forget=True)
        self._signin_settled()
        return {"signed_in": False}

    def search(self, q: str) -> dict:
        t0 = time.perf_counter()
        with self.store.lock:
            hits = self.store.search(q, limit=50)
            web = self.store.search_web(q, limit=10)
            files = self.store.find_files(q, limit=5)
            found = self._notes_alive(notes_mod.search(self.store, q))
            from . import uploads
            ups = uploads.search(self.store, q, 10)
            hj = with_near(self.store.conn, [hit_json(h) for h in hits])
            suggestions = []
            if not hits and q.strip():
                # Only the interactive UI may surface uncertain code matches.
                # Keep them out of exact counts, timelines and AI evidence.
                from .code_search import suggest
                suggestions = with_near(self.store.conn, [
                    dict(hit_json(h), suggestion=token) for token, h in suggest(self.store, q, limit=5)])
        return {"clips": self.clips.history.rows(q)[:10] if self.clips and q.strip() else [],
                "q": q, "ms": round((time.perf_counter() - t0) * 1000, 1),
                "hits": hj, "suggestions": suggestions, "web": [web_json(w) for w in web],
                "files": [file_json(f) for f in files], "notes": found, "uploads": ups}

    def _notes_alive(self, found: list[dict]) -> list[dict]:
        """Notes on screenshots that were deleted since: not shown (call with the lock held)."""
        out = []
        for n in found:
            if n["kind"] == "shot":
                row = self.store.conn.execute("SELECT ts, app, window_title, image_path FROM captures WHERE id = ?", (n.get("id"),)).fetchone()
                if not row:
                    continue
                n = {**n, "ts": row[0], "app": row[1], "title": row[2], "image": _kind(row[3])}
            elif n["kind"] == "sess":
                row = self.store.conn.execute("SELECT id FROM captures WHERE ts BETWEEN ? AND ? ORDER BY ts LIMIT 1",
                                              (n.get("start", 0), n.get("end", 0))).fetchone()
                if not row:
                    continue
                n = {**n, "id": row[0]}
            out.append(n)
        return out

    def notes_all(self) -> dict:
        with self.store.lock:
            return {"notes": notes_mod.load(self.store)}

    def notes_set(self, body: dict) -> dict:
        kind = str(body.get("kind", ""))
        with self.store.lock:
            if kind == "shot" and body.get("text"):
                key = body.get("key") or notes_mod.key_of(kind, body)
                if not self.store.conn.execute("SELECT 1 FROM captures WHERE id=?",
                                               (str(key).removeprefix("shot:"),)).fetchone():
                    raise ValueError("no such screenshot")
            notes_mod.set_note(self.store, kind, body, str(body.get("text", "")))
        return self.notes_all()

    def capture(self, cid: int) -> dict | None:
        with self.store.lock:
            row = self.store.conn.execute(
                "SELECT id, ts, image_path, app, window_title FROM captures WHERE id = ?",
                (cid,)).fetchone()
            if not row:
                return None
            prev = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts < ? ORDER BY ts DESC LIMIT 1", (row[1],)).fetchone()
            nxt = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts > ? ORDER BY ts LIMIT 1", (row[1],)).fetchone()
            text = self.store.capture_text(cid)
            # the film strip under the big picture: a few screens before and after
            before = self.store.conn.execute(
                "SELECT id, ts, image_path FROM captures WHERE ts < ? ORDER BY ts DESC LIMIT ?",
                (row[1], STRIP)).fetchall()
            after = self.store.conn.execute(
                "SELECT id, ts, image_path FROM captures WHERE ts > ? ORDER BY ts LIMIT ?",
                (row[1], STRIP)).fetchall()
            near = None if row[2] else near_shot(self.store.conn, row[1], row[3] or "", row[4] or "")
        strip = [{"id": i, "ts": ts, "image": _kind(p)}
                 for i, ts, p in [*reversed(before), (row[0], row[1], row[2]), *after]]
        return {"id": row[0], "ts": row[1], "image": _kind(row[2]), "app": row[3],
                **({"detail": True} if _has_detail(row[2]) else {}),
                "title": row[4], "text": text, "prev": prev and prev[0], "next": nxt and nxt[0],
                "strip": strip, "near": near}

    def _picture_key(self, cid: int) -> tuple | None:
        # The recorder's automatic cleanup may run on a different connection.
        # Recheck both before serving a hit and after a slow decode/OCR.
        row = self.store.conn.execute(
            "SELECT id, ts, image_path, dhash FROM captures WHERE id=? AND image_path != ''", (cid,)).fetchone()
        return row if row and (self.data_dir / row[2]).is_file() else None

    def thumb(self, cid: int, width: int) -> bytes | None:
        """A small copy for the film strip (full screenshots are 1-2 MB each)."""
        with self.store.lock:
            pic = self._picture_key(cid)
            if pic is None:
                return None
            key = (pic, width)
            if key in self._thumbs:
                return self._thumbs[key]
        im = self._picture_pixels(cid, pic)
        if im is None:
            return None
        import io
        im.thumbnail((width, width * 2))
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=75)
        with self.store.lock:
            if self._picture_key(cid) != pic:
                return None
            if len(self._thumbs) >= 300:
                self._thumbs.clear()
            self._thumbs[key] = buf.getvalue()
            return self._thumbs[key]

    def image(self, cid: int) -> bytes | None:
        from .regions import portable
        data = self._stored_image(cid)
        return portable(data) if data is not None else None

    def _picture_pixels(self, cid, identity):
        # Avoid a 4K lossless re-encode and a second decode on thumbnails
        # and text selection. The caller rechecks identity before caching.
        from . import crypto, regions, retention
        from PIL import Image
        if identity[2].endswith(".dmd.enc"):
            path = retention.managed_media(self.data_dir, identity[2])
            try:
                return crypto.open_image(self.store.key, path)
            except FileNotFoundError:
                return None
        data = self._stored_image(cid)
        if data is None:
            return None
        return regions.decode(data) if regions.is_region(data) else Image.open(io.BytesIO(data))

    def _stored_image(self, cid: int) -> bytes | None:
        with self.store.lock:
            row = self.store.conn.execute(
                "SELECT image_path FROM captures WHERE id = ?", (cid,)).fetchone()
        if not row or not row[0]:
            return None
        path = self.data_dir / row[0]
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return None
        if path.suffix == ".enc":
            from . import delta
            data = delta.resolve(self.store.key, path, decrypt_bytes(self.store.key, data))
        return data

    # ---- 12-10: pictures and files you add by hand (uploads.py) ----------------------------
    def _local_ocr(self):
        """Share this window's local OCR engine across imports and text selection."""
        with self._ocr_guard:
            if self._ocr is None and sys.platform in ("darwin", "win32"):
                from .ocr import MultiOcr
                self._ocr = MultiOcr()   # Vision on macOS, Windows.Media.Ocr on Windows
            return self._ocr

    def upload(self, name: str, raw: bytes, ts: float | None, mt: float | None = None) -> dict:
        """One picture or file, sent as the request body. ts: put it on this time ("today");
        otherwise its own time: a photo's "taken" time, else the file's modified time (mt)."""
        from . import uploads
        name = _upload_name(name)
        if not raw:
            raise ValueError("empty")
        if len(raw) > uploads.MAX:
            raise ValueError("too_big")
        self._storage = None                                # the room it takes shows at once
        if uploads.is_picture(name):
            try:
                ocr = self._local_ocr()
            except Exception as e:                          # noqa: BLE001 (kept without text)
                diagnostics.record(self.data_dir, "ocr", e)
                ocr = None
            from PIL import UnidentifiedImageError
            try:
                with self.store.lock:
                    return uploads.add_picture(self.store, Path(self.data_dir), raw, name, ts, ocr, fallback=mt)
            except UnidentifiedImageError:                  # mislabeled file, not a failed write
                pass
        with self.store.lock:
            return uploads.add_file(self.store, Path(self.data_dir), raw, name, ts or mt)

    def upload_keep(self, body: dict) -> dict:
        """12-10: keep a copy of a file DeskMemory saw (Files: hover a row > Keep a copy) in the
        file library, so it's still there if the original is deleted or moved."""
        from . import uploads
        path = str(body.get("path", ""))
        with self.store.lock:
            known = self.store.conn.execute(
                "SELECT 1 FROM file_events WHERE path = ? UNION SELECT 1 FROM web_downloads WHERE target_path = ? LIMIT 1",
                (path, path)).fetchone()
            have = uploads.kept_paths(self.store).get(path.lower())
        if not known:
            raise ValueError("unknown file")
        if have:
            return {"kind": "file", "id": have, "already": True}
        if not os.path.isfile(path):
            return {"error": "missing"}
        size = os.path.getsize(path)
        if size > uploads.MAX:
            return {"error": "too_big"}
        raw = Path(path).read_bytes()
        self._storage = None
        with self.store.lock:
            return uploads.add_file(self.store, Path(self.data_dir), raw, os.path.basename(path), os.path.getmtime(path), src=path)

    def upload_open(self, body: dict) -> dict:
        """Open an uploaded file (a decrypted copy in <data>/opened, cleared at the next start),
        or save a copy to Downloads."""
        from . import uploads
        with self.store.lock:
            got = uploads.read(self.store, Path(self.data_dir), int(body.get("id", 0)))
        if not got:
            return {"error": "missing"}
        name, raw = got
        if body.get("how") == "save":
            folder = Path.home() / "Downloads"
            if not folder.is_dir():
                folder = Path(self.data_dir) / "exports"
        else:
            folder = Path(self.data_dir) / "opened" / str(int(time.time() * 1000))
        folder.mkdir(parents=True, exist_ok=True)
        stem, ext = os.path.splitext(name)
        path, n = folder / name, 2
        while path.exists():
            path, n = folder / f"{stem} ({n}){ext}", n + 1
        path.write_bytes(raw)
        from .osopen import open_path, reveal               # 12-14: the Mac too
        reveal(path) if body.get("how") == "save" else open_path(path)
        return {"path": str(path)}

    def upload_delete(self, body: dict) -> dict:
        """One uploaded file (id), or several (ids)."""
        from . import uploads
        ids = [int(x) for x in body.get("ids") or [body.get("id", 0)]]
        with self.store.lock:
            n = sum(uploads.delete(self.store, Path(self.data_dir), i) for i in ids)
        self._storage = None
        return {"deleted": n}

    def uploads_list(self) -> dict:
        from . import uploads
        with self.store.lock:
            return {"items": uploads.listing(self.store, Path(self.data_dir)), "pins": uploads.lib_pins(self.store)}

    def lib_pins(self, body: dict) -> dict:
        """12-10: what's pinned to the top of the file / screenshot library, top first."""
        from . import uploads
        with self.store.lock:
            uploads.set_lib_pins(self.store, str(body.get("kind", "")), body.get("ids") or [])
        return self.uploads_list()

    def capture_words(self, cid: int) -> dict:
        """12-10: the words in a screenshot and where they are, to select and copy a bit of it
        (read again from the picture with local OCR: the recorder keeps only the text)."""
        with self.store.lock:
            key = self._picture_key(cid)
            if key is None:
                return {"error": "no_picture", "lines": []}
            if key in self._words_cache:
                return self._words_cache[key]
        try:
            pic = self._picture_pixels(cid, key)
            if pic is None:
                return {"error": "no_picture", "lines": []}
            if pic.mode != "RGB":
                pic = pic.convert("RGB")
            ocr = self._local_ocr()
            if ocr is None:
                return {"error": "no_ocr", "lines": []}
            lines = ocr.best_words(pic)
        except Exception as e:                              # noqa: BLE001 (no OCR here: the page says so)
            diagnostics.record(self.data_dir, "ocr", e)
            return {"error": "no_ocr", "lines": []}
        out = {"w": pic.width, "h": pic.height,
               "lines": [[{"t": t, "x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1)} for t, (x, y, w, h) in line]
                         for line in lines if line]}
        with self.store.lock:
            if self._picture_key(cid) != key:
                return {"error": "no_picture", "lines": []}
            if len(self._words_cache) >= 40:
                self._words_cache.clear()
            self._words_cache[key] = out
            return out

    def save_capture(self, body: dict) -> dict:
        """Right-click > Save as picture (12-09): native image in Downloads (decrypted: the
        user asked for a copy to share), then shown in File Explorer."""
        import base64
        import re
        cid = int(body.get("id"))
        ext, edited = ".jpg", False
        if body.get("png"):                                 # 12-10: the edited picture (marks, turned)
            raw = str(body["png"]).split(",", 1)[-1]
            data = base64.b64decode(raw, validate=True)
            if data[:8] == b"\x89PNG\r\n\x1a\n":
                ext = ".png"
            elif data[:3] != b"\xff\xd8\xff":
                raise ValueError("not a picture")
            edited = True
        else:
            data = self.image(cid)
        if data is None:
            return {"error": "no_picture"}
        if not edited:
            from .shotcodec import image_type
            ext, _ = image_type(data)
        c = self.capture(cid) or {}
        app_name = re.sub(r"\.exe$", "", str(c.get("app") or ""), flags=re.I)
        name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", f"DeskMemory {datetime.fromtimestamp(c.get('ts') or time.time()):%Y-%m-%d %H%M} {app_name}")
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            folder = Path(self.data_dir) / "exports"
            folder.mkdir(parents=True, exist_ok=True)
        base = " ".join(name.split()) + (" edited" if edited else "")
        path, n = folder / f"{base}{ext}", 2
        while path.exists():
            path, n = folder / f"{base} ({n}){ext}", n + 1
        path.write_bytes(data)
        from .osopen import reveal                          # 12-14: the Mac too
        reveal(path)
        return {"path": str(path)}

    def gallery(self, d: str) -> dict:
        """Every screenshot of a day that still has its picture (newest first), for the
        Gallery page; plus which days have pictures at all (for its calendar)."""
        start = datetime.strptime(d, "%Y-%m-%d")
        a, b = start.timestamp(), (start + timedelta(days=1)).timestamp()
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT id, ts, app, window_title, image_path, dhash FROM captures"
                " WHERE ts >= ? AND ts < ? AND image_path != '' ORDER BY ts DESC", (a, b)).fetchall()
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM captures"
                " WHERE image_path != '' ORDER BY 1")]
        from . import uploads
        with self.store.lock:
            kept = uploads.kept_shots(self.store)
        shots = [{"id": cid, "ts": ts, "app": app or "", "title": title or "", "image": _kind(rel), "kept": cid in kept, "hash": dhash}
                 for cid, ts, app, title, rel, dhash in rows if not own_window(app or "", title or "")]
        return {"day": d, "days": days, "shots": shots}

    def shots_keep(self, body: dict) -> dict:
        """12-10: keep screenshots in the screenshot library (clean-up never shrinks them), or let them go."""
        from . import uploads
        ids = [int(x) for x in body.get("ids") or [body.get("id", 0)]]
        with self.store.lock:
            n = uploads.keep_shots(self.store, ids, bool(body.get("on", True)))
        self._storage = None
        return {"changed": n}

    def day(self, d: str) -> dict:
        """A day as sessions: consecutive screenshots of the same window = one block."""
        start = datetime.strptime(d, "%Y-%m-%d")
        a, b = start.timestamp(), (start + timedelta(days=1)).timestamp()
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT id, ts, app, window_title, image_path FROM captures"
                " WHERE ts >= ? AND ts < ? ORDER BY ts", (a, b)).fetchall()
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM captures ORDER BY 1")]
        sessions: list[dict] = []
        for cid, ts, app, title, rel in rows:
            s = sessions[-1] if sessions else None
            if s and s["app"] == app and s["title"] == title and ts - s["end"] <= SESSION_GAP:
                s["end"], s["count"] = ts, s["count"] + 1
                if not s["cover"] and rel:
                    s["cover"] = cid
            else:
                sessions.append({"first": cid, "start": ts, "end": ts, "count": 1, "app": app,
                                 "title": title, "cover": cid if rel else None})
        from . import diary
        with self.store.lock:
            blocks = diary.facts(self.store, d, timeline=True)["periods"]     # 12-11: the simple timeline
        return {"day": d, "days": days, "sessions": sessions, "periods": blocks}

    def day_find(self, d: str, q: str) -> dict:
        """Timeline search (12-08): when, on day `d`, was `q` on screen? The page already
        matches app names and window titles itself; this adds the words inside the screens."""
        q = (q or "").strip()[:100]
        if not q:
            return {"q": "", "hits": []}
        start = datetime.strptime(d, "%Y-%m-%d")
        a, b = start.timestamp(), (start + timedelta(days=1)).timestamp()
        with self.store.lock:
            hits = self.store.search(q, limit=500, since=a, until=b)
        return {"q": q, "hits": [{"id": h.id, "ts": h.ts, "last_ts": h.last_ts or h.ts,
                                  "snippet": h.snippet} for h in hits
                                 if not own_window(h.app, h.window_title)]}

    def watched(self, chat):
        """The page asks how far the answer is: the user has this chat in front of them."""
        with self._progress_lock:
            if progress := self._chat_progress.get(chat):
                progress["_seen"] = time.monotonic()

    def chat_progress(self, chat):
        """taken: how many of the additions to the question ("added") have reached the AI. The others wait.
        text: what the AI has written of its answer so far. title: what it is thinking about."""
        with self._progress_lock:
            progress = self._chat_progress.get(chat)
            if not progress:
                return {}
            out = {**{k: v for k, v in progress.items() if not k.startswith("_")},
                   "taken": progress["_first"] + len(progress["_live"].taken)}
        if draft := progress.get("_draft"):
            out.update({k: v for k, v in (("text", draft.so_far()), ("title", draft.title)) if v})
        return out

    def recent_players(self):
        """Local, user-invoked picker. Only ID#tag candidates, never a whole OCR line."""
        from .uploads import UPLOAD_APP
        since = consent.since(self.data_dir)
        if not since or not self._settings().ai_enabled:
            return []
        players = []
        now = time.time()
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT id,app FROM captures WHERE ts BETWEEN ? AND ? AND app IS NOT ? ORDER BY ts DESC LIMIT 80",
                (max(since, now - 7200), now, UPLOAD_APP)).fetchall()
            for cid, app in rows:
                text = self.store.capture_text(cid)[:8000]
                if not re.search(r"valorant|league of legends|leagueclient|overwatch|英雄联盟|英雄聯盟|"
                                 r"无畏契约|特戰英豪|守望先锋|riot games|teamfight tactics|云顶之弈",
                                 str(app) + "\n" + text, re.I) or self._sensitive_screens([text]):
                    continue
                for name in re.findall(r"(?<![\w@.])([\w-]{2,20}#[A-Za-z0-9]{2,6})(?![\w.])", text):
                    if name not in players:
                        players.append(name)
                    if len(players) == 12:
                        return players
        return players

    def _drop_paused(self, *, account: bool = False) -> None:
        """Questions that were stopped halfway can't go on any more. account: somebody else may be signed in now."""
        with self.store.lock:
            self._paused.prune(all_items=True)
            self.team.forget(account)

    def _ask_session(self):
        from .ask import RELAY_TOKEN_FILE, load_ai_key
        cfg = self._settings()
        if cfg.ai_provider != "relay":
            return ""
        return paused.session(cfg.ai_relay_url, load_ai_key(self.data_dir, RELAY_TOKEN_FILE))

    def ask(self, question: str, chat: str = "", model: str = "", attach: dict | None = None,
            *, online: bool = False, interactive: bool = False, resume_id: str = "",
            cancel_resume: bool = False, web: str = "off", project: str = "", progress: dict | None = None) -> dict:
        if chat and project:                       # its first question makes it one of the project's chats
            with self.store.lock:
                if projects.get(self.store, project) and not projects.item(self.store, chat):
                    projects.put(self.store, chat, project, "chat")
        if not resume_id and not cancel_resume:
            if chat and not online and (waits := self.team.waiting(chat)):
                # A task waits in this chat until it is its turn. It gets this along with it, and begins.
                turn = self._with(waits, [{"text": question, "attach": attach}])
                return self._begin(chat, turn, model=model, web=web, attach=[attach] if attach else None)()
            return self._ask(question, chat, model, attach, online, interactive, web=web)
        if not cancel_resume and (interactive is not True or self._preview()):
            return {"error": "resume_expired"}
        # The page knows only a random local handle. Never replace a stored
        # question or model with fields supplied in a Continue request.
        owner = self._ask_session()
        with self.store.lock:
            saved = self._paused.load(self.store.key, resume_id, owner, chat)
            if not saved:
                return {"error": "resume_expired"}
            if resume_id in self._paused.running:
                return {"error": "resume_busy"}
            if cancel_resume:
                if chat:
                    turn = self._with(saved["turn"], (saved["checkpoint"] or {}).get("added", []))
                    self._finish_turn(chat, dict(turn, error="resume_cancelled",
                                      points=saved["pause"]["points"], online=saved["online"]), resume_id)
                self._paused.discard(resume_id)
                self.team.ended()
                return {"cancelled": True}
            self._paused.running.add(resume_id)
        try:
            return self._ask(saved["turn"]["q"], chat, saved["model"], None, saved["online"], True, saved, progress=progress)
        finally:
            with self.store.lock:
                self._paused.running.discard(resume_id)

    def _resume(self, chat: str, handle: str):
        """Returns what goes on with a question that had stopped for want of Credits. The page can follow it from now on."""
        progress = self._follow(chat)

        def run() -> dict:
            try:
                return self.ask("", chat, interactive=True, resume_id=handle, progress=progress)
            finally:
                self._unfollow(chat, progress)
        return run

    def web_answer(self, body: dict) -> dict:
        """The user's reply to "may the AI open this page?"."""
        with self._progress_lock:
            progress = self._chat_progress.get(str(body.get("c", ""))) or {}
            wait = progress.get("_wait")
        if not wait or wait["id"] != body.get("id"):
            return {"ok": False}
        with progress["_live"].changed:
            wait["yes"] = body.get("yes") is True
            progress["_live"].changed.notify_all()
        return {"ok": True}

    def _approve_web(self, progress, wanted, watched=True):
        """wanted: [{"page", "query"}], pages whose address the user hasn't given in this chat. watched: they are
        waiting for this answer. Otherwise they are only asked when they have the chat open."""
        if not watched and time.monotonic() - progress.get("_seen", -1e9) > LOOKING:
            return False
        wait, live = {"id": secrets.token_hex(8)}, progress["_live"]
        stage = "confirm_pages" if len(wanted) > 1 else "confirm_page"
        with self._progress_lock:
            progress.update(stage=stage, confirm={"id": wait["id"], "wanted": wanted}, _wait=wait)
        with live.changed:                         # no reply: answer without the web
            waiting = len(live.added)
            live.changed.wait_for(lambda: "yes" in wait or live.cut or len(live.added) > waiting, WEB_CONFIRM_S)
        with self._progress_lock:
            progress.pop("confirm", None)
            progress.pop("_wait", None)
            progress["stage"] = "review"
        return wait.get("yes", False)

    # ---- while the AI works on a question: stop it, or say something more (live.py)
    def _follow(self, chat):
        """From now on the page can see how far the answer is, stop it and add something."""
        progress = {"stage": "prepare", "tools": 0, "_live": Live(), "_first": 0}      # _first: additions it begins with
        with self._progress_lock:
            progress["_before"] = self._chat_progress.get(chat)
            if chat:
                self._chat_progress[chat] = progress
        return progress

    def _unfollow(self, chat, progress):
        with self._progress_lock:              # only its own: another question may be under way by now
            if self._chat_progress.get(chat) is progress:
                del self._chat_progress[chat]

    def answering(self) -> set[str]:
        """The chats the AI works in at the moment."""
        with self._progress_lock:
            return set(self._chat_progress)

    def live(self, chat: str) -> Live | None:
        with self._progress_lock:
            return progress["_live"] if (progress := self._chat_progress.get(chat)) else None

    def looking(self) -> bool:
        """Does the user have the app in front of them?"""
        return time.monotonic() - self._looked < LOOKING

    def ask_stop(self, body: dict) -> dict:
        """ok False: there is nothing left to stop."""
        with self._progress_lock:
            progress = self._chat_progress.get(str(body.get("c", "")))
        return {"ok": bool(progress) and progress["_live"].stop()}

    def ask_add(self, body: dict) -> dict:
        """More for the question that is being answered. It waits until the AI is done with its round. now: the AI
        drops what it is doing for it. When the answer is there already it is the next question, and the page gets
        that turn as "next"."""
        chat, text = str(body.get("c", ""))[:40], str(body.get("text", "")).strip()
        attach = body.get("attach") if isinstance(body.get("attach"), dict) else None
        if not chat or not text:
            raise ValueError("nothing to add")
        item = {"text": text, "attach": attach, "file": self._attached(attach), "web": str(body.get("web", "")),
                "model": str(body.get("model", ""))[:60]}
        return {"ok": True} if self.add_to(chat, item, now=body.get("now") is True) else {
            "ok": True, "next": self._go_on(chat, [item])}

    def add_to(self, chat: str, item: dict, *, now: bool = False) -> bool:
        """False: nothing is being answered there any more."""
        with self._progress_lock:
            progress = self._chat_progress.get(chat)
        if not progress or not progress["_live"].add(item, now=now):
            return False
        with self.store.lock:                      # it shows up in the chat, also after a reload
            if turn := progress.get("_turn"):
                self._finish_turn(chat, dict(self._with(turn, progress["_live"].said), pending=True,
                                             _request=progress["_request"]), progress["_request"])
        return True

    def ask_now(self, body: dict) -> dict:
        """What waits goes to the AI at once: it drops what it is doing. ok False: nothing does."""
        with self._progress_lock:
            progress = self._chat_progress.get(str(body.get("c", "")))
        return {"ok": bool(progress) and progress["_live"].hurry()}

    def _go_on(self, chat: str, items: list[dict]) -> dict:
        """Ask what came too late for the last answer, all of it as one question."""
        first, *more = items
        turn = {**self._new_turn(first["text"], first["attach"]), **{k: first[k] for k in ("by", "pages", "timed") if first.get(k)}}
        turn = self._with(turn, more)
        work = self._begin(chat, turn, model=items[-1]["model"], web=items[-1]["web"], attach=[x["attach"] for x in items if x["attach"]])
        threading.Thread(target=work, name="ask", daemon=True).start()
        return {"att": turn["att"], **self._said(turn), "taken": len(more)}

    def _begin(self, chat: str, turn: dict, *, question: str = "", model: str = "", web: str = "off", attach=None, notes=()):
        """Get a question ready that doesn't come straight from the page. Returns what answers it: the page can follow that
        like any other chat. turn: it may wait in the chat already (team.py). question: what the AI is asked, if that is
        not what the chat shows. notes: what else goes along with it, [(what it is, the text)]."""
        handle, progress, was = secrets.token_hex(16), self._follow(chat), turn["ts"]
        if turn.pop("waits", None):
            turn["ts"] = self._new_turn("", None)["ts"]
        with self.store.lock:
            self._save_turn(chat, turn["q"], dict(turn, pending=True, _request=handle), instead=was)
            self.team.began(chat, was, turn["ts"])
            progress.update(_request=handle, _turn=turn, _first=len(turn.get("added", [])))

        def run() -> dict:
            try:
                result = self._ask(question or turn["q"], chat, model, attach, False, True, web=web, progress=progress, turn=turn, notes=notes)
            except Exception as e:                 # a bug
                from . import crash
                crash.record(self.data_dir, e, "web")
                result = {"error": str(e)}
            if result.get("error") and not result.get("paused"):         # the chat may have it already
                self._finish_turn(chat, {**self._with(turn, progress["_live"].said), "error": result["error"]}, handle)
                self.team.ended()
            return result
        return run

    @staticmethod
    def _said(turn: dict) -> dict:
        """What the page shows of the question, when its answer comes."""
        return {"q": turn["q"], "added": turn.get("added", []), "ts": turn["ts"]}

    @classmethod
    def _attached(cls, attach: dict | list | None) -> str:
        if isinstance(attach, list):
            return "\n\n".join(filter(None, map(cls._attached, attach)))
        return (f"[Attached file: {str(attach.get('name', 'file'))[:80]}]\n" + str(attach["text"])[:ATTACH_CHARS]
                if attach and attach.get("text") else "")

    _turn_no = itertools.count()     # a turn is known by its time, and the clock of Windows moves in steps of 16 ms

    def _new_turn(self, question: str, attach: dict | None) -> dict:
        """An attached text file stays with the chat, the way the AI gets it (redacted)."""
        from . import addresses
        links, text = {}, self._attached(attach)
        addresses.hide(text, links)
        return {"q": question, "att": (attach or {}).get("name", ""), "ts": time.time() + next(self._turn_no) * 1e-6,
                **({"file": addresses.Addresses().given(text)} if text else {}),
                **({"links": list(links.values())[:200]} if links else {})}

    def _with(self, turn: dict, items: list[dict]) -> dict:
        """A turn with what was added to the question. "q" has all of it, "added" the later parts once more.
        by, timed, pages: of what the main chat of the project has added (team.py)."""
        turn = dict(turn)
        for x in items:
            more = self._new_turn(x["text"], x["attach"])
            turn["q"] += "\n\n" + x["text"]
            turn["added"] = turn.get("added", []) + [{"q": x["text"], "att": more["att"], **{k: x[k] for k in ("by", "timed") if x.get(k)}}]
            if x.get("pages"):
                turn["pages"] = turn.get("pages", []) + x["pages"]
            if more.get("file"):
                turn["file"] = "\n\n".join(filter(None, [turn.get("file"), more["file"]]))
            if more.get("links"):
                turn["links"] = (turn.get("links", []) + more["links"])[:200]
        return turn

    def _paid_later(self, chat: str, ts: float, points: int) -> None:
        """What an answer has cost, when that is known only after the page has shown it."""
        with self.store.lock, self.store.conn:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
            turns = json.loads(row[0]) if row else []
            for turn in turns:
                if turn.get("ts") == ts:
                    turn["points"] = points
                    self.store.conn.execute("UPDATE chats SET turns = ? WHERE id = ?", (json.dumps(turns, ensure_ascii=False), chat))
        self._me = None

    def _ask(self, question, chat, model, attach, online, interactive, saved=None, web="off", progress=None, turn=None, notes=()):
        """progress, turn, notes: of a question that _begin has got ready."""
        progress = progress or self._follow(chat)
        before = progress.pop("_before")
        if before and before["_live"].over:
            before["_live"].done.wait(10)          # so that its answer goes along with this question
        try:
            return self._answer(question, chat, model, attach, online, interactive, saved, web, progress, turn, notes)
        finally:
            progress["_live"].over = True
            self._unfollow(chat, progress)
            progress["_live"].done.set()
            self.team.ended()

    def _answer(self, question, chat, model, attach, online, interactive, saved, web, progress, begun, notes):
        from . import addresses, connect, conversation
        from .__main__ import make_asker
        from .ask import Answer, ProviderError, RelayProvider, scope
        from .clipboard import own_clips_question
        from .config import Config
        from .learn import FIRST
        from .team import Orders, asked, asks
        # Check the real plan before reading private context or writing a turn.
        # A preview never grants access, and a paid pack works independently.
        cfg = self._settings()
        account = {}
        generation = self._paused.generation
        live = progress["_live"]
        handle = saved["pause"]["resume_id"] if saved else progress.get("_request") or secrets.token_hex(16)
        explicit = interactive is True and bool(question.strip()) and cfg.ai_provider == "relay"
        if saved:
            if not explicit:
                return {"error": "resume_expired"}
            account = self._me_real(fresh=True)
            remaining = paused.available(account)
            if self._ask_session() != saved["owner"]:
                return {"error": "resume_expired"}
            if remaining is None:
                return dict(saved["pause"], balance_unverified=True)
            if saved.get("user") and account.get("user") != saved["user"]:
                return {"error": "resume_expired"}
            if remaining < saved["pause"]["required_points"]:
                return dict(saved["pause"], resets_at=account.get("resets_at"))
        elif (cfg.ai_enabled or explicit) and cfg.ai_provider == "relay":
            account = self._me_real()
        if account and (self._preview() == "gift" or (_pending_gift(account) and account.get("why") != "credits")):
            return {"error": "gift_pending"}
        asker, why = make_asker(Config(data_dir=self.data_dir), self.store,
                                relay_model="" if model == "auto" else model, interactive=explicit)
        if not asker:
            return {"error": self._no_ai(why)}
        t0 = time.perf_counter()
        if model and model != "auto":
            asker.auto = None
            asker.provider.model = self._version_of(account, model)
        asker.lang = cfg.ui_lang
        provider = asker.provider
        how = projects.answers(self.store, chat)       # what is set for this chat, when it is in a project
        records = not how or how["records"]    # may the AI search this computer?
        ours = saved["turn"] if saved else begun or {}
        by = ours.get("by", "")                # "main": the main chat of the project has asked this (team.py)
        # Only a server that knows the new policy may be asked for it. A saved question
        # keeps the choices it was sent with (they are in its checkpoint).
        features = account.get("features") or []
        asker.assistant = "assistant" in features or cfg.ai_provider != "relay"
        if how and not saved:
            if cfg.ai_provider == "relay" and "projects" not in features and account.get("ai", True):
                # Never an answer that ignores the instructions. (Without a plan the server refuses by itself.)
                return {"error": account.get("error") or ("Relay 401" if account.get("expired") else "projects_off")}
            asker.records, asker.effort = records, how["effort"]
        if "auto_web" in features and explicit:
            live.offline = (saved["checkpoint"] or {}).get("web") != "auto" if saved else web != "auto"
            if web == "auto":
                asker.web = web
                if account.get("web"):         # how much one question may look up, by the plan
                    asker.lookups = account["web"]
        owner = ""
        if isinstance(provider, RelayProvider):
            owner = paused.session(provider.url, provider.key)
            provider.allow_pause = True
            provider.can_stop, provider.tells = "stop" in features, "live" in features
            live.alone = online or not provider.can_stop
        if chat:
            asker.live = provider.live = live

            def late(points):
                with provider.counting:
                    provider.spent = getattr(provider, "spent", 0) + points
                if live.over and live.done.wait(10) and not live.owing:
                    self._paid_later(chat, turn_info["ts"], provider.spent)

            live.late = late
        if ours.get("points"):                 # what the first attempt has cost, when this is another one
            provider.spent = ours["points"]
        if saved:
            if owner != saved["owner"] or generation != self._paused.generation:
                return {"error": "resume_expired"}
            provider.resume_id = saved["ticket"]
            provider.spent = saved["pause"]["points"]
            provider.thinking = saved["thinking"]
        elif owner:
            remaining = paused.available(account)
            if remaining is not None and remaining < (20 if online else 1):
                provider.quota_reached = "points"
        clips = []
        if online:
            if attach or not question.strip() or len(question) > 1200:
                return {"error": "Invalid web query"}
        if (not saved and not online and records and self.clips and self.clips.history.prefs.get("ai") == "1"
                and (own_clips_question(question) if asker.assistant else
                     not scope.preflight(question, supplied=bool(attach)))):
            clips = self.clips.history.matches(question)
            if clips:
                asker.clip_context = json.dumps([
                    [time.strftime("%Y-%m-%d %H:%M", time.localtime(r["ts"])), r["app"], r["value"][:300]]
                    for r in clips if r["kind"] in ("text","code","url")], ensure_ascii=False)
        old = self.chat_get(chat, whole=True) if chat else None
        turns = [x for x in (old or {}).get("turns", []) if not begun or x.get("ts") != begun["ts"]]
        asker.addresses = addresses.of_chat(turns)
        for url in ours.get("pages") or []:
            asker.addresses.note(url)
        teamwork, orders = bool(how) and asker.assistant and ("team" in features or cfg.ai_provider != "relay"), None
        if how and not saved:
            asker.project = projects.brief(self.store, how, asker.addresses.given, team=teamwork)
        if teamwork:
            orders = asker.orders = Orders(self.store, how, self.answering() - {chat}, summing=bool(ours.get("sum")), lang=cfg.ui_lang)
            if not ours.get("sum"):
                notes = [*notes, *orders.news(turns)]
        asker.notes = [(what, asker.addresses.seen(text)) for what, text in notes]
        asker.mine, asker.team = by != "main", bool(by)
        file = self._attached(attach)
        full = question + ("\n\n" + file if file else "")
        turn_info = saved["turn"] if saved else begun or self._new_turn(question, attach)
        if saved:
            progress["_first"] = len(turn_info.get("added", []))
        history = [(x["q"], said, x["memory"]) if x.get("memory") else (x["q"], said)
                   for x in turns if (said := conversation.answered(x))]
        # How much of a chat may go along. A server that doesn't say so gets the last few exchanges.
        size = (account.get("chat") if cfg.ai_provider == "relay" else conversation.OWN_KEY) if asker.assistant and chat else None
        if size:
            asker.earlier = conversation.versions(turns, size["most"], size["short"],
                                                  asked=scope.tokens(question + file) + sum(scope.tokens(text) for _, text in asker.notes))
        remember = memories.prefs(self.store)
        # A chat in a project can do without the memories. One of a project with its own still has those.
        used = not how or how["memory"]
        may_note = used or how["project"]["own"]
        if asker.assistant and (remember["use"] and used or how and how["project"]["own"]) and (
                "memory" in features or cfg.ai_provider != "relay"):
            asker.notebook = Notebook(self.store, chat=chat, keep=self._in_play([x for x in turns if x.get("answer")]),
                                      was=self.memory.was, stay=any((x.get("window") or {}).get("memory") for x in turns),
                                      project=how and how["project"], all=remember["use"] and used, mine=asker.mine)
        if asker.assistant and "past_chats" in features and may_note:
            with self.store.lock:              # only when there are any
                asker.past_chats = bool(self.store.conn.execute("SELECT 1 FROM chats WHERE id <> ? LIMIT 1", (chat,)).fetchone())
        asker.may_ask = bool(chat) and interactive is True and ("choices" in features or cfg.ai_provider != "relay")
        # The user knows that the AI looks there only when they ask something. So never for a scheduled task (team.py).
        if asker.assistant and asked(ours) and (cfg.ai_provider != "relay" or account.get("apps") is not None):
            asker.apps = connect.Lookup(self.data_dir, turns, account.get("apps"))
        asker.chat = chat
        number = len(turns) + 1
        if saved and chat:
            number = next((i for i, t in enumerate(turns, 1) if t.get("resume_id") == handle), None)
            if number is None:
                return {"error": "resume_expired"}
        if chat:
            progress["_request"] = handle
            if not saved:
                # 12-09: the question is saved the moment you send it (the chat shows up in the list
                # right away, "answering…"), so leaving the page and coming back never loses it
                with self.store.lock:
                    progress["_turn"] = turn_info
                    if not begun:
                        self._save_turn(chat, question, dict(self._with(turn_info, live.said), pending=True, _request=handle))
                if remember["learn"] and "auto_memory" in features and may_note and not by:
                    self.memory.begin(turn_info["ts"])
                if asker.assistant and explicit and number <= FIRST and not by:
                    self.memory.name(chat)     # what the list of chats calls it

            def stage(code):
                with self._progress_lock:
                    progress["stage"] = code
                    if code.startswith(("search_", "read_")):
                        progress["last"] = code
                        progress["tools"] += 1

            def did(steps):
                with self._progress_lock:      # copies: the next step changes them
                    progress["did"] = [dict(step) for step in steps]

            def draft(new):
                with self._progress_lock:
                    progress["_draft"] = new

            asker.on_stage, asker.on_did, asker.on_draft = stage, did, draft
            asker.approve_web = lambda wanted: self._approve_web(progress, wanted, watched=not by)
        try:
            if online:
                a = asker.online(question, cfg.ui_lang)
            elif saved:
                a = asker.continue_ask(saved["checkpoint"])
            else:
                a = asker.ask(full, history=history)
        except Cut:                                  # while it searched the web the old way
            a = Answer(text="", stopped=True, online=online)
        except Exception as e:                       # ProviderError, or anything: never leave it "answering"
            rest = live.finish()
            turn_info = self._with(turn_info, live.taken)
            whole = self._with(turn_info, rest)
            if not getattr(e, "quota", None) and not getattr(e, "maintenance", False):
                diagnostics.record(self.data_dir, "ai", e)
            failure = {"error": str(e), **self._said(whole)}
            if getattr(e, "quota", None) == "points":
                failure.update(quota="points", points=getattr(provider, "spent", 0))
                if owner:
                    expires = saved["pause"]["expires_at"] if saved else time.time() + paused.TTL
                    failure.update(paused=True, resume_id=handle, online=online,
                                   required_points=getattr(e, "required_points", 20 if online else 1),
                                   resets_at=account.get("resets_at"),
                                   expires_at=min(expires, getattr(e, "expires_at", expires)))
                    if not online:                   # the AI gets it when the question goes on
                        asker.checkpoint["added"] = [{**x, "kept": True, "file": (text := asker.addresses.given(x["file"])),
                                                      "attach": x["attach"] and dict(x["attach"], text=text.partition("\n")[2])}
                                                     for x in rest]
                    state = dict(chat=chat, turn=turn_info, owner=owner, user=account.get("user"), pause=failure,
                                 model=provider.model, thinking=provider.thinking, online=online,
                                 ticket=provider.resume_id, checkpoint=None if online else asker.checkpoint)
                    with self.store.lock:
                        if generation != self._paused.generation or self._ask_session() != owner:
                            return {"error": "resume_expired"}
                        self._paused.save(self.store.key, handle, state)
                    self._me = None
            elif saved and isinstance(e, ProviderError) and e.code != 410 and (
                    provider.resume_id or provider.spent == saved["pause"]["points"]):
                # A failed connection or transient provider error leaves the
                # original ticket usable. Never submit it on a retry timer.
                new = [x for x in live.taken + rest if not x.get("kept")]
                return dict(saved["pause"], balance_unverified=True, **({"next": self._go_on(chat, new)} if new else {}))
            if chat and not self._finish_turn(chat, {**whole, **failure}, handle):
                self._paused.discard(handle)
                return {"error": "resume_expired"}
            if how and failure.get("paused"):
                self.team.later(how["project"], chat, {**whole, **failure})
            if saved and not failure.get("paused"):
                self._paused.discard(handle)
            if not isinstance(e, ProviderError):
                raise
            return failure
        finally:
            if asker.apps:
                asker.apps.close()
        # What the user added has reached the AI, or else it is the next question. When they stopped the answer
        # it stays where it is, except for what they wrote after that.
        rest = live.finish()
        needs_user = bool(a.choices)
        if how and how["chat"]["part"] and not a.stopped:
            a.text, open_question = asks(a.text)
            needs_user = needs_user or open_question
        go_on = [x for x in rest if not a.stopped or live.go_on and x.get("later")]
        turn_info = self._with(turn_info, live.taken + [x for x in rest if x not in go_on])
        with self.store.lock:
            src = []
            for cid in a.sources:
                row = self.store.conn.execute(
                    "SELECT id, ts, image_path, app, window_title FROM captures WHERE id = ?",
                    (cid,)).fetchone()
                if row:
                    src.append({"id": row[0], "ts": row[1], "image": _kind(row[2]),
                                "app": row[3], "title": row[4]})
            with_near(self.store.conn, src)
        out = {"clips": clips, "answer": a.text, "sources": src, "files": getattr(a, "files", []), "sites": getattr(a, "sites", []),
               "sent": a.sent, "steps": a.steps,
               "s": round(time.perf_counter() - t0, 1), "model": a.model,
               "points": getattr(asker.provider, "spent", 0 if a.model == "DeskMemory" else None), "turn": number,
               **self._said(turn_info)}
        if a.stopped:
            out.update(stopped=True, model=a.model if a.text else "", points=out["points"] or (0 if owner else None))
        if live.owing and owner:
            out.update(owing=True, points=None)
        if online:
            out.update(online=True, widget=a.widget)
        if a.web:
            out["web"] = a.web
        if a.did:
            out["did"] = a.did
        if a.choices:
            out["choices"] = a.choices
        if orders and orders.chats and not a.stopped:
            out["team"] = orders.chats         # the chats it gives work to
        if a.apps:
            out["apps"] = a.apps
        mem = {}
        if asker.notebook and (asker.notebook.shown or asker.notebook.changes):
            mem = {"sent": asker.notebook.shown[:40], "used": a.used, "changes": asker.notebook.changes}
            out["mem"] = self._memory_view(mem)
        if getattr(asker.provider, "quota_reached", None) == "points":
            out["quota"] = "points"
        if chat:      # kept for the Chats page ("sent", the context shown once, is not kept)
            turn = {**turn_info,
                    **{k: out[k] for k in ("answer", "sources", "files", "sites", "steps", "s", "model", "points")}}
            if getattr(a, "memory", None):
                turn["memory"] = a.memory
            if online:
                turn.update(online=True, widget=a.widget)
            if a.stopped:
                turn["stopped"] = True
            if a.web:
                turn["web"] = a.web
            if a.did:
                turn["did"] = a.did
            if a.choices:
                turn["choices"] = a.choices
            if a.apps:
                turn["apps"] = a.apps
            if mem:
                turn["mem"] = mem
            if getattr(a, "window", None):
                turn["window"] = a.window
            if how and needs_user:
                turn["asks"] = True
            with self.store.lock:
                if out.get("team"):
                    turn["team"] = out["team"]
                done = self._finish_turn(chat, turn, handle)
                if done and how and not a.stopped:
                    projects.note(self.store, chat, asks=needs_user)
                if done and out.get("team"):
                    self.team.begin(how["project"]["id"], turn, orders)
            if done and asker.assistant and explicit and number <= FIRST and not by:
                self.memory.name(chat)         # when the question alone didn't say what it is about
            if done and explicit and not online and a.steps and not a.stopped:
                if remember["learn"] and "auto_memory" in features and may_note and not by:
                    self.memory.add(chat, turn["ts"])
                    out["noting"] = True       # the page looks again in a moment
                if size:
                    self.memory.summarize(chat, size["short"])
            if done and go_on:
                out["next"] = self._go_on(chat, go_on)
        if saved:
            self._paused.discard(handle)
        return out

    # ---- small things the page remembers (12-08): e.g. "the welcome was shown" -------------
    # Kept in the database, not the page: the app window forgets browser storage on close.
    # "luck" (12-08): the day you sank the basketball easter egg, so the stamp shows all that day
    # "bored": the day you clicked the little brain a thousand times, same kind of stamp
    # seen: the version whose "what's new" you've already seen; upd_auto: "0" = don't check GitHub
    # upd_toast: the newer version we've already announced (the corner notice shows once per version)
    FLAGS = ("guides", "welcomed", "luck", "bored", "game", "seen", "upd_auto", "upd_download", "upd_beta", "upd_toast", "boot_ask", "signin_ask", "nudge", "mute_boot", "mute_signin",
             "trial3", "trial1", "lowdisk", "cloud_ask", "owner_kept",
             "nav_order", "week_told", "week_seen", "prefs",   # prefs (12-11): the pages' choices, JSON; game: a test override (`deskmemory game soccer`)
             "rescue")                                         # what was picked when the memory couldn't be opened (rescue.py)

    def flag(self, name: str) -> dict:
        if name not in self.FLAGS:
            return {"error": "unknown"}
        with self.store.lock:
            v = self.store.get_meta("ui:" + name) or ""
        result = {"name": name, "on": v not in ("", "0"), "value": v}
        if name == "luck":
            result["pending"] = self.learned("luck")
        return result

    def set_flag(self, body: dict) -> dict:
        name = str(body.get("name", ""))
        if name not in self.FLAGS:
            return {"error": "unknown"}
        limit = {"prefs": 4000, "guides": 1600}.get(name, 120)
        value = str(body.get("value", ""))[:limit] if "value" in body else ("1" if body.get("on", True) else "0")
        if name in ("upd_beta", "upd_auto", "upd_download"):
            with self._update_guard:
                with self.store.lock:
                    self.store.set_meta("ui:" + name, value)
                if name == "upd_beta":
                    self._last_update = self._queued_update = None
                    if not self.beta_channel():
                        self._updater().leave_beta()
                elif value == "0" and self._queued_update and not self._queued_update[1]:
                    self._queued_update = None
                return self.flag(name)
        with self.store.lock:
            if name == "luck" and value == datetime.now().strftime("%Y-%m-%d") and not self.store.get_meta("luck:first"):
                self.store.set_meta("luck:first", "pending")
            self.store.set_meta("ui:" + name, value)
        return self.flag(name)

    # ---- the little speaker (12-09): what the app told you, kept so you can read it again ------
    # A prompt you answered (any button) is kept as read: no red dot. One you never answered
    # (you closed the window on it, or a corner notice faded by itself) stays unread: the red
    # dot is how you hear about it, instead of being asked again and again.
    NOTICE_KINDS = ("signin", "boot", "whatsnew", "update", "folder", "trial", "lowdisk", "drivefull", "drivelow", "restored", "weekly", "pace",
                    "tidyday", "diskfull", "pcfit", "learned", "bring", "expired", "settings", "rescued")
    NOTICE_KEEP = 50
    # "bring" (12-25): the window that offers a new user to import what they have goes on in the speaker once it is
    # closed, until they say "Not now" there or import something. A week later it comes back once, and that's it.
    BRING_AGAIN = 7 * 86400

    def _notices_raw(self) -> list:
        try:
            items = json.loads(self.store.get_meta("notices") or "[]")
        except ValueError:
            items = []
        items = [x for x in items if isinstance(x, dict) and x.get("kind") in self.NOTICE_KINDS
                 # Older versions suggested uploading less often. That choice is gone (12-23).
                 and not (x["kind"] == "pcfit" and "cloud_every_min" in (x.get("args") or []))]
        bring = [x for x in items if x["kind"] == "bring" and self._due(x)]
        return [x for x in items if x not in bring[:-1]]        # the second time takes the place of the first

    def notices(self) -> dict:
        note = getattr(self, "_restored_note", None)
        if note is not None:                                    # once, after a restore swapped in (12-09)
            self._restored_note = None
            if note.get("rescue"):                              # a new memory for one that can't be opened (rescue.py)
                return self.notice_op({"op": "add", "kind": "rescued", "args": [note.get("old", "")]})
            return self.notice_op({"op": "add", "kind": "restored",
                                   "args": []})
        with self.store.lock:
            items = self._notices_raw()
            bring = any(x["kind"] == "bring" for x in items)
            if bring:
                from . import importing
                if importing.anything(self.store):                      # done: nothing more to say
                    items = [x for x in items if x["kind"] != "bring"]
                    self.store.set_meta("notices", json.dumps(items))
            items = sorted(self._shown(items), key=lambda x: float(x.get("ts") or 0))
        if bring and self.outside_status()["job"].get("running"):       # it's on its way
            items = [x for x in items if x["kind"] != "bring"]
        return {"items": items[::-1], "unread": sum(1 for x in items if not x.get("read"))}

    @staticmethod
    def _due(x: dict) -> bool:
        """12-11: a note held back ("after": a new user, see jobs.settled_at) shows from then on."""
        return float(x.get("after") or 0) <= time.time()

    @classmethod
    def _shown(cls, items: list) -> list:
        now = time.time()
        return [x for x in items if cls._due(x) and (x.get("kind") == "bring"
                or now - max(float(x.get("after") or 0), float(x.get("ts") or 0)) < 14*86400)]

    def notice_op(self, body: dict) -> dict:
        op = body.get("op")
        with self.store.lock:
            items = self._notices_raw()
            new_id = ""
            if op == "add":
                kind = body.get("kind")
                if kind not in self.NOTICE_KINDS:
                    raise ValueError("unknown notice")
                args = [str(a)[:400 if kind == "rescued" else 40] for a in (body.get("args") or [])[:3]]    # rescued: a path
                new_id = secrets.token_hex(4)
                items.append({"id": new_id, "kind": kind, "args": args, "ts": time.time(), "read": False})
                if kind == "bring":
                    again = time.time() + self.BRING_AGAIN
                    items.append({"id": secrets.token_hex(4), "kind": kind, "args": [], "ts": again, "after": again, "read": False})
                items = items[-self.NOTICE_KEEP:]
            elif op in ("read", "popped"):                    # popped: its bubble was shown, that happens once
                ids = set(map(str, body.get("ids") or []))
                for x in self._shown(items):                  # one still held back stays unread
                    if body.get("all") or x["id"] in ids:
                        x[op] = True
            elif op == "later":                               # "bring" only: the second time is a week from now
                items = [x for x in items if x["kind"] != "bring" or not self._due(x)]
                for x in items:
                    if x["kind"] == "bring":
                        x["ts"] = x["after"] = time.time() + self.BRING_AGAIN
            else:
                raise ValueError("unknown op")
            self.store.set_meta("notices", json.dumps(items))
        return {**self.notices(), "id": new_id}

    # ---- what's new (12-08): the update log, and "is there a newer version?" ---------------
    def changelog(self) -> dict:
        from . import __version__
        from .changelog import CHANGES, REPO_URL
        from .packaged import is_packaged
        reason = "" if self._preview() == "update" else self._updater().block_reason()
        return {"version": __version__, "repo": REPO_URL, "entries": CHANGES,
                "can_download": not reason, "update_block": reason,
                "store": is_packaged() or self._preview() == "store"}

    def update_check(self, force: bool = False) -> dict:
        with self._update_guard:
            return self._check_release(force)

    def _check_release(self, force: bool) -> dict:
        from .changelog import check
        from .packaged import is_packaged
        p = self._preview()
        if is_packaged() or p == "store":
            return {"store": True}                   # the Microsoft Store updates it by itself
        if p == "update":
            from . import __version__
            return {"current": __version__, "latest": "9.9.9", "newer": True, "date": "2027-01-01",
                    "url": "https://github.com/ronzma17/DeskMemory/releases", "self_update": True,
                    "notes": "(preview) - Faster search\n- A new game for the brain"}
        if not force and self.flag("upd_auto")["value"] == "0":
            return {"off": True}                     # automatic checks switched off: don't ask GitHub
        out = check(self.store, force=force, beta=self.beta_channel())
        u = self._updater()
        asset = out.get("dmg_url" if sys.platform == "darwin" else "zip_url")
        eligible = u.can_self_update()
        out["self_update"] = bool(asset and out.get("sums_url") and eligible)
        if out.get("newer") and not out["self_update"]:
            out["update_block"] = "asset" if eligible else u.block_reason()
        if self._queued_update and not out.get("error") and (
                not out["self_update"] or not out.get("newer") or self._queued_update[0]["latest"] != out["latest"]):
            self._queued_update = None  # the selected release has changed or is no longer offered
        self._last_update = out
        if (out["self_update"] and out.get("newer") and self.flag("upd_auto")["value"] != "0"
                and self.flag("upd_download")["value"] != "0" and not self._queued_update
                and u.snapshot()["phase"] == "idle"):
            self._start_or_queue(out, manual=False)
        return out

    def beta_channel(self) -> bool:
        """Only beta builds follow prereleases. Ignore stale opt-ins on stable builds."""
        from . import __version__
        from .changelog import is_beta
        return is_beta(__version__) and self.flag("upd_beta")["value"] != "0"

    # ---- one-click update (12-08, updater.py) ------------------------------------------------
    def _updater(self):
        with self._update_guard:
            if not getattr(self, "_upd", None):
                from .updater import Updater
                self._upd = Updater(self.data_dir)
            return self._upd

    def _start_or_queue(self, info: dict, *, manual: bool) -> dict:
        """Under _update_guard, reserve the job like a restore. Never wait on the network here."""
        u = self._updater()
        with self._job_lock:
            state = u.snapshot()
            if state["phase"] not in ("idle", "error"):
                return state
            busy = self._busy_with(update=False)
            if busy:
                self._queued_update = (info, manual)
                return dict(state, phase="deferred", version=info["latest"], waiting=busy)
            self._queued_update = None
            return u.start(info)

    def update_start(self) -> dict:
        from .packaged import is_packaged
        with self._update_guard:
            if is_packaged():
                return {"phase": "idle", "store": True}
            if self._preview() == "update":
                return self._updater().start({"latest": "9.9.9"}, preview=True)
            info = getattr(self, "_last_update", None) or self.update_check(force=True)
            if not info.get("newer") or not info.get("self_update") or not self._updater().can_self_update():
                return {"phase": "error", "error": "no-update"}
            return self._start_or_queue(info, manual=True)

    def update_progress(self) -> dict:
        with self._update_guard:
            state = self._updater().snapshot()
            if self._queued_update:
                state.update(phase="deferred", version=self._queued_update[0]["latest"],
                             waiting=self._busy_with(update=False) or "")
            return state

    def background_update(self):
        """Also runs with just the tray. Return True to retry promptly after a busy job."""
        from .packaged import is_packaged
        with self._update_guard:
            if is_packaged() or not self._updater().can_self_update():
                self._queued_update = None
                return False
            if self._updater().snapshot()["phase"] not in ("idle", "error"):
                return False
            if self._busy_with(update=False):
                return True
            if self._queued_update:
                info, manual = self._queued_update
                self._queued_update = None
                if manual or (self.flag("upd_auto")["value"] != "0" and self.flag("upd_download")["value"] != "0"):
                    self._start_or_queue(info, manual=manual)
            else:
                self.update_check()
            return bool(self._queued_update)

    def update_on_exit(self):
        """Only for Quit in the tray. A restore relaunch and window close do not use this."""
        u = getattr(self, "_upd", None)
        if not u or u.preview or u.snapshot()["phase"] != "ready":
            return
        with self._job_lock:
            if not self._busy_with(update=False):
                u.install(None, restart=False)

    UPDATE_POLL = 5

    def update_install(self) -> dict:
        """An explicit restart waits for backup, restore and cleanup to finish."""
        u = self._updater()
        with self._job_lock:
            state = u.snapshot()
            if state["phase"] != "ready" or state.get("waiting"):
                return state
            busy = self._busy_with(update=False)
            if not busy:
                quit_app = getattr(self.recorder, "quit", None) if self.recorder else None
                return u.install(quit_app or (lambda: os._exit(0)))
            u._set(waiting=busy)

        def later() -> None:
            end = time.monotonic() + 6 * 3600
            while time.monotonic() < end:
                time.sleep(self.UPDATE_POLL)
                if u.snapshot()["phase"] != "ready":
                    return
                what = self._busy_with(update=False)
                u._set(waiting=what or "")
                if not what:
                    self.update_install()
                    return
            u._set(waiting="")

        threading.Thread(target=later, name="update-wait", daemon=True).start()
        return u.snapshot()


    # ---- chats (12-04): every conversation is kept and can be reopened ---------------------
    def _save_turn(self, chat: str, question: str, turn: dict, instead: float | None = None) -> None:
        """instead: "ts" of the one that has waited for this."""
        now = time.time()
        with self.store.lock:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
            turns = [x for x in (json.loads(row[0]) if row else []) if instead is None or x.get("ts") != instead] + [turn]
            with self.store.conn:
                if row:
                    self.store.conn.execute("UPDATE chats SET turns = ?, updated = ? WHERE id = ?",
                                            (json.dumps(turns, ensure_ascii=False), now, chat))
                else:
                    self.store.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, ?)",
                                            (chat, question.strip()[:80], now, now,
                                             json.dumps(turns, ensure_ascii=False)))

    PENDING_MAX = 300      # an "answering…" turn older than this: the app was closed while it waited

    def _finish_turn(self, chat: str, turn: dict, handle: str) -> bool:
        """Replace only this exact pending/paused turn. Never recreate a deleted chat."""
        with self.store.lock, self.store.conn:
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
            turns = json.loads(row[0]) if row else []
            for i, current in enumerate(turns):
                if (current.get("_request") or current.get("resume_id")) == handle:
                    turns[i] = turn
                    self.store.conn.execute("UPDATE chats SET turns = ?, updated = ? WHERE id = ?",
                                            (json.dumps(turns, ensure_ascii=False), time.time(), chat))
                    return True
            return False

    def _settle(self, turns: list, chat: str) -> list:
        """An "answering…" turn left from a closed app can't finish any more: say so. One that this app
        is still working on may take longer."""
        now, working = time.time(), self._chat_progress.get(chat, {}).get("_request", "")
        for x in turns:
            if x.get("pending") and x.get("_request") != working and now - float(x.get("ts") or 0) > self.PENDING_MAX:
                x.pop("pending", None)
                x["error"] = "interrupted: DeskMemory was closed while answering"
        return turns

    def chat_list(self, *, inside: bool = False) -> dict:
        """Every chat, by title. 12-23: there is no limit any more, so only the ones that can still be
        answering are taken apart. inside: only those of projects, which the page looks at every few seconds.
        unread: something has happened there since the user last had it open, and no other chat says so."""
        only = " AND id IN (SELECT id FROM project_items WHERE kind = 'chat' AND project <> '')" if inside else ""
        with self._progress_lock:
            busy = set(self._chat_progress)
        with self.store.lock:
            rows = self.store.conn.execute(f"SELECT id, title, updated FROM chats WHERE 1{only} ORDER BY updated DESC").fetchall()
            recent = self.store.conn.execute(f"SELECT id, turns FROM chats WHERE updated > ?{only}",
                                             (time.time() - self.PENDING_MAX - 60,)).fetchall()
            pins = json.loads(self.store.get_meta("pinned_chats") or "[]")
            theirs = {x["id"]: x for x in projects.items(self.store, kind="chat")}
            jobs = {x["chat"]: x["state"] for x in projects.items(self.store, kind="job")}
        busy |= {i for i, turns in recent if any(y.get("pending") for y in self._settle(json.loads(turns or "[]"), i))}
        out = [{"id": i, "title": t, "updated": u, "busy": i in busy, "pinned": i in pins,
                **({"project": theirs[i]["project"], "state": (state := projects.state(theirs[i], u, i in busy, job=jobs.get(i, ""))),
                    "unread": u > max(theirs[i]["seen"], theirs[i]["told"]) and state not in ("busy", "done")} if i in theirs else {})}
               for i, t, u in rows]
        # 12-09: pinned chats first, newest pin on top unless rearranged (12-10: dragging sets the order)
        out.sort(key=lambda c: (not c["pinned"], -pins.index(c["id"]) if c["pinned"] else -(c["updated"] or 0)))
        return {"chats": out}

    def chat_pin(self, body: dict) -> dict:
        cid, on = str(body.get("id", ""))[:40], bool(body.get("on", True))
        with self.store.lock:
            pins = [p for p in json.loads(self.store.get_meta("pinned_chats") or "[]") if p != cid]
            if on:
                pins.append(cid)
            self.store.set_meta("pinned_chats", json.dumps(pins[-50:]))
        return self.chat_list()

    # ---- 12-10: each day of the Timeline, Gallery and Files has its own Pinned section ----------
    DAYPIN_PAGES = ("day", "gallery", "files", "sites")
    DAYPIN_KEEP = ("key", "kind", "id", "ts", "end", "app", "title", "path", "name", "domain")

    def _daypins(self) -> dict:
        try:
            v = json.loads(self.store.get_meta("day_pins") or "{}")
        except ValueError:
            v = {}
        return v if isinstance(v, dict) else {}

    def daypins_get(self, page: str, d: str) -> dict:
        """The pinned things of one page on one day, top first. A pinned screenshot or
        stretch whose screenshots were deleted since is dropped."""
        if page not in self.DAYPIN_PAGES:
            raise ValueError("page")
        with self.store.lock:
            allp = self._daypins()
            pins = [x for x in allp.get(f"{page}|{d}", []) if isinstance(x, dict)]
            alive = []
            for x in pins:
                if x.get("kind") in ("shot", "sess") and x.get("id") is not None:
                    if not self.store.conn.execute("SELECT 1 FROM captures WHERE id = ?", (int(x["id"]),)).fetchone():
                        continue
                alive.append(x)
            if len(alive) != len(pins):
                allp[f"{page}|{d}"] = alive
                self.store.set_meta("day_pins", json.dumps(allp, ensure_ascii=False))
        return {"page": page, "day": d, "pins": alive}

    def daypins_set(self, body: dict) -> dict:
        """op "add" (on top), "remove", or "order" (keys, top first)."""
        page, d, op = str(body.get("page", "")), str(body.get("day", ""))[:10], str(body.get("op", ""))
        if page not in self.DAYPIN_PAGES or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            raise ValueError("page or day")
        with self.store.lock:
            allp = self._daypins()
            pins = [x for x in allp.get(f"{page}|{d}", []) if isinstance(x, dict)]
            if op == "add":
                it = body.get("item") or {}
                item = {k: it[k] for k in self.DAYPIN_KEEP if k in it and isinstance(it[k], (str, int, float))}
                item = {k: (v[:500] if isinstance(v, str) else v) for k, v in item.items()}
                if not item.get("key"):
                    raise ValueError("key")
                pins = [item] + [x for x in pins if x.get("key") != item["key"]]
            elif op == "remove":
                pins = [x for x in pins if x.get("key") != body.get("key")]
            elif op == "order":
                keys = [k for k in body.get("keys") or [] if isinstance(k, str)]
                by = {x.get("key"): x for x in pins}
                pins = [by[k] for k in keys if k in by] + [x for x in pins if x.get("key") not in keys]
            else:
                raise ValueError("op")
            allp[f"{page}|{d}"] = pins[:200]
            if not pins:
                allp.pop(f"{page}|{d}", None)
            self.store.set_meta("day_pins", json.dumps(allp, ensure_ascii=False))
        return self.daypins_get(page, d)

    def chat_pins_order(self, body: dict) -> dict:
        """12-10: the pinned chats in the order the user dragged them into (top first)."""
        ids = [str(x)[:40] for x in body.get("ids") or [] if isinstance(x, str)]
        with self.store.lock:
            pins = json.loads(self.store.get_meta("pinned_chats") or "[]")
            new = [i for i in ids if i in pins] + [p for p in reversed(pins) if p not in ids]
            self.store.set_meta("pinned_chats", json.dumps(list(reversed(new))[-50:]))
        return self.chat_list()

    def chat_get(self, chat: str, *, whole: bool = False) -> dict | None:
        """whole: also what the turns hold for the AI only."""
        with self.store.lock:
            row = self.store.conn.execute("SELECT id, title, updated, turns FROM chats WHERE id = ?",
                                          (chat,)).fetchone()
        if not row:
            return None
        from . import conversation
        turns = self._settle(json.loads(row[3] or "[]"), chat)
        owner = self._ask_session() if any(t.get("paused") for t in turns) else ""
        for turn in turns:
            for key in () if whole else conversation.KEPT:
                turn.pop(key, None)
            turn.pop("_request", None)
            if turn.get("waits") and not self.team.jobs(chat=chat):       # it is from another computer, and that one sees to it
                del turn["waits"]
                turn["stopped"] = True
            if turn.get("paused") and not self._paused.load(self.store.key, turn.get("resume_id"), owner, chat):
                turn["error"] = "resume_expired"
                for key in ("paused", "resume_id", "quota", "expires_at", "required_points", "resets_at"):
                    turn.pop(key, None)
        for turn in turns:
            if turn.get("mem"):
                turn["mem"] = self._memory_view(turn["mem"])
            if turn.get("pending") and turn.get("added") and not whole:
                turn["taken"] = self.chat_progress(chat).get("taken", len(turn["added"]))
        # 12-11: a picture may have been cleaned up since the answer: say so now, with a stand-in
        with self.store.lock:
            for tn in turns:
                for x in tn.get("sources") or []:
                    if isinstance(x, dict) and x.get("id"):
                        r = self.store.conn.execute("SELECT image_path FROM captures WHERE id = ?", (x["id"],)).fetchone()
                        x["image"] = _kind(r[0]) if r else ""
                        x.pop("near", None)
                with_near(self.store.conn, [x for x in tn.get("sources") or [] if isinstance(x, dict)])
        return {"id": row[0], "title": row[1], "updated": row[2], "turns": turns}

    def chat_rename(self, body: dict) -> dict:
        title = " ".join(str(body.get("title", "")).split())[:80]
        if not title:
            raise ValueError("empty title")
        with self.store.lock, self.store.conn:
            self.store.conn.execute("UPDATE chats SET title = ? WHERE id = ?", (title, str(body.get("id", ""))[:40]))
        return self.chat_list()

    def export_text(self, body: dict) -> dict:
        """Save a chat as a text file in Downloads and show it in Explorer (12-09: share)."""
        import re
        name = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(body.get("name", "DeskMemory")))
        name = " ".join(name.split())[:60] or "DeskMemory"
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            folder = Path(self.data_dir) / "exports"
            folder.mkdir(parents=True, exist_ok=True)
        path, n = folder / f"{name}.md", 2
        while path.exists():
            path, n = folder / f"{name} ({n}).md", n + 1
        path.write_text(str(body.get("text", "")), encoding="utf-8")
        from .osopen import reveal                          # 12-14: the Mac too
        reveal(path)
        return {"path": str(path)}

    # ---- Files page (12-09): what happened to files, what was downloaded, which sites ----------
    NOISE_EXT = (".tmp", ".crdownload", ".part", ".partial", ".download", ".lnk", ".ini", ".lock")

    @staticmethod
    def _noise_file(path: str) -> bool:
        name = str(path).replace("\\", "/").rsplit("/", 1)[-1].lower()
        return name.startswith(("~$", ".~", "~lock")) or name.endswith(Api.NOISE_EXT) or name in ("desktop.ini", "thumbs.db")

    def files_day(self, d: str) -> dict:
        """One day: every file touched (one row per file, following renames and moves),
        what was downloaded, and the websites visited."""
        from .browser import domain_of
        day0 = datetime.strptime(d, "%Y-%m-%d").timestamp()
        day1 = day0 + 86400
        with self.store.lock:
            ev = self.store.conn.execute(
                "SELECT ts, kind, path, src_path, size FROM file_events WHERE ts >= ? AND ts < ?"
                " AND kind != 'snapshot' AND is_dir = 0 ORDER BY ts, id", (day0, day1)).fetchall()
            dls = self.store.conn.execute(
                "SELECT ts, target_path, url, page_url, size FROM web_downloads WHERE ts >= ? AND ts < ?"
                " ORDER BY ts", (day0, day1)).fetchall()
            web = self.store.conn.execute(
                "SELECT ts, url, title, domain, COALESCE(duration, 0) FROM web_visits WHERE ts >= ? AND ts < ?"
                " ORDER BY ts", (day0, day1)).fetchall()
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM file_events WHERE kind != 'snapshot'"
                " UNION SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM web_downloads"
                " UNION SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM web_visits ORDER BY 1")]
        files: dict[str, dict] = {}                 # current path -> one row
        def row(path, ts):
            r = files.get(path)
            if not r:
                r = files[path] = {"path": path, "first": ts, "last": ts, "kinds": [], "size": None,
                                   "from": None, "was": None, "site": None, "page": None}
            return r
        steps = [(ts, kind, path, src, size, None, None) for ts, kind, path, src, size in ev] + \
                [(ts, "downloaded", target, None, size, url, page) for ts, target, url, page, size in dls]
        steps.sort(key=lambda x: x[0])
        for ts, kind, path, src, size, url, page in steps:
            if self._noise_file(path) and kind != "moved":
                continue
            if kind == "moved" and src:
                old = files.pop(src, None)
                if self._noise_file(path):
                    continue
                r = old or row(path, ts)
                r["path"] = path
                files[path] = r
                if r["was"] is None:
                    r["was"] = src
                folder = lambda x: x.replace("/", "\\").rsplit("\\", 1)[0].lower()   # noqa: E731 (Windows paths, any OS)
                same_dir = folder(src) == folder(path)
                kind = "renamed" if same_dir else "moved"
            else:
                r = row(path, ts)
            if kind == "downloaded":
                r["site"] = domain_of(url or "") or None
                r["page"] = page or None
                r["kinds"] = [k for k in r["kinds"] if k != "created"]
            if kind == "created" and "downloaded" in r["kinds"]:
                continue
            if kind not in r["kinds"]:
                r["kinds"].append(kind)
            r["last"] = max(r["last"], ts)
            if size:
                r["size"] = size
        out = []
        for r in files.values():
            p = r["path"]
            r["name"] = p.replace("/", "\\").rsplit("\\", 1)[-1]
            r["folder"] = p.replace("/", "\\").rsplit("\\", 1)[0] if "\\" in p.replace("/", "\\") else ""
            r["exists"] = os.path.exists(p) if sys.platform == "win32" else ("deleted" not in r["kinds"])
            r["kind"] = "deleted" if r["kinds"] and r["kinds"][-1] == "deleted" else \
                "downloaded" if "downloaded" in r["kinds"] else \
                "created" if "created" in r["kinds"] else \
                r["kinds"][-1] if r["kinds"] else "modified"
            out.append(r)
        out.sort(key=lambda r: -r["last"])
        sites: dict[str, dict] = {}
        for ts, url, title, dom, dur in web:
            dom = dom or domain_of(url) or "?"
            x = sites.setdefault(dom, {"domain": dom, "visits": 0, "seconds": 0, "first": ts, "last": ts, "pages": {}})
            x["visits"] += 1
            x["seconds"] += dur or 0
            x["last"] = ts
            pg = x["pages"].setdefault(url, {"url": url, "title": title or url, "visits": 0, "last": ts})
            pg["visits"] += 1
            pg["last"] = ts
            if title:
                pg["title"] = title
        site_list = sorted(sites.values(), key=lambda x: (-x["visits"], -x["last"]))
        for x in site_list:
            x["pages"] = sorted(x["pages"].values(), key=lambda p: -p["last"])[:8]
        from . import uploads
        with self.store.lock:
            ups = uploads.day(self.store, day0, day1)
            days = sorted(set(days) | set(uploads.days(self.store)))
        with self.store.lock:
            kept = uploads.kept_paths(self.store)
        for r in out:
            r["kept"] = kept.get(r["path"].lower())         # 12-10: a copy is in the file library
        return {"day": d, "days": days, "files": out[:600], "sites": site_list[:200], "uploads": ups}

    def downloads_all(self, q: str = "", limit: int = 300) -> dict:
        """Every download, newest first (the Files page's Downloads tab). Where it is now:
        the saved path, or where a later rename or move took it."""
        from .browser import domain_of
        q = (q or "").strip().lower()
        with self.store.lock:
            rows = self.store.conn.execute(
                "SELECT ts, target_path, url, page_url, size FROM web_downloads ORDER BY ts DESC").fetchall()
            out = []
            for ts, target, url, page, size in rows:
                name = target.replace("/", "\\").rsplit("\\", 1)[-1]
                if q and q not in name.lower() and q not in (domain_of(url or "") or "").lower():
                    continue
                now_at = target
                if len(out) < 80:            # follow renames / moves for the newest ones
                    for _ in range(10):
                        nxt = self.store.conn.execute(
                            "SELECT path FROM file_events WHERE kind = 'moved' AND src_path = ? AND ts >= ?"
                            " ORDER BY ts LIMIT 1", (now_at, ts)).fetchone()
                        if not nxt:
                            break
                        now_at = nxt[0]
                out.append({"ts": ts, "path": now_at, "saved_as": target, "name": now_at.replace("/", "\\").rsplit("\\", 1)[-1],
                            "folder": now_at.replace("/", "\\").rsplit("\\", 1)[0],
                            "site": domain_of(url or "") or None, "page": page or None, "size": size,
                            "exists": os.path.exists(now_at) if sys.platform == "win32" else True})
                if len(out) >= limit:
                    break
        return {"downloads": out, "q": q}

    def file_open(self, body: dict) -> dict:
        """Open a file, or show it in File Explorer. Only paths DeskMemory has seen."""
        path, how = str(body.get("path", "")), str(body.get("how", "open"))
        with self.store.lock:
            known = self.store.conn.execute(
                "SELECT 1 FROM file_events WHERE path = ? UNION SELECT 1 FROM web_downloads WHERE target_path = ?"
                " LIMIT 1", (path, path)).fetchone()
        if not known:
            raise ValueError("unknown file")
        if not os.path.exists(path):
            return {"error": "missing"}
        from .osopen import open_path, reveal               # 12-14: the Mac too
        reveal(path) if how == "reveal" else open_path(path)
        return {"ok": True}

    # ---- Favorites (12-09) ------------------------------------------------------------------
    def capture_near(self, ts: float, within: float = 900) -> dict:
        """12-10: the screenshot closest to a moment (a file was saved at 10:42: what was on screen)."""
        with self.store.lock:
            row = self.store.conn.execute(
                "SELECT id FROM captures WHERE ts BETWEEN ? AND ? ORDER BY ABS(ts - ?) LIMIT 1",
                (ts - within, ts + within, ts)).fetchone()
        return {"id": row[0] if row else None}

    def favs_list(self) -> dict:
        from . import favs
        with self.store.lock:
            f = favs.load(self.store)
            if not f:
                return {"favs": [], "items": self._fav_items(), "order": self._fav_order()}
            marks = ",".join("?" * len(f))
            rows = self.store.conn.execute(
                f"SELECT id, ts, app, window_title, image_path FROM captures WHERE id IN ({marks})",
                list(f)).fetchall()
            alive = {r[0] for r in rows}
            if alive != set(f):                         # deleted since: drop them from the list
                favs.save(self.store, {k: v for k, v in f.items() if k in alive})
        with self.store.lock:
            nts = notes_mod.load(self.store)
        items = [{"id": cid, "ts": ts, "app": app, "title": title, "image": bool(img),
                  "preview": "text" if not img else "ready" if (self.data_dir / img).is_file() else "missing",
                  "at": f[cid].get("at"), "note": (nts.get(f"shot:{cid}") or {}).get("text", "")} for cid, ts, app, title, img in rows]
        items.sort(key=lambda x: -(x["at"] or 0))
        return {"favs": items, "items": self._fav_items(), "order": self._fav_order()}

    def _fav_order(self) -> dict:
        from . import favs
        with self.store.lock:
            return favs.load_order(self.store)

    def favs_order(self, body: dict) -> dict:
        """12-10: the order the user arranged favorites in: the pinned section, then the rest."""
        from . import favs
        with self.store.lock:
            favs.save_order(self.store, body.get("pinned"), body.get("rest"))
        return self.favs_list()

    def _fav_items(self) -> list[dict]:
        """12-10: starred timeline stretches and files. A stretch whose screenshots were all
        deleted goes; a file that's gone stays (marked), it may be on another drive."""
        from . import favs
        out, dead = [], []
        with self.store.lock:
            its = favs.load_items(self.store)
            for k, v in its.items():
                if v["kind"] == "sess":
                    rows = self.store.conn.execute(
                        "SELECT id, image_path FROM captures WHERE ts BETWEEN ? AND ? ORDER BY ts, id",
                        (v["start"], v["end"])).fetchall()
                    if not rows:
                        dead.append(k)
                        continue
                    # Keep the original gallery anchor even if another frame is the cover.
                    cover = next((cid for cid, path in rows if path and (self.data_dir / path).is_file()), None)
                    preview = "ready" if cover else "missing" if any(path for _, path in rows) else "text"
                    out.append({**v, "key": k, "id": rows[0][0], "shots": len(rows),
                                "cover": cover, "preview": preview})
                else:
                    out.append({**v, "key": k, "gone": sys.platform == "win32" and not os.path.exists(v["path"])})
            if dead:
                favs.save_items(self.store, {k: v for k, v in its.items() if k not in dead})
        nts = notes_mod.load(self.store) if out else {}
        for x in out:
            x["note"] = (nts.get(x["key"]) or {}).get("text", "")
        return sorted(out, key=lambda x: -(x.get("at") or 0))

    def favs_item(self, body: dict) -> dict:
        from . import favs
        kind = str(body.get("kind", ""))
        with self.store.lock:
            key = favs.set_item(self.store, kind, body, bool(body.get("on", True)), body.get("note"))
            if body.get("note") is not None:            # the note lives with all notes (12-10)
                data = favs.load_items(self.store).get(key) or {}
                notes_mod.set_note(self.store, kind, {**data, "key": key}, str(body["note"]))
        return self.favs_list()

    def favs_set(self, body: dict) -> dict:
        from . import favs
        cid = int(body.get("id"))
        with self.store.lock:
            if not self.store.conn.execute("SELECT 1 FROM captures WHERE id = ?", (cid,)).fetchone():
                raise ValueError("no such screenshot")
            favs.set_fav(self.store, cid, bool(body.get("on", True)), body.get("note"))
            if body.get("note") is not None:
                notes_mod.set_note(self.store, "shot", {"id": cid}, str(body["note"]))
        return self.favs_list()

    def chat_delete(self, body: dict) -> dict:
        with self.store.lock, self.store.conn:
            chat = str(body.get("id", ""))[:40]
            row = self.store.conn.execute("SELECT turns FROM chats WHERE id = ?", (chat,)).fetchone()
            for turn in json.loads(row[0]) if row else []:
                self._paused.discard(turn.get("resume_id"))
            self.store.conn.execute("DELETE FROM chats WHERE id = ?", (chat,))
            memories.withdraw(self.store.conn, "chat", chat)
            if projects.item(self.store, chat):
                self.team.let_go(chat, deleted=True)
                projects.leave(self.store, chat)
        return self.chat_list()

    # ---- projects (projects.py): chats with one goal, and the instructions, files and settings they share
    def projects_list(self) -> dict:
        chats = self.chat_list()["chats"]
        with self.store.lock:
            out, items = projects.every(self.store), projects.items(self.store)
        for p in out:
            mine = [c for c in chats if c.get("project") == p["id"]]
            p["updated"] = max([p["updated"], *(c["updated"] or 0 for c in mine)])
            p["chats"] = sum(c["id"] != p["main"] for c in mine)
            mains = [c["state"] for c in mine if c["id"] == p["main"]]           # it repeats what is new in the others
            p["states"] = {s: sum(c["state"] in same for c in mine if c["id"] != p["main"]) or sum(x in same for x in mains)
                           for s, same in projects.STATES.items()}
            p["files"], p["tasks"] = (sum(x["project"] == p["id"] and x["kind"] == kind for x in items) for kind in ("file", "task"))
            p["rules"] = len(p["rules"])
        return {"projects": out}

    def project_get(self, id: str) -> dict:
        """Everything its page shows. Of a chat only what is set for it: the rest comes with the list of chats."""
        now = time.time()
        with self.store.lock:
            project = projects.get(self.store, id)
            if not project:
                return {"error": "gone"}
            items = projects.items(self.store, id)
            chats = [x for x in items if x["kind"] == "chat"]
            turns = {x["id"]: json.loads(row[1]) for x in chats if (row := self.store.conn.execute(
                "SELECT title, turns FROM chats WHERE id = ?", (x["id"],)).fetchone())}
        month = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
        used = {i: sum(x.get("points") or 0 for x in rows if (x.get("ts") or 0) >= month) for i, rows in turns.items()}
        rows = {kind: [{k: v for k, v in x.items() if k not in ("project", "kind")} for x in items if x["kind"] == kind]
                for kind in ("file", "memory", "task")}
        for task in rows["task"]:
            task["next"] = projects.due(task, now) if task["on"] else 0
        return {"project": project, "set": {x["id"]: {k: x[k] for k in projects.SET} for x in chats}, "used": used,
                "files": sorted(rows["file"], key=lambda x: -x["at"]), "memories": sorted(rows["memory"], key=lambda x: -x["at"]),
                "tasks": sorted(rows["task"], key=lambda x: x["next"] or 9e12)}

    def projects_set(self, body: dict) -> dict:
        """One change. The answer has the list of projects and, when it is about one of them, all of that one."""
        op, id = str(body.get("op", "")), str(body.get("id", ""))[:40]
        set_ = body.get("set") if isinstance(body.get("set"), dict) else {}
        store, made = self.store, ""
        if op == "remove":
            with store.lock:
                for job in self.team.jobs(id):
                    self.team.let_go(job["chat"], deleted=True)
                chats = projects.remove(store, id)
            for chat in chats if body.get("chats") is True else ():
                self.chat_delete({"id": chat})
            return self.projects_list()
        with store.lock:
            if op == "add":
                id = projects.add(store, set_)["id"]
            elif op == "set":
                projects.change(store, id, set_)
                if set_.get("paused"):
                    self.team.pause(id)
                elif "paused" in set_ or set_.get("resume"):
                    self.team.go_on(id)
            elif op in ("start", "cancel"):         # what waits for the user's yes, or for its turn
                (self.team.allow if op == "start" else self.team.cancel)(id, [str(x) for x in body.get("chats") or []])
            elif op == "order":                     # the pinned ones, as the user dragged them
                for at, pid in enumerate(body.get("ids") or [], 1):
                    if projects.get(store, str(pid)):
                        projects.change(store, str(pid), {"pin": at})
            elif op == "chat":                      # also one with no question yet
                chat = str(body.get("chat", ""))[:40]
                if projects.get(store, id) and not projects.item(store, chat):
                    projects.put(store, chat, id, "chat")
                projects.set_chat(store, chat, set_)
            elif op == "seen":                      # its answers so far
                projects.set_chat(store, str(body.get("chat", "")), {"seen": True})
            elif op == "done":
                chat = str(body.get("chat", ""))[:40]
                projects.set_chat(store, chat, {"done": body.get("on") is True, "asks": False, "seen": True})
                self.team.enough(chat)
            elif op == "move":
                for chat in (body.get("chats") or [])[:200]:
                    if (projects.item(store, str(chat)[:40]) or {}).get("project", id) != id:
                        self.team.let_go(str(chat)[:40])
                    projects.move(store, str(chat)[:40], id)
            elif op == "file":
                made = projects.add_file(store, id, set_)
            elif op == "task":
                made = projects.set_task(store, id, set_)
                self.team.wake()
            elif op == "run":                       # one of its scheduled tasks, now. made: the chat that is done in
                found = projects.item(store, str(body.get("item", "")))
                if found and found["project"] == id and found["kind"] == "task":
                    made = self.team.run_task(found)
            elif op == "memory":
                made = projects.remember(store, id, set_.get("text", ""), str(set_.get("id", "")))
            elif op == "drop":                      # a file, a memory or a task
                found = projects.item(store, str(body.get("item", "")))
                if found and found["project"] == id and found["kind"] != "chat":
                    projects.leave(store, found["id"])
            else:
                raise ValueError("op")
        return {**self.projects_list(), **({"open": self.project_get(id)} if id else {}), **({"made": made} if made else {})}

    def today(self, d: str, opening: bool = False) -> dict:
        """The Today page: facts (free, local) + the saved AI summary, if any."""
        from . import diary
        with self.store.lock:
            f, s = diary.facts_and_summary(self.store, d)
            days = [r[0] for r in self.store.conn.execute(
                "SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM captures ORDER BY 1")]
        stale = bool(s) and f["screens"] > s.get("screens_then", 0) + 20 \
            and time.time() - s.get("made_at", 0) > 1800          # at most every 30 min
        can_write = self._ai_ok(opening)
        with self.store.lock:
            lp = [o for o in diary.loops(self.store, d) if not o["pending"]]
        if not self._settings().auto_todos:            # "Find to-dos for me" is off
            lp = [o for o in lp if not (o["by"] == "ai" and o["status"] == "open")]
        # Today's first-run guide needs live tray state, including pauses made outside the UI.
        if self.recorder is None:
            recording = "unavailable"
        elif not self.capture_allowed():
            recording = "off"
        else:
            recording = "paused" if self.recorder.state().get("paused") else "enabled"
        return {"facts": f, "recording": recording, "summary": s, "stale": stale, "days": days, "can_write": can_write,
                "signin": not can_write and self._signin_needed(opening), "loops": lp}

    def loops(self, opening: bool = False) -> dict:
        from . import diary
        on = self._settings().auto_todos
        with self.store.lock:
            out = diary.all_loops(self.store, ai=on)
            out["check_due"] = on and diary.check_due(self.store) and bool(out["open"])
        out["can_check"] = on and self._ai_ok(opening)
        out["auto"] = on
        with self.store.lock:
            out["lists"] = diary.get_lists(self.store)
        return out

    def todo_lists(self, body: dict) -> dict:
        """12-10: your own lists (name, color, icon), like Reminders."""
        from . import diary
        with self.store.lock:
            diary.edit_lists(self.store, str(body.get("op", "")), body)
        return self.loops()

    def todo_when_choices(self) -> dict:
        """For "remind me when I open… / visit…": the programs and sites you use most (30 days)."""
        since = time.time() - 30 * 86400
        with self.store.lock:
            apps = [a for (a,) in self.store.conn.execute(
                "SELECT app FROM captures WHERE ts >= ? AND app != '' GROUP BY LOWER(app) ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
            sites = [d for (d,) in self.store.conn.execute(
                "SELECT domain FROM web_visits WHERE ts >= ? AND domain != '' GROUP BY domain ORDER BY COUNT(*) DESC LIMIT 30", (since,))]
        return {"apps": [a for a in apps if not own_window(a, "")][:24], "sites": sites[:24]}

    def todo_order(self, body: dict) -> dict:
        from . import diary
        keys = body.get("keys")
        if not isinstance(keys, list):
            raise ValueError("keys must be a list")
        with self.store.lock:
            diary.reorder(self.store, keys)
        return self.loops()

    def update_loop(self, body: dict) -> dict:
        from . import diary
        day = str(body.get("day") or datetime.now().strftime("%Y-%m-%d"))
        with self.store.lock:
            diary.update_loop(self.store, day, str(body.get("id", "")), str(body.get("action", "")),
                              str(body.get("who", "")), str(body.get("text", "")),
                              body.get("item") if isinstance(body.get("item"), dict) else None)
        return self.loops()

    def _diary_provider(self, task=""):
        from .__main__ import make_asker
        from .config import Config
        cfg = self._settings()
        # make_asker enforces the saved AI setting. Never query entitlements when off.
        choice, account = "", {}
        if cfg.ai_enabled and cfg.ai_provider == "relay":
            account = self._me_real()
            if self._preview() == "gift" or _pending_gift(account):
                return None, "gift_pending"
            if cfg.diary_model and account.get("plan") in ("pro", "max") and any(
                    m["id"] == cfg.diary_model and not m.get("locked") for m in account.get("models", [])):
                choice = self._version_of(account, cfg.diary_model)
        asker, why = make_asker(Config(data_dir=self.data_dir), self.store, relay_model=choice)
        if not asker:
            return None, self._no_ai(why)
        prov = asker.provider
        if asker.auto:  # direct Gemini key
            prov.model = asker.auto["simple"]
        prov.purpose = "diary"
        prov.diary_task = task
        prov.tells = "live" in (account.get("features") or [])
        return prov, ""

    @contextlib.contextmanager
    def _drafting(self, what, d, prov):
        """Meanwhile the page can get what the AI has written of the summary of that "day" or "week"."""
        from . import diary
        from .draft import Draft
        draft = Draft(diary.so_far)
        if getattr(prov, "tells", False):
            prov.on_live = draft.hear
        self._drafts[what] = d, draft
        try:
            yield
        finally:
            del self._drafts[what]

    def summary_progress(self, what: str, d: str) -> dict:
        of, draft = self._drafts.get(what, ("", None))
        return draft.so_far() if draft and of == d else {}

    def _diary_denial(self, error):
        self._me = None
        reason = getattr(error, "diary_reason", None)
        if reason in ("budget", "input"):
            return {"error": str(error), "quota": "diary", "diary_reason": reason}
        return {"error": "daily AI organization limit reached", "quota": "diary"}

    def _diary_result(self, provider):
        if getattr(provider, "usage", None):
            self._me = None  # The next account view needs the latest daily counter.
        return {"quota": "diary"} if getattr(provider, "quota_reached", None) == "diary" else {}

    @guard_refresh
    def check_loops(self) -> dict:
        """Ask the diary model, once, which open items are done (free: diary)."""
        from . import diary
        if not self._settings().auto_todos:
            return {"checked": 0, "done": 0, **self.loops()}
        from .ask import ProviderError
        prov, why = self._diary_provider("todo")
        if not prov:
            return {"error": why, **({"signin": True} if self._signin_needed() else {})}
        try:
            r = diary.check_loops(self.store, prov, diary.LANGS.get(self._settings().ui_lang, "English"))
        except (ProviderError, ValueError) as e:
            if getattr(e, "quota", None) == "diary":
                return self._diary_denial(e)
            if getattr(e, "code", None) == 409:
                return {"retry_after": getattr(e, "retry_after", 60)}
            if getattr(e, "code", None) == 401:
                self._me = None
                return {"error": str(e), "signin": True}
            return {"error": str(e), **self.loops()}
        return {**r, **self.loops(), **self._diary_result(prov)}

    def set_loops(self, body: dict) -> dict:
        from . import diary
        items = body.get("items")
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        with self.store.lock:
            return {"loops": diary.set_loops(self.store, str(body.get("day", "")), items)}

    @guard_refresh
    def today_summary(self, d: str) -> dict:
        """Write (or rewrite) the day's summary with the diary model."""
        from . import diary
        from .ask import ProviderError
        prov, why = self._diary_provider("day")
        if not prov:
            return {"error": why, **({"signin": True} if self._signin_needed() else {})}
        t0 = time.perf_counter()
        try:
            settings = self._settings()
            options = {} if settings.auto_todos else {"discover": False}
            with self._drafting("day", d, prov):
                s = diary.summarize(self.store, prov, d, diary.LANGS.get(settings.ui_lang, "English"), **options)
        except (ProviderError, ValueError) as e:
            if getattr(e, "quota", None) == "diary":
                return self._diary_denial(e)
            if getattr(e, "code", None) == 409:
                return {"retry_after": getattr(e, "retry_after", 60)}
            if getattr(e, "code", None) == 401:
                self._me = None
                return {"error": str(e), "signin": True}
            return {"error": str(e)}
        s["s"] = round(time.perf_counter() - t0, 1)
        s["points"] = getattr(prov, "spent", None)
        return {"summary": s, **self._diary_result(prov)}

    def week(self, d: str) -> dict:
        from . import diary
        with self.store.lock:
            w = diary.week_facts(self.store, d)
            w["report"] = diary.saved(self.store, "week:" + w["monday"])
            lo, hi = self.store.conn.execute("SELECT MIN(ts), MAX(ts) FROM captures").fetchone()
        # the weeks you can page to: one empty week either side of what was recorded
        w["first_day"] = datetime.fromtimestamp(lo).strftime("%Y-%m-%d") if lo else None
        w["last_day"] = datetime.fromtimestamp(hi).strftime("%Y-%m-%d") if hi else None
        w["can_write"] = self._ai_ok()
        w["signin"] = not w["can_write"] and self._signin_needed()
        this_week = w["monday"] <= datetime.now().strftime("%Y-%m-%d") <= w["days"][-1]["day"]
        # the current week's report goes stale as the week goes on: rewrite every 6 h at most
        w["stale"] = bool(w["report"]) and this_week and not w["report"].get("edited") and \
            time.time() - w["report"].get("made_at", 0) > 6 * 3600     # never over the user's edit
        return w

    @guard_refresh
    def week_report(self, d: str) -> dict:
        from . import diary
        from .ask import ProviderError
        prov, why = self._diary_provider("week")
        if not prov:
            return {"error": why, **({"signin": True} if self._signin_needed() else {})}
        try:
            with self._drafting("week", d, prov):
                report = diary.write_week(self.store, prov, d, diary.LANGS.get(self._settings().ui_lang, "English"))
            return {"report": report, **self._diary_result(prov)}
        except (ProviderError, ValueError) as e:
            if getattr(e, "quota", None) == "diary":
                return self._diary_denial(e)
            if getattr(e, "code", None) == 409:
                return {"retry_after": getattr(e, "retry_after", 60)}
            if getattr(e, "code", None) == 401:
                self._me = None
                return {"error": str(e), "signin": True}
            if isinstance(e, diary.TooShort):     # 12-14: nothing was sent to the AI
                return {"error": str(e), "too_short": True, "need_s": diary.WEEK_MIN_S}
            return {"error": str(e)}

    def edit_week(self, body: dict) -> dict:
        from . import diary
        return {"report": diary.edit_week(self.store, str(body.get("monday", "")),
                                          str(body.get("text", "")))}

    def stats(self) -> dict:
        with self.store.lock:
            s = self.store.stats()
        return {"captures": s["captures"], "first_ts": s["first_ts"], "last_ts": s["last_ts"],
                "lines": s["unique_lines"]}


# ---- HTTP ------------------------------------------------------------------------------------
def _upload_name(name):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(name)).strip()[:200] or "file"


def make_handler(api: Api, token: str, port: int):
    from .activity_icons import ActivityIcons
    activity_icons = ActivityIcons()
    large_upload = threading.Lock()
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    # free of the lock: the lock screen itself, and "forgot the PIN" (proof of who you are instead)
    lock_free = {"/api/lock", "/api/lock/unlock", "/api/lock/now", "/api/pin/who", "/api/pin/prove",
                 "/api/lock/setup", "/api/lock/remove"}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # keep the console quiet (it would log URLs)
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            try:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                # the window closed or the page reloaded before our answer arrived:
                # nobody is waiting for it any more. Normal, not a bug (12-04).
                self.close_connection = True

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

        def _allowed(self, qs) -> bool:
            if self.headers.get("Host") not in allowed_hosts:
                self._send(403, b"bad host", "text/plain")
                return False
            given = qs.get("t", [""])[0] or self.headers.get("X-Token", "")
            # compare_digest: takes the same time whether the first or last letter is wrong
            if not hmac.compare_digest(given, token):
                self._send(403, b"missing or wrong token: open the link that"
                                b" `python -m deskmemory ui` printed", "text/plain")
                return False
            # 12-09 app lock: no data without a key from the PIN (the page alone can't be trusted)
            path = urlparse(self.path).path
            if path.startswith("/api/") and path not in lock_free and api.lock.on:
                key = qs.get("u", [""])[0] or self.headers.get("X-Unlock", "")
                if not api.lock.valid(key):
                    self._json({"error": "locked", "locked": True}, 423)
                    return False
            return True

        def _lock_post(self, path: str, body: dict):
            lk = api.lock
            if path == "/api/lock/unlock":
                result = lk.unlock(str(body.get("secret", "")))
                phone = getattr(api, "_phone", None)
                if phone and result.get("key"):
                    phone.mirror.proof = result["key"]
                return result
            if path == "/api/lock/now":
                lk.lock_now()
                return {"ok": True}
            if path == "/api/lock/setup":            # set / change / reset: proof of who you are
                from .applock import check_new
                check_new(str(body.get("secret", "")), str(body.get("kind", "pin")))
                api._use_proof(body.get("proof"))
                return lk.setup(str(body.get("secret", "")), str(body.get("kind", "pin")))
            if path == "/api/lock/remove":
                api._use_proof(body.get("proof"))
                return lk.remove()
            if path == "/api/lock/mode":             # lock mode on / off: the PIN
                return lk.set_mode(str(body.get("secret", "")), bool(body.get("on")))
            raise KeyError(path)

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if not self._allowed(parse_qs(url.query)):
                # 12-15: read what was sent before saying no. Closing with it unread makes
                # Windows reset the connection, and the 403 / 423 reply is lost with it.
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= MAX_POST:
                    self.rfile.read(n)
                else:
                    self.close_connection = True
                return
            if url.path == "/api/phone/send":
                # Dragging to iPhone never imports the file into local history.
                from .phone_send import send
                self.close_connection = True
                self.connection.settimeout(30)
                code, result = send(api, url.query, self.headers, self.rfile)
                return self._json(result, code)
            n = int(self.headers.get("Content-Length") or 0)
            if url.path == "/api/upload":                 # 12-10: the file itself is the body
                from . import uploads
                q = parse_qs(url.query)
                if n > uploads.MAX:
                    self.close_connection = True
                    return self._json({"error": "too_big"}, 413)
                if n <= 0:
                    return self._json({"error": "empty"}, 400)
                from contextlib import nullcontext
                name = _upload_name(q.get("name", ["file"])[0])
                try:
                    ts = float(q.get("ts", ["0"])[0] or 0) or None
                    mt = float(q.get("mt", ["0"])[0] or 0) or None
                    with large_upload if n > uploads.BIG else nullcontext():
                        if (n > uploads.BIG and not uploads.is_picture(name)
                                and Path(name).suffix.lower() not in uploads.DOCUMENT_FORMATS):
                            result = uploads.import_stream(api.store, Path(api.data_dir), self.rfile, n, name, ts or mt)
                            api._storage = None
                        else:
                            raw = self.rfile.read(n)
                            if len(raw) != n:
                                raise ValueError("incomplete_upload")
                            result = api.upload(name, raw, ts, mt)
                    return self._json(result)
                except ValueError as e:
                    self.close_connection = True
                    reason = str(e) if str(e) in ("incomplete_upload", "empty", "too_big") else "invalid_upload"
                    return self._json({"error": reason}, 400)
                except OSError:
                    self.close_connection = True
                    return self._json({"error": "upload_write_failed"}, 500)
            if n > (MAX_PICTURE if url.path == "/api/capture/save" else MAX_POST):
                self.close_connection = True
                if n <= DRAIN_MAX:     # read it first, or Windows resets the connection before
                    left = n           # the sender gets to read our "too large" answer
                    while left > 0:
                        chunk = self.rfile.read(min(left, 65536))
                        if not chunk:
                            break
                        left -= len(chunk)
                return self._json({"error": "too large"}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if url.path.startswith("/api/lock/"):
                    return self._json(self._lock_post(url.path, body))
                if url.path == "/api/phone/transfers":
                    # The default, unpaired profile must not start any network or file watcher.
                    phone = getattr(api, "_phone", None)
                    if phone is None:
                        return self._json({"active": False, "transfers": [], "phoneOnline": False,
                                           "paired": False, "driveBound": False})
                    return self._json(phone.transfers(self.headers.get("X-Unlock", ""),
                                                      focused=body.get("focused", True) is True))
                if url.path == "/api/phone/paste":
                    from .phone_paste import paste
                    if body:
                        return self._json({"ok": False, "error": "invalid", "names": []})
                    return self._json(paste(api, self.headers.get("X-Unlock", "")))
                if url.path == "/api/phone/messages":
                    from .phone_messages import command
                    return self._json(command(api.phone(), body, self.headers.get("X-Unlock", "")))
                if url.path == "/api/phone/inbox":
                    from .phone_inbox import command
                    return self._json(command(api.phone(), body, self.headers.get("X-Unlock", "")))
                if url.path == "/api/phone":
                    return self._json(api.phone().command(body, self.headers.get("X-Unlock", "")))
                if url.path == "/api/lesson":
                    return self._json(api.lesson(body.get("tool")))
                if url.path == "/api/clipboard":
                    clips = api.clips
                    if not clips:
                        return self._json({"available": False})
                    snip = api.snip_service or getattr(api.recorder, "snipper", lambda: None)()
                    action = body.get("action")
                    if action == "list" and body.get("watch") is True and body.get("version"):
                        clips.history.wait_for_change(body["version"], clips.stop)
                        if not self._allowed(parse_qs(url.query)):
                            return
                        if clips is not api.clips or clips.stop.is_set():
                            return self._json({"available": False})
                    if action == "snip":
                        if not snip or not snip.ready.is_set():
                            return self._json({"snipNotice": "failed"})
                        if sys.platform == "darwin":
                            from .mac_native import screen_access
                            if not screen_access() and not screen_access(ask=True):
                                return self._json({"snipNotice": "permission"})
                        if snip.trigger() is False:
                            return self._json({"snipNotice": "busy"})
                    result = clips.command(body, self.headers.get("X-Unlock", ""))
                    if action == "list":
                        result["watch"] = True
                    result["available"] = True
                    if action == "guide":
                        from .tray import busy_now
                        result["busy"] = busy_now() or bool(snip and snip.busy)
                        result["snip"] = bool(snip and snip.ready.is_set())
                    if action == "status" and sys.platform == "darwin" and snip:
                        result["snipNotice"] = snip.take_notice()
                    if action in ("guide", "status"):
                        result.update(shot=api.learned("snip"), learned=api.learned("clip"))
                    return self._json(result)
                if url.path == "/api/pin/prove":
                    return self._json(api.pin_prove(body))
                if url.path == "/api/storage/auto":
                    return self._json(api.storage_auto(body))
                if url.path == "/api/storage/settings":
                    return self._json(api.storage_settings(body))
                if url.path == "/api/preview":
                    return self._json(api.set_preview(body))
                if url.path == "/api/billing/intro":
                    return self._json({"url": "https://example.com/deskmemory-preview"} if api._preview()
                                      else api._relay_post("/v1/billing/intro", {"plan": "pro20"} if body.get("plan") == "pro20" else {}))
                if url.path == "/api/promo":
                    return self._json(api.promo_check(body))
                if url.path == "/api/cloud/on":
                    return self._json(api.cloud_on())
                if url.path == "/api/cloud/cancel":
                    return self._json(api.cloud_cancel(body))
                if url.path == "/api/cloud/cleanup":
                    return self._json(api.cloud_cleanup(body))
                if url.path == "/api/cloud/now":
                    return self._json(api.cloud_now(body))
                if url.path == "/api/account/beat":
                    return self._json(api.account_beat())
                if url.path == "/api/account/takeover":
                    return self._json(api.account_takeover())
                if url.path == "/api/account/incoming":
                    return self._json(api.incoming.status(body.get("dismiss")))
                if url.path == "/api/account/sync":
                    return self._json(api.account_sync(body.get("incoming", "")))
                if url.path == "/api/account/separate":
                    return self._json(api.account_separate())
                if url.path == "/api/cloud/folder":
                    return self._json(api.cloud_folder(body))
                if url.path == "/api/cloud/rename":
                    return self._json(api.cloud_rename(body))
                if url.path == "/api/cloud/off":
                    return self._json(api.cloud_off())
                if url.path == "/api/restore/google":
                    return self._json(api.restore_google())
                if url.path == "/api/restore/start":
                    return self._json(api.restore_start(body))
                if url.path == "/api/restore/cancel":
                    return self._json(api.restore_cancel())
                if url.path == "/api/restore/apply":
                    return self._json(api.restore_apply(body.get("incoming", "")))
                if url.path == "/api/capture/save":
                    return self._json(api.save_capture(body))
                if url.path == "/api/lib/pins":
                    return self._json(api.lib_pins(body))
                if url.path == "/api/shots/keep":
                    return self._json(api.shots_keep(body))
                if url.path == "/api/upload/keep":
                    return self._json(api.upload_keep(body))
                if url.path == "/api/upload/open":
                    return self._json(api.upload_open(body))
                if url.path == "/api/upload/delete":
                    return self._json(api.upload_delete(body))
                if url.path == "/api/files/open":
                    return self._json(api.file_open(body))
                if url.path == "/api/notes":
                    return self._json(api.notes_set(body))
                if url.path == "/api/suggestions":
                    return self._json(api.suggestions(body))
                if url.path == "/api/welcome":
                    return self._json(api.welcome_progress(visible=True))
                if url.path == "/api/welcome/claim":
                    return self._json(api.welcome_claim(manual=body.get("manual"), owner=body.get("owner")))
                if url.path == "/api/daypins":
                    return self._json(api.daypins_set(body))
                if url.path == "/api/favs/order":
                    return self._json(api.favs_order(body))
                if url.path == "/api/favs/item":
                    return self._json(api.favs_item(body))
                if url.path == "/api/favs":
                    return self._json(api.favs_set(body))
                if url.path == "/api/storage/clean":
                    return self._json(api.storage_clean(body))
                if url.path == "/api/storage/earlier":
                    return self._json(api.storage_earlier(body))
                if url.path == "/api/forget":
                    return self._json(api.forget(body))
                if url.path == "/api/forget/ticket":
                    return self._json(api.delete_ticket(body))
                if url.path == "/api/chats/rename":
                    return self._json(api.chat_rename(body))
                if url.path == "/api/chats/pins":
                    return self._json(api.chat_pins_order(body))
                if url.path == "/api/chats/pin":
                    return self._json(api.chat_pin(body))
                if url.path == "/api/export":
                    return self._json(api.export_text(body))
                if url.path == "/api/privacy":
                    return self._json(api.set_privacy(body))
                if url.path == "/api/account/delete":
                    return self._json(api.delete_account(body))
                if url.path == "/api/recent-players":
                    return self._json({"players": api.recent_players()})
                if url.path == "/api/ask/web":
                    return self._json(api.web_answer(body))
                if url.path == "/api/ask/stop":
                    return self._json(api.ask_stop(body))
                if url.path == "/api/ask/add":
                    return self._json(api.ask_add(body))
                if url.path == "/api/ask/now":
                    return self._json(api.ask_now(body))
                if url.path == "/api/ask":
                    return self._json(api.ask(str(body.get("q", "")), str(body.get("c", ""))[:40],
                                              str(body.get("model", ""))[:60],
                                              body.get("attach") if isinstance(body.get("attach"), dict) else None,
                                              online=body.get("online") is True,
                                              interactive=body.get("interactive") is True,
                                              web=str(body.get("web", "")),
                                              project=str(body.get("project") or "")[:40],
                                              resume_id=str(body.get("resume_id", "")),
                                              cancel_resume=body.get("cancel_resume") is True))
                if url.path == "/api/capture/consent":
                    return self._json(api.set_capture(body))
                if url.path == "/api/memories":
                    return self._json(api.memories_set(body))
                if url.path == "/api/import":
                    return self._json(api.import_data(body))
                if url.path == "/api/connect":
                    return self._json(api.connect(body))
                if url.path == "/api/history/import-past":
                    return self._json(api.import_past(body))
                if url.path == "/api/error/preview":
                    return self._json(api.error_preview(body))
                if url.path == "/api/settings":
                    return self._json(api.set_settings(body))
                if url.path == "/api/feedback":
                    return self._json(api.feedback(body))
                if url.path == "/api/diagnostics":
                    return self._json({"enabled": diagnostics.configure(api.data_dir, body.get("enabled"))})
                if url.path == "/api/diagnostics/prompt":
                    return self._json({"due": diagnostics.prompt(api.data_dir, body.get("action"))})
                if url.path == "/api/diagnostics/script":
                    diagnostics.record(api.data_dir, "script")
                    return self._json({"ok": True})
                if url.path == "/api/crashes/send":
                    return self._json(api.send_crashes(body))
                if url.path == "/api/rating":
                    return self._json(api.rating_answer(body))
                if url.path == "/api/chats/delete":
                    return self._json(api.chat_delete(body))
                if url.path == "/api/projects":
                    return self._json(api.projects_set(body))
                if url.path == "/api/billing/stop":
                    if api._preview():
                        return self._json({"error": "preview"})
                    result = api._relay_post("/v1/billing/stop", {
                        "feedback": body.get("feedback"), "comment": body.get("comment")})
                    if result.get("cancels"):
                        api._me = None
                    return self._json(result)
                if url.path == "/api/billing/portal":
                    return self._json(api.billing_portal())
                if url.path == "/api/billing/balance":
                    return self._json(api.billing_balance())
                if url.path == "/api/billing/reload":
                    return self._json(api.billing_reload(body))
                if url.path == "/api/billing/reset":
                    return self._json(api.billing_reset(body))
                if url.path == "/api/billing/switch":
                    return self._json(api.billing_switch(body))
                if url.path == "/api/update/start":
                    return self._json(api.update_start())
                if url.path == "/api/update/install":
                    return self._json(api.update_install())
                if url.path == "/api/notices":
                    return self._json(api.notice_op(body))
                if url.path == "/api/flag":
                    return self._json(api.set_flag(body))
                if url.path == "/api/error/send":
                    return self._json(api.report_error(body))
                if url.path == "/api/problem":
                    return self._json(api.add_problem(body))
                if url.path.startswith("/api/auth/"):
                    return self._json(api.auth(url.path[len("/api/auth/"):], body))
                if url.path == "/api/system":
                    return self._json(api.set_system(body))
                if url.path == "/api/system/open":
                    return self._json(api.open_thing(body))
                if url.path == "/api/system/backup":
                    return self._json(api.backup_now())
                if url.path == "/api/system/recovery":
                    return self._json(api.setup_recovery())
                if url.path == "/api/activity-icons":
                    return self._json(activity_icons.resolve(body.get("apps")))
                if url.path == "/api/week/edit":
                    return self._json(api.edit_week(body))
                if url.path == "/api/crashes/seen":
                    return self._json(api.crashes_seen(body))
                if url.path == "/api/crashes/dismiss":
                    return self._json(api.dismiss_crashes(body))
                if url.path == "/api/loops":
                    return self._json(api.set_loops(body))
                if url.path == "/api/loops/update":
                    return self._json(api.update_loop(body))
                if url.path == "/api/loops/lists":
                    return self._json(api.todo_lists(body))
                if url.path == "/api/loops/order":
                    return self._json(api.todo_order(body))
                if url.path == "/api/loops/check":
                    return self._json(api.check_loops())
                if url.path == "/api/login":
                    return self._json(api.login())
                if url.path == "/api/logout":
                    return self._json(api.logout())
                return self._send(404, b"not found", "text/plain")
            except SettingsBusy:
                diagnostics.record(api.data_dir, "settings", code="busy")
                return self._json({"error": "settings_busy"}, 409)
            except PermissionError as e:               # a deletion without the PIN / Windows check
                if e.errno is not None:
                    return self._json({"error": "file_access_denied"}, 500)
                return self._json({"error": str(e), "need_ticket": True}, 403)
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                self.close_connection = True            # the window went away mid-answer
                return
            except Exception as e:                      # a bug: report it, keep serving
                from . import crash
                module = "settings" if url.path in ("/api/settings", "/api/storage/settings") else "web"
                if type(e).__module__.startswith(("sqlite3", "sqlcipher3")):
                    module = "database"
                if not url.path.startswith("/api/diagnostics"):
                    crash.record(api.data_dir, e, module)
                return self._json({"error": f"internal error ({type(e).__name__}); a crash"
                                            " report was saved"}, 500)

        def do_GET(self) -> None:  # noqa: N802 (name required by http.server)
            url = urlparse(self.path)
            qs = parse_qs(url.query)
            if not self._allowed(qs):
                return
            try:
                if url.path == "/clipboard":
                    return self._send(200, (Path(__file__).parent / "web" / "clipboard.html").read_bytes(),
                                      "text/html; charset=utf-8", {"Content-Security-Policy":
                                      "default-src 'self'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'"})
                if url.path in ("/", "/index.html"):
                    # 12-13: the Mac's window (pywebview on WebKit) builds window.pywebview.api with
                    # new Function(), which needs 'unsafe-eval'; WebView2 on Windows doesn't.
                    evals = " 'unsafe-eval'" if sys.platform == "darwin" else ""
                    return self._send(200, page_html(api.data_dir, held="spare" in qs), "text/html; charset=utf-8", {
                        "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:;"
                        " style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'" + evals})
                if url.path == "/api/lock":       # free: the lock screen needs language + state
                    from .privacy import load_settings
                    try:
                        lang = load_settings(api.data_dir).ui_lang
                    except Exception:
                        lang = "en"
                    return self._json({**api.lock.status(), "lang": lang})
                if url.path == "/api/privacy":
                    return self._json(api.privacy())
                if url.path == "/api/pin/who":
                    return self._json(api.pin_who())
                if url.path == "/api/storage":
                    return self._json(api.storage())
                if url.path == "/api/storage/progress":
                    return self._json(api.clean_status())
                if url.path == "/api/storage/earlier":
                    return self._json(api.storage_earlier())
                if url.path == "/api/storage/plan":
                    return self._json(api.storage_plan(int(qs.get("keep", ["0"])[0]), float(qs.get("at", ["0"])[0])))
                if url.path == "/api/search":
                    return self._json(api.search(qs.get("q", [""])[0]))
                if url.path == "/api/capture/near":
                    return self._json(api.capture_near(float(qs.get("ts", ["0"])[0])))
                if url.path == "/api/capture/words":
                    return self._json(api.capture_words(int(qs.get("id", ["0"])[0])))
                if url.path.startswith("/api/capture/"):
                    c = api.capture(int(url.path.rsplit("/", 1)[1]))
                    return self._json(c) if c else self._json({"error": "not found"}, 404)
                if url.path.startswith("/api/image/"):
                    cid = int(url.path.rsplit("/", 1)[1])
                    w = qs.get("w", [""])[0]
                    img = api.thumb(cid, max(80, min(480, int(w)))) if w.isdigit() else api.image(cid)
                    if img is None:
                        return self._send(404, b"no image (removed by the keep rules)", "text/plain")
                    from .shotcodec import image_type
                    _, mime = image_type(img)
                    accept = self.headers.get("Accept", "").lower()
                    advertised = {part.split(";")[0].strip() for part in accept.split(",")
                                  if not re.search(r";\s*q=0(?:\.0*)?\s*(?:;|$)", part)}
                    if mime in ("image/webp", "image/avif") and "image/" in accept and mime not in advertised:
                        # Older web views may not include a decoder. Convert
                        # in memory only, at the native resolution.
                        from PIL import Image
                        with Image.open(io.BytesIO(img)) as picture:
                            buf = io.BytesIO()
                            picture.save(buf, "PNG", compress_level=1)
                            img, mime = buf.getvalue(), "image/png"
                    return self._send(200, img, mime)
                if url.path == "/api/gallery":
                    d = qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]
                    return self._json(api.gallery(d))
                if url.path == "/api/changelog":
                    return self._json(api.changelog())
                if url.path == "/api/update/progress":
                    return self._json(api.update_progress())
                if url.path == "/api/update":
                    return self._json(api.update_check(qs.get("force", [""])[0] == "1"))
                if url.path == "/api/day/find":
                    d = qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]
                    return self._json(api.day_find(d, qs.get("q", [""])[0]))
                if url.path == "/api/day":
                    d = qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]
                    return self._json(activity_icons.observe(api.day(d)))
                if url.path == "/api/today":
                    return self._json(activity_icons.observe(api.today(
                        qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0], opening="open" in qs)))
                if url.path == "/api/today/summary":
                    return self._json(api.today_summary(
                        qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/ask":
                    return self._json(api.ask(qs.get("q", [""])[0], qs.get("c", [""])[0][:40]))
                if url.path == "/api/summary/progress":
                    return self._json(api.summary_progress(qs.get("what", [""])[0], qs.get("d", [""])[0]))
                if url.path == "/api/week":
                    return self._json(activity_icons.observe(api.week(qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0])))
                if url.path == "/api/week/report":
                    return self._json(api.week_report(
                        qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/loops":
                    return self._json(api.loops(opening="open" in qs))
                if url.path == "/api/events":
                    return self._json(api.events(qs.get("from", [""])[0], qs.get("to", [""])[0], qs.get("q", [""])[0][:100]))
                if url.path == "/api/loops/when":
                    return self._json(api.todo_when_choices())
                if url.path == "/api/files":
                    return self._json(api.files_day(qs.get("d", [datetime.now().strftime("%Y-%m-%d")])[0]))
                if url.path == "/api/downloads":
                    return self._json(api.downloads_all(qs.get("q", [""])[0]))
                if url.path == "/api/uploads":
                    return self._json(api.uploads_list())
                if url.path == "/api/daypins":
                    return self._json(api.daypins_get(qs.get("page", [""])[0], qs.get("d", [""])[0][:10]))
                if url.path == "/api/favs":
                    return self._json(api.favs_list())
                if url.path == "/api/notes":
                    return self._json(api.notes_all())
                if url.path == "/api/suggestions":
                    return self._json(api.suggestions(body))
                if url.path == "/api/welcome":
                    return self._json(api.welcome_progress())
                if url.path == "/api/cloud/space":
                    return self._json(api.cloud_space(review=qs.get("review") == ["1"]))
                if url.path == "/api/cloud":
                    return self._json(api.cloud_status())
                if url.path == "/api/restore/list":
                    return self._json(api.restore_list())
                if url.path == "/api/restore/state":
                    return self._json(api.restore_state())
                if url.path == "/api/diagnostics":
                    return self._json({"enabled": diagnostics.choice(api.data_dir)})
                if url.path == "/api/crashes":
                    return self._json(api.crashes())
                if url.path == "/api/maintenance":
                    return self._json(api._relay_post("/v1/maintenance", None))
                if url.path == "/api/billing":
                    return self._json(api.billing())
                if url.path == "/api/system":
                    return self._json(api.system())
                if url.path == "/api/rating":
                    return self._json(api.rating_status())
                if url.path == "/api/chats":
                    if "p" in qs:                           # what the projects are doing. w: the page is in front of the user
                        if "w" in qs:
                            api._looked = time.monotonic()
                        works = api.team.works()            # asked first: what comes of it in between is in the list then
                        return self._json({**api.chat_list(inside=True), "news": api.team.news() if "w" in qs else [], "works": works,
                                           "tasks": bool(projects.items(api.store, kind="task"))})     # so it is worth another look
                    return self._json({**api.chat_list(), "naming": api.memory.listed()})
                if url.path == "/api/projects":
                    return self._json(api.projects_list())
                if url.path == "/api/project":
                    return self._json(api.project_get(qs.get("id", [""])[0][:40]))
                if url.path == "/api/flag":
                    return self._json(api.flag(qs.get("name", [""])[0]))
                if url.path == "/api/memories":
                    return self._json(api.memories_get())
                if url.path == "/api/memories/noted":
                    return self._json(api.memories_noted(qs.get("c", [""])[0][:40], float(qs.get("ts", ["0"])[0])))
                if url.path == "/api/chat/progress":
                    api.watched(qs.get("id", [""])[0][:40])
                    return self._json(api.chat_progress(qs.get("id", [""])[0][:40]))
                if url.path == "/api/chat":
                    c = api.chat_get(qs.get("id", [""])[0][:40])
                    return self._json(c) if c else self._json({"error": "not found"}, 404)
                if url.path == "/api/problems":
                    return self._json(api.problem_list())
                if url.path == "/api/notices":
                    return self._json(api.notices())
                if url.path == "/api/login/status":          # cheap: the page asks often while you sign in
                    return self._json(dict(api.login_state))
                if url.path == "/api/me":
                    return self._json(api.me(fresh="fresh" in qs, opening="open" in qs))
                if url.path == "/api/settings":
                    return self._json(api.settings())
                if url.path == "/api/feedback/usage":
                    return self._json(api.feedback_usage())
                if url.path == "/api/stats":
                    return self._json(api.stats())
                return self._send(404, b"not found", "text/plain")
            except SettingsBusy:
                diagnostics.record(api.data_dir, "settings", code="busy")
                return self._json({"error": "settings_busy"}, 409)
            except PermissionError as e:               # a deletion without the PIN / Windows check
                if e.errno is not None:
                    return self._json({"error": "file_access_denied"}, 500)
                return self._json({"error": str(e), "need_ticket": True}, 403)
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                self.close_connection = True            # the window went away mid-answer
                return
            except Exception as e:                      # a bug: report it, keep serving
                from . import crash
                module = "settings" if url.path in ("/api/settings", "/api/storage/settings") else "web"
                if type(e).__module__.startswith(("sqlite3", "sqlcipher3")):
                    module = "database"
                if not url.path.startswith("/api/diagnostics"):
                    crash.record(api.data_dir, e, module)
                return self._json({"error": f"internal error ({type(e).__name__}); a crash"
                                            " report was saved"}, 500)

    return Handler


def _short_error(e: Exception) -> str:
    """What went wrong, short, for the "something went wrong" dialog (so it can be told to us)."""
    text = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
    return re.sub(r"(token|key|secret)=[^&\s]+", r"\1=…", text, flags=re.I)[:240]


class JobStopped(RuntimeError):
    """"Keep separate" while the account's memory was still coming down."""


def _meter(st: dict):
    """progress(phase, done, total) into a background job's state, which the page polls for its
    progress bar (12-10). total 0 = no numbers yet (the bar just runs)."""
    def report(phase: str, done: int = 0, total: int = 0) -> None:
        if st.get("stop"):
            raise JobStopped("stopped")
        st.update(phase=phase, n=int(done), of=int(total))
    return report


_JOBS = itertools.count(1)


def _progress(st: dict) -> dict:
    """job: a new number for each new job, so the page starts a new bar instead of carrying on
    the last one (which ended at 100%)."""
    return {"phase": st.get("phase"), "n": st.get("n", 0), "of": st.get("of", 0),
            "job": st.setdefault("job", next(_JOBS)) if st else 0}


def listen(handler, port: int):
    """(the server, its port, the token its links carry). handler(token, port) makes what answers."""
    token = secrets.token_urlsafe(24)             # new every start: an old link stops working
    for p in range(port, port + 20):              # 8765 busy? try the next ones
        try:
            return LocalThreadingServer(("127.0.0.1", p), handler(token, p)), p, token
        except OSError:
            continue
    raise OSError(f"no free port between {port} and {port + 19}")


class WebUI:
    """Start / stop the server in a background thread (used by `ui` and the tray)."""

    def __init__(self, cfg: Config, port: int = PORT, recorder=None):
        self.store = Store(cfg.db_path, threads=True)
        self.desktop = False
        self.api = Api(self.store, cfg.data_dir, recorder)
        self.server, self.port, self.token = listen(lambda token, p: make_handler(self.api, token, p), port)
        self.thread = threading.Thread(target=self.server.serve_forever, name="web",
                                       daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/?t={self.token}"

    def _sync_clipboard(self):
        if not self.api.capture_allowed():
            panel, self.api.clips = self.api.clips, None
            if panel:
                panel.close()
        elif self.api.clips is None:
            try:
                from .clipboard import Clipboard
                self.api.clips = Clipboard(self.api, self.url)
            except Exception as exc:
                print("[clipboard] unavailable:", type(exc).__name__)

    def start(self) -> "WebUI":
        if sys.platform in ("win32", "darwin") and (self.api.recorder or self.desktop):
            self.api._sync_clips = self._sync_clipboard
            self._sync_clipboard()
        self.thread.start()
        self.sessions_stop = threading.Event()
        if not self.api.recorder:
            diagnostics.start(self.api.data_dir, self.sessions_stop)
        if self.api.recorder:
            threading.Thread(target=self._sessions, name="account-watch", daemon=True).start()
            threading.Thread(target=self._outside, name="outside-watch", daemon=True).start()
            self.api.team.start()
        if getattr(sys, "frozen", False):
            threading.Thread(target=self._updates, name="release-watch", daemon=True).start()
        return self

    def _updates(self):
        next_check = time.monotonic() + 20
        while not self.sessions_stop.wait(self.api.UPDATE_POLL):
            # Standalone windows also queue downloads, but only the tray initiates periodic checks.
            if not self.api._queued_update and (not self.api.recorder or time.monotonic() < next_check):
                continue
            delay = 900  # successful release lookups are cached for 24 hours
            try:
                if self.api.background_update():
                    delay = self.api.UPDATE_POLL
            except Exception as exc:
                print("[update] check deferred:", type(exc).__name__)
            next_check = time.monotonic() + delay

    def _sessions(self):
        # A tray process can outlive every webview. Never touch a closed store.
        while not self.sessions_stop.wait(30):
            try:
                with self.api._session_guard:
                    if self.sessions_stop.is_set():
                        return
                    self.api.settings_mended()
                    self.api._corner()
                    self.api.account_beat(background=True)
            except Exception as exc:
                print("[session] check deferred:", type(exc).__name__)

    def _outside(self):
        """12-23: reminders and calendars you connected (outside.FRESH). Not during a game or a call."""
        from . import busy
        wait = 60
        while not self.sessions_stop.wait(wait):
            wait = 600
            try:
                if not busy.busy():
                    self.api.memory.wake()     # yesterday's summary, or what had no connection
                    self.api.refresh_outside(background=True)
            except Exception as exc:
                print("[outside] update deferred:", type(exc).__name__)

    def open(self) -> None:
        webbrowser.open(self.url)

    def stop(self) -> None:
        self.sessions_stop.set()
        # Only a graceful tray/application exit gets a bounded upload attempt.
        # Lock, logout and disconnect revoke access immediately.
        phone = self.api._phone
        todos = phone.mirror.todos if phone else None
        if todos:
            todos.flush(timeout=2.0)
        self.api.stop_phone()
        self.api.memory.close()
        self.api.team.close()
        if self.api.clips:
            self.api.clips.close()
        self.server.shutdown()
        self.server.server_close()
        with self.api._session_guard, self.api._update_guard:
            self.api.flush_gift_time()
            self.store.close()


def run_ui(cfg: Config, open_browser: bool = True) -> int:
    ui = WebUI(cfg).start()
    print(f"DeskMemory is at {ui.url}")
    print("(only this computer can open it; the link changes every time). Ctrl+C to stop.")
    if open_browser:
        ui.open()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        ui.stop()
    return 0
