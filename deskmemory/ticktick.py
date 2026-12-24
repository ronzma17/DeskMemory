"""The open to-dos in TickTick, after signing in once in the browser (accounts.py). Read only.
滴答清单 is the same app for mainland China: its own site, and its own accounts.
https://developer.ticktick.com/docs#/openapi and https://developer.dida365.com/docs#/openapi
"""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import accounts, mac_eventkit

LOOK = 30                   # finished or deleted? Ask one by one about so many at most
WEEK = ["SU", "MO", "TU", "WE", "TH", "FR", "SA"]


def _moment(value: str | None) -> datetime | None:
    """2026-12-24T03:00:00.000+0000"""
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?([+-]\d{4}|Z)", value or "")
    return datetime.strptime(m[1] + m[2], "%Y-%m-%dT%H:%M:%S%z") if m else None


def _day(moment: datetime, zone: str) -> datetime:
    """An all-day date is midnight in the to-do's own time zone."""
    try:
        return moment.astimezone(ZoneInfo(zone))
    except (KeyError, ValueError, OSError):                # no such zone, or a Windows PC without the list of them
        return moment.astimezone(timezone.utc) + timedelta(hours=12)


def _due(t: dict) -> tuple[str, str]:
    start, due = _moment(t.get("startDate")), _moment(t.get("dueDate"))
    if not (start or due):
        return "", ""
    if t.get("isAllDay"):                                  # from one day to another: until midnight after the last one
        day = _day(due or start, t.get("timeZone") or "") - timedelta(days=1 if start and due and due > start else 0)
        return f"{day:%Y-%m-%d}", ""
    here = (start or due).astimezone()                     # from one hour to another: when it starts, that's when it rings
    return f"{here:%Y-%m-%d}", f"{here:%H:%M}"


def _repeat(t: dict, due: str) -> tuple[str, bool]:
    """RRULE:FREQ=WEEKLY;INTERVAL=1;BYDAY=MO -> (one of diary.REPEATS, True if its real schedule is more than we can keep)"""
    flag = t.get("repeatFlag") or ""
    if not flag:
        return "", False
    rule = dict(x.split("=", 1) for x in flag.removeprefix("RRULE:").upper().split(";") if "=" in x)
    days = [x for x in rule.pop("BYDAY", "").split(",") if x]
    kind, every = rule.pop("FREQ", ""), rule.pop("INTERVAL", "1")
    rule.pop("WKST", None)
    # the 5th of every month, or of every May: that is what its date says as well
    same = {"BYMONTHDAY": str(int(due[8:])), "BYMONTH": str(int(due[5:7]))}
    fancy = (not flag.startswith("RRULE:") or any(v != same.get(k) for k, v in rule.items()) or not set(days) <= set(WEEK)
             or str(t.get("repeatFrom")) == "1")            # counted from when you finish it
    kinds = ["DAILY", "WEEKLY", "MONTHLY", "YEARLY"]
    return mac_eventkit.repeat_name(kinds.index(kind) if kind in kinds else 9, int(every) if every.isdigit() else 0,
                                    [] if fancy else sorted(1 + WEEK.index(x) for x in days), fancy)


def _task(t: dict) -> dict:
    title, notes = (t.get("title") or "").strip(), (t.get("content") or t.get("desc") or "").strip()
    if not title:
        title, _, notes = notes.partition("\n")
    due, clock = _due(t)
    repeat, custom = _repeat(t, due) if due else ("", False)
    return {"id": t["id"], "title": title, "notes": notes, "due": due, "time": clock, "priority": {1: 1, 3: 2, 5: 3}.get(t.get("priority"), 0),
            "repeat": repeat, "custom_repeat": custom, "url": "", "tags": t.get("tags") or [],
            # made one after the other, their ids only differ at the end
            "subtasks": [{"id": str(x.get("id") or "")[-16:], "text": x.get("title") or "", "done": bool(x.get("status"))} for x in t.get("items") or []]}


class TickTick(accounts.Open):
    def __init__(self, name: str, host: str):
        super().__init__(name, "tasks:read")
        self.host = host

    def addresses(self) -> dict:
        """As their own site says (RFC 8414)."""
        at = accounts.ask(f"https://{self.host}/.well-known/oauth-authorization-server")
        for k in ("registration_endpoint", "authorization_endpoint", "token_endpoint"):
            if not re.match(rf"https://([a-z0-9-]+\.)*{re.escape(self.host)}/", at[k]):
                raise ValueError("not their site")
        return at

    def _ask(self, token: str, *path: str, **more):
        return accounts.ask(f"https://api.{self.host}/open/v1/" + "/".join(urllib.parse.quote(x, safe="") for x in path), token, **more)

    def todos(self, token: str, waiting: dict, since: float) -> tuple[list, set]:
        lists = []
        for p in [{"id": "inbox"}, *self._ask(token, "project")]:
            if p.get("closed") or p.get("kind") == "NOTE":              # archived, or not to-dos
                continue
            try:
                tasks = self._ask(token, "project", p["id"], "data").get("tasks") or []
            except urllib.error.HTTPError as e:                         # somebody else's, not shared any more
                if e.code not in (403, 404):
                    raise
                continue
            home = p["id"]
            if home == "inbox":                                         # its to-dos know its real id
                home = next((x for x in [*(t.get("projectId") for t in tasks), *waiting.values()] if x and x.startswith("inbox")), home)
            lists.append({"id": home, "name": p.get("name") or "", "default": p["id"] == "inbox",
                          "items": [_task(t) for t in tasks if not t.get("status") and t.get("kind") != "NOTE"]})
        here, homes = {t["id"] for x in lists for t in x["items"]}, {x["id"] for x in lists}
        gone = {item: home for item, home in waiting.items() if item not in here and home in homes}
        return lists, self._finished(token, gone, since) if gone else set()

    def _finished(self, token: str, gone: dict, since: float) -> set:
        """Which ones were ticked there. The others were deleted."""
        a, b = datetime.fromtimestamp(since, timezone.utc), datetime.now(timezone.utc) + timedelta(days=1)
        rows = self._ask(token, "task", "completed", body={"startDate": f"{a:%Y-%m-%dT%H:%M:%S.000+0000}", "endDate": f"{b:%Y-%m-%dT%H:%M:%S.000+0000}"})
        found = {t["id"] for t in rows if t.get("status") == 2} & set(gone)
        for item in sorted(set(gone) - found)[:LOOK]:                   # that answer may not have all of them
            try:
                t = self._ask(token, "project", gone[item], "task", item)
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                continue
            if t and t.get("status") == 2:
                found.add(item)
        return found


INTERNATIONAL, CHINA = TickTick("ticktick", "ticktick.com"), TickTick("dida", "dida365.com")
