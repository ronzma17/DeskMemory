"""The open to-dos in Todoist, after signing in once in the browser (accounts.py). Read only.
https://developer.todoist.com/api/v1/
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta, timezone

from . import accounts

API = "https://api.todoist.com/api/v1/"
PAGES = 100                 # of 200 finished ones each, at most
# Its dates repeat in words. These are the ones we have too, said in full. The rest are "a custom schedule".
_REPEATS = {"daily": "every day|daily|每天", "weekdays": "every (week|work)day|每个工作日|每個工作日", "biweekly": "every (other week|2 weeks)",
            "weekly": "every (week|mon(day)?|tue(sday)?|wed(nesday)?|thu(rsday)?|fri(day)?|sat(urday)?|sun(day)?)|weekly|每周|每週",
            "monthly": "every month|monthly|每月", "yearly": "every year|yearly|每年"}


def _due(due: dict | None) -> tuple[str, str]:
    """2026-12-24, 2026-12-24T09:00:00 (wherever you are) or 2026-12-24T09:00:00Z"""
    value = (due or {}).get("date") or ""
    if len(value) < 19:
        return value[:10], ""
    moment = datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    if value.endswith("Z"):
        moment = moment.replace(tzinfo=timezone.utc).astimezone()
    return f"{moment:%Y-%m-%d}", f"{moment:%H:%M}"


def _repeat(due: dict) -> tuple[str, bool]:
    """(one of diary.REPEATS, True if its real schedule is more than we can keep)"""
    if not due.get("is_recurring"):
        return "", False
    said = re.sub(r"\s+(at\s+)?\d{1,2}([:.]\d\d)?\s*([ap]m)?$", "", " ".join((due.get("string") or "").lower().split()))
    name = next((name for name, words in _REPEATS.items() if re.fullmatch(words, re.sub(r"^ev\s", "every ", said))), "")
    return name, not name


def _plain(content: str) -> tuple[str, str]:
    """(the words, the first link in them). Todoist writes **bold** and [words](link)."""
    link = r"\[([^\]]+)\]\((https?://(?:[^\s()]|\([^\s()]*\))+)\)"           # there may be (one) more in the link
    first = re.search(link, content)
    return re.sub(r"\*\*(.+?)\*\*", r"\1", re.sub(link, r"\1", content)), first[2] if first else ""


def _task(t: dict) -> dict:
    title, url = _plain(t["content"])
    due, clock = _due(t.get("due"))
    repeat, custom = _repeat(t["due"]) if due else ("", False)
    return {"id": t["id"], "title": title, "notes": t.get("description") or "", "due": due or (t.get("deadline") or {}).get("date") or "",
            "time": clock, "priority": max(0, (t.get("priority") or 1) - 1), "repeat": repeat, "custom_repeat": custom, "url": url,
            "tags": t.get("labels") or []}


class Todoist(accounts.Open):
    def addresses(self) -> dict:
        return {"registration_endpoint": "https://api.todoist.com/oauth/register", "token_endpoint": "https://api.todoist.com/oauth/access_token",
                "authorization_endpoint": "https://app.todoist.com/oauth/authorize"}

    def todos(self, token: str, waiting: dict, since: float) -> tuple[list, set]:
        all_of = accounts.ask(API + "sync", token, form={"sync_token": "*", "resource_types": '["user", "projects", "items"]'})
        me, lists = (all_of.get("user") or {}).get("id"), {}
        for p in all_of["projects"]:
            if not (p.get("is_archived") or p.get("is_deleted")):
                lists[p["id"]] = {"id": p["id"], "name": p.get("name") or "", "default": bool(p.get("inbox_project")), "items": []}
        for t in all_of["items"]:
            if t["project_id"] in lists and not (t.get("checked") or t.get("is_deleted")) and t["content"].strip() \
                    and not t["content"].startswith("* ") and t.get("responsible_uid") in (None, me):     # "* " = a heading. Not other people's
                lists[t["project_id"]]["items"].append(_task(t))
        here = {t["id"] for x in lists.values() for t in x["items"]}
        gone = {item for item, home in waiting.items() if item not in here and home in lists}
        return list(lists.values()), self._finished(token, gone, since) if gone else set()

    def _finished(self, token: str, gone: set, since: float) -> set:
        """Which ones were ticked there. The others were deleted."""
        found, day, now = set(), datetime.fromtimestamp(since, timezone.utc), datetime.now(timezone.utc) + timedelta(days=1)
        while day < now and found != gone:
            until = min(now, day + timedelta(days=80))                  # three months at most in one question
            query = {"since": f"{day:%Y-%m-%dT%H:%M:%SZ}", "until": f"{until:%Y-%m-%dT%H:%M:%SZ}", "limit": 200}
            for _ in range(PAGES):
                page = accounts.ask(API + "tasks/completed/by_completion_date?" + urllib.parse.urlencode(query), token)
                found |= gone & {t["id"] for t in page["items"]}
                if not page.get("next_cursor"):
                    break
                query["cursor"] = page["next_cursor"]
            day = until
        return found


ACCOUNT = Todoist("todoist", "data:read")
