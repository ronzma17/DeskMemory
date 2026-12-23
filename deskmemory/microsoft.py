"""Microsoft To Do and the Outlook calendar, after signing in once in the browser. Read only.

The same sign-in as for Google (login.py: a code for a token, PKCE, state), without a secret: this is a
"public client" for Microsoft. What we may read: to-dos, and calendars without the text of the events
(Calendars.ReadBasic). The long-lived token stays on this computer, protected like every other secret
(DPAPI on Windows, the Keychain on a Mac). It never goes to our server.
"""
from __future__ import annotations

import gzip
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import outside
from .crypto import _protect, _unprotect
from .login import LoginError, _json, pkce_pair, wait_for_code

# The app's public id at Microsoft (Entra admin center > App registrations). Not a secret. Empty: the
# app doesn't offer Microsoft.
CLIENT_ID = os.environ.get("DESKMEMORY_MICROSOFT_CLIENT", "")
AUTH = "https://login.microsoftonline.com/common/oauth2/v2.0/"
GRAPH = "https://graph.microsoft.com/v1.0"
SCOPES = "offline_access Tasks.Read Calendars.ReadBasic"
TOKEN_FILE = "microsoft_refresh.dpapi"       # {"id": the connection it belongs to, "token"}
PAGES = 300                                  # of one list, at most
NEAR = (30, 90)                              # days back and ahead that every update reads. All of outside.SPAN: once a day
WINDOW = 120                                 # days of a calendar in one question. Outlook may give up on a long one (503)
EVENT = "subject,start,end,isAllDay,isCancelled,responseStatus,location,webLink,seriesMasterId"


class SignIn(Exception):
    """The permission ran out or was taken back: sign in again."""


# ---- the token on this computer ------------------------------------------------------------------
def _save(data_dir, conn: str, token: str) -> None:
    path = Path(data_dir) / TOKEN_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_protect(json.dumps({"id": conn, "token": token}).encode()))
    tmp.replace(path)


def _load(data_dir, conn: str) -> str:
    """Only for the connection it was made for: never another person's calendar in this memory."""
    try:
        kept = json.loads(_unprotect((Path(data_dir) / TOKEN_FILE).read_bytes()))
    except (OSError, ValueError):
        raise SignIn from None
    if kept.get("id") != conn or not kept.get("token"):
        raise SignIn
    return kept["token"]


def forget(data_dir, conn: str = "") -> None:
    """conn: only the token of that connection, not one that replaced it."""
    try:
        if conn:
            _load(data_dir, conn)
        (Path(data_dir) / TOKEN_FILE).unlink(missing_ok=True)
    except SignIn:
        pass


# ---- signing in ------------------------------------------------------------------------------------
def sign_in(data_dir, conn: str, open_browser=webbrowser.open) -> None:
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    port: list = []
    back: dict = {}

    def waiter():
        try:
            back["code"] = wait_for_code(port, state)
        except LoginError as e:
            back["error"] = e
    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    while not port:
        if not thread.is_alive():
            raise LoginError("couldn't wait for the browser")
        threading.Event().wait(0.01)
    redirect = f"http://localhost:{port[0]}"           # Microsoft ignores the port, for "localhost" only
    open_browser(AUTH + "authorize?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "response_type": "code", "redirect_uri": redirect, "response_mode": "query",
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account"}))
    thread.join()
    if "error" in back:
        raise back["error"]
    token = _json(AUTH + "token", {"client_id": CLIENT_ID, "grant_type": "authorization_code", "code": back["code"],
                                   "redirect_uri": redirect, "code_verifier": verifier, "scope": SCOPES})
    if not token.get("refresh_token"):
        raise LoginError("Microsoft gave no long-lived permission")
    _save(data_dir, conn, token["refresh_token"])


def _access(data_dir, conn: str) -> str:
    try:
        token = _json(AUTH + "token", {"client_id": CLIENT_ID, "grant_type": "refresh_token",
                                       "refresh_token": _load(data_dir, conn), "scope": SCOPES})
    except LoginError as e:
        if e.status in (400, 401) and re.search("invalid_grant|interaction_required|consent_required", str(e)):
            raise SignIn from None
        raise
    if token.get("refresh_token"):                     # each one replaces the one before
        _save(data_dir, conn, token["refresh_token"])
    return token["access_token"]


# ---- reading -------------------------------------------------------------------------------------------
def _get(url: str, token: str) -> dict:
    if not url.startswith(GRAPH + "/"):
        raise ValueError("not Microsoft Graph")
    for turn in range(3):
        try:
            ask = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(ask, timeout=60) as r:
                raw = r.read()
                return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503, 504) or turn == 2:
                raise
            wait = e.headers.get("Retry-After") or ""
            time.sleep(min(20, int(wait) if wait.isdigit() else 2 * (turn + 1)))
    raise AssertionError


def _all(path: str, token: str, **query) -> list[dict]:
    url, out = GRAPH + path + ("?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote) if query else ""), []
    for _ in range(PAGES):
        page = _get(url, token)
        out += page.get("value", [])
        url = page.get("@odata.nextLink")
        if not url:
            return out
    raise ValueError("too many pages")                  # half a list would look like the rest was deleted


def _local(value) -> datetime | None:
    """{"dateTime": "2026-12-24T07:00:00.0000000", "timeZone": "UTC"} (we never ask for another zone)"""
    if not value or not value.get("dateTime"):
        return None
    return datetime.strptime(value["dateTime"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def _due_day(value) -> str:
    """A due date is a day, sent as the UTC time of its midnight in the place where it was set: here,
    usually. Otherwise the nearest midnight."""
    here = _local(value)
    if here is None:
        return ""
    if (here.hour, here.minute) != (0, 0):
        here = datetime.strptime(value["dateTime"][:19], "%Y-%m-%dT%H:%M:%S") + timedelta(hours=12)
    return f"{here:%Y-%m-%d}"


def _repeat(recurrence) -> tuple[str, bool]:
    """(one of diary.REPEATS, True if its real schedule is more than we can keep)"""
    pattern = (recurrence or {}).get("pattern") or {}
    if not pattern:
        return "", False
    days = sorted(pattern.get("daysOfWeek") or [])
    if ((recurrence.get("range") or {}).get("type") or "noEnd") == "noEnd":
        kind, every = pattern.get("type"), pattern.get("interval")
        if (kind, every) == ("weekly", 1) and days == ["friday", "monday", "thursday", "tuesday", "wednesday"]:
            return "weekdays", False
        name = {("daily", 1): "daily", ("weekly", 1): "weekly", ("weekly", 2): "biweekly", ("absoluteMonthly", 1): "monthly",
                ("absoluteYearly", 1): "yearly"}.get((kind, every))
        if name and (kind != "weekly" or len(days) <= 1):
            return name, False
    return "", True


def _task(t: dict) -> dict:
    due, alert = _due_day(t.get("dueDateTime")), _local(t.get("reminderDateTime")) if t.get("isReminderOn") else None
    if alert and not due:
        due = f"{alert:%Y-%m-%d}"
    body = t.get("body") or {}
    notes = body.get("content") or ""
    if body.get("contentType") == "html":
        notes = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", notes)))
    repeat, custom = _repeat(t.get("recurrence")) if due else ("", False)
    return {"id": t["id"], "title": t.get("title") or "", "notes": notes.strip(), "due": due,
            "time": f"{alert:%H:%M}" if alert and f"{alert:%Y-%m-%d}" == due else "",
            "priority": {"high": 3, "low": 1}.get(t.get("importance"), 0), "repeat": repeat, "custom_repeat": custom, "url": ""}


def _todos(token: str, waiting: dict) -> tuple[list, set]:
    lists, done = [], set()
    for x in _all("/me/todo/lists", token):
        if x.get("wellknownListName") == "flaggedEmails":      # mails, not to-dos
            continue
        tasks = _all(f"/me/todo/lists/{urllib.parse.quote(x['id'], safe='')}/tasks", token, **{"$filter": "status ne 'completed'"})
        lists.append({"id": x["id"], "name": x.get("displayName") or "", "default": x.get("wellknownListName") == "defaultList",
                      "items": [_task(t) for t in tasks]})
    here, homes = {r["id"] for x in lists for r in x["items"]}, {x["id"] for x in lists}
    for item, home in waiting.items():                          # not open any more: finished, or deleted?
        if item in here or home not in homes:
            continue
        try:
            t = _get(f"{GRAPH}/me/todo/lists/{urllib.parse.quote(home, safe='')}/tasks/{urllib.parse.quote(item, safe='')}", token)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            continue
        if t.get("status") == "completed":
            done.add(item)
    return lists, done


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _events(token: str, window: tuple[datetime, datetime]) -> list[dict]:
    a, b = window
    parts = [(a + timedelta(days=n), min(b, a + timedelta(days=n + WINDOW))) for n in range(0, (b - a).days, WINDOW)]
    out = {}
    for c in _all("/me/calendars", token):
        path = f"/me/calendars/{urllib.parse.quote(c['id'], safe='')}/calendarView"
        for first, last in parts:
            for e in _all(path, token, startDateTime=_utc(first), endDateTime=_utc(last), **{"$select": EVENT, "$top": 200}):
                if e.get("isCancelled") or (e.get("responseStatus") or {}).get("response") == "declined":
                    continue
                all_day = bool(e.get("isAllDay"))
                # an all-day event has dates: midnight "UTC" stands for midnight wherever you are
                start, until = ((datetime.strptime(e[k]["dateTime"][:19], "%Y-%m-%dT%H:%M:%S") if all_day else _local(e[k])) for k in ("start", "end"))
                found = outside.event("microsoft", e.get("seriesMasterId") or e["id"], e.get("subject") or "", start, until, all_day,
                                      calendar=c.get("name") or "", color=c.get("hexColor") or "",
                                      place=(e.get("location") or {}).get("displayName") or "", url=e.get("webLink") or "")
                out[found["id"]] = found
    return list(out.values())


def read(data_dir, conn: str, waiting: dict, full: bool = True) -> dict:
    """See outside.py. waiting = {id: list} of the to-dos we still hold as open."""
    now = datetime.now()
    today = datetime(now.year, now.month, now.day)
    window = outside.span(now) if full else (today - timedelta(days=NEAR[0]), today + timedelta(days=NEAR[1]))
    try:
        token = _access(data_dir, conn)
        out = {"state": "ok", "denied": [], "lists": None, "done": set(), "events": None, "window": window}
        for part, get in (("reminders", lambda: _todos(token, waiting)), ("calendar", lambda: _events(token, window))):
            try:
                found = get()
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise SignIn from None
                if e.code != 403:
                    raise
                out["denied"].append(part)                      # a work account may allow only one of the two
                continue
            if part == "calendar":
                out["events"] = found
            else:
                out["lists"], out["done"] = found
        return out if len(out["denied"]) < 2 else {"state": "denied", "denied": out["denied"]}
    except SignIn:
        return {"state": "signin"}
    except LoginError as e:
        return {"state": "offline" if e.offline else "error"}
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        return {"state": "error" if isinstance(e, urllib.error.HTTPError) else "offline"}
