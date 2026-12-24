"""Google Tasks and Google Calendar, after signing in once in the browser (accounts.py). Read only.

The same client as for signing in and for the backups (login.py), but a permission of its own: asked for when you
import, and kept in its own file. We never ask for the text of the events (EVENT).
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.parse
import webbrowser
from datetime import datetime, timezone

from . import accounts, outside
from .config import DEFAULT_RELAY
from .login import LoginError, _json, google_tokens, refresh_access

# Google looks at an app first when it wants to read calendars. Until that is done, it warns everybody that the app
# isn't verified, and no more than 100 people can ever sign in this way. So the app doesn't offer it yet.
READY = bool(os.environ.get("DESKMEMORY_GOOGLE_IMPORT"))
SCOPE = "https://www.googleapis.com/auth/"
TASKS, CALENDARS, EVENTS = SCOPE + "tasks.readonly", SCOPE + "calendar.calendarlist.readonly", SCOPE + "calendar.events.readonly"
API = {"tasks": "https://tasks.googleapis.com/tasks/v1/", "calendar": "https://www.googleapis.com/calendar/v3/"}
KEPT = accounts.Kept("google")               # {"client", "secret", "refresh", "scope": what you allowed}
PAGES = 300                                  # of one list, at most
EVENT = ("nextPageToken,items(id,recurringEventId,status,summary,location,htmlLink,start,end,eventType,"
         "attendees(self,responseStatus))")
forget = KEPT.forget


def sign_in(data_dir, conn: str, open_browser=webbrowser.open) -> None:
    from .privacy import load_settings
    s = load_settings(data_dir)
    client, secret = s.google_client_id, s.google_client_secret
    if not client:                                                   # signed in with an email address, or not at all
        config = _json((s.ai_relay_url or DEFAULT_RELAY).rstrip("/") + "/v1/config")
        client, secret = config.get("google_client_id", ""), config.get("google_client_secret", "")
    token = google_tokens(client, secret, ("openid", TASKS, CALENDARS, EVENTS), open_browser)
    if not token.get("refresh_token"):
        raise LoginError("Google gave no long-lived permission")
    KEPT.save(data_dir, conn, {"client": client, "secret": secret, "refresh": token["refresh_token"], "scope": token.get("scope", "")})


def _access(data_dir, conn: str) -> tuple[str, set]:
    """(a permission for the next hour, what you allowed: Google lets you leave out a part)"""
    kept = KEPT.load(data_dir, conn)
    try:
        token = refresh_access(kept["client"], kept["secret"], kept["refresh"])
    except LoginError as e:
        if e.status in (400, 401) and "invalid_grant" in str(e):
            raise accounts.SignIn from None
        raise
    return token["access_token"], set((token.get("scope") or kept["scope"]).split())


def _all(url: str, token: str, **query) -> list[dict]:
    out = []
    for _ in range(PAGES):
        try:
            page = accounts.ask(url + "?" + urllib.parse.urlencode(query), token)
        except urllib.error.HTTPError as e:                          # a 403 can also be "too many questions"
            if e.code == 404 or e.code == 403 and not re.search(b"(?i)limitexceeded|quotaexceeded", e.read()):
                raise accounts.NotYours from None
            raise
        out += page.get("items", [])
        if not page.get("nextPageToken"):
            return out
        query["pageToken"] = page["nextPageToken"]
    raise ValueError("too many pages")                               # half a list would look like the rest was deleted


def _task(t: dict) -> dict:
    link = next((x["link"] for x in t.get("links") or [] if x.get("link")), "")                    # the email it was made from
    return {"id": t["id"], "title": t.get("title") or "", "notes": t.get("notes") or "", "url": link,
            "due": (t.get("due") or "")[:10]}                        # a day. Google doesn't say at what time, or if it repeats


def _todos(access: tuple[str, set], waiting: dict, since: float) -> tuple[list, set]:
    token, may = access
    if TASKS not in may:
        raise accounts.NotYours
    places, done = _all(API["tasks"] + "users/@me/lists", token, maxResults=100), set()

    def tasks(key: str, **query) -> list[dict]:
        return _all(f"{API['tasks']}lists/{key}/tasks", token, maxResults=100, showAssigned="true", **query)
    lists = [{"id": x["id"], "name": x.get("title") or "", "default": x is places[0], "items": [_task(t) for t in found]}
             for x, found in accounts.each(places, lambda key: tasks(key, showCompleted="false"))]
    here = {t["id"] for x in lists for t in x["items"]}
    for x in lists:                                                  # not among the open ones: finished, or deleted?
        gone = {item for item, home in waiting.items() if home == x["id"] and item not in here}
        if gone:
            finished = tasks(urllib.parse.quote(x["id"], safe=""), showCompleted="true", showHidden="true",
                             completedMin=f"{datetime.fromtimestamp(since, timezone.utc):%Y-%m-%dT%H:%M:%SZ}")
            done |= gone & {t["id"] for t in finished if t.get("status") == "completed"}
    return lists, done


def _moment(value: dict) -> tuple[datetime, bool]:
    """{"date": "2026-12-24"} or {"dateTime": "2026-12-24T09:00:00-05:00"} -> (in this computer's time, a whole day)"""
    if value.get("date"):
        return datetime.strptime(value["date"], "%Y-%m-%d"), True
    return datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None), False


def _events(access: tuple[str, set], days: tuple[datetime, datetime]) -> list[dict] | None:
    token, may = access
    if not may >= {CALENDARS, EVENTS}:
        raise accounts.NotYours
    first, last = (f"{x.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}" for x in days)
    out, calendars = {}, _all(API["calendar"] + "users/me/calendarList", token, maxResults=250)
    seen = [c for c in calendars if c.get("selected")]                # not the ones you switched off in Google Calendar
    for c, events in accounts.each(seen, lambda key: _all(f"{API['calendar']}calendars/{key}/events", token, singleEvents="true",
                                                          timeMin=first, timeMax=last, maxAttendees=1, maxResults=2500, fields=EVENT)):
        for e in events:
            if e.get("status") == "cancelled" or e.get("eventType") == "workingLocation" \
                    or any(x.get("self") and x.get("responseStatus") == "declined" for x in e.get("attendees") or []):
                continue
            (start, all_day), (until, _) = _moment(e["start"]), _moment(e["end"])
            found = outside.event("google", e.get("recurringEventId") or e["id"], e.get("summary") or "", start, until, all_day,
                                  calendar=c.get("summaryOverride") or c.get("summary") or "", color=c.get("backgroundColor") or "",
                                  place=e.get("location") or "", url=e.get("htmlLink") or "")
            out[found["id"]] = found
    return list(out.values()) if calendars else None                 # everybody has one: this answer isn't complete


def read(data_dir, conn: str, waiting: dict, full: bool, since: float) -> dict:
    """See outside.py. waiting = {id: list} of the to-dos we still hold as open."""
    days = accounts.window(full)
    return accounts.read_both(lambda: _access(data_dir, conn), lambda access: _todos(access, waiting, since), lambda access: _events(access, days), days)
