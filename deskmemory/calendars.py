"""The user's calendars, only to look: when something takes place, where, with whom, and what the notes say.

    Google Calendar   has a secret address for every calendar, which the user copies from its settings. All of the calendar is
                      in the file behind it (ics.py).
    iCloud            speaks CalDAV (RFC 4791), and lets a program in with a password that was made only for it, the same one
                      as for the mail. One account has several calendars, and we ask for the days we need.
"""
from __future__ import annotations

import base64
import gzip
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import unquote, urljoin, urlsplit

from . import __version__, ics
from .mailbox import Gone, Refused, _bare, _tidy

GOOGLE = "https://calendar.google.com/calendar/ical/"
ICLOUD = "https://caldav.icloud.com/"
AHEAD = 14                   # days that a search without days goes through
MONTH = 31                   # ... and one that only says where to begin or to end
FAR = 366                    # days back and ahead that a search for words goes through
SHOWN, MATCHES = 40, 15      # events that a search returns: of some days, and with these words
PATIENCE = 30                # seconds for one answer of a server
LARGEST = 40_000_000         # bytes of a calendar file
WEEK = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_SECRET = re.compile(r"(?i)(?:https?|webcal)://(?:calendar|www)\.google\.com/calendar/ical/([^/\s?#]+)/(private-[\w-]+)/basic\.ics")
_DAV = "{DAV:}"
_CAL = "{urn:ietf:params:xml:ns:caldav}"


def google_address(pasted: str) -> str:
    """The "Secret address in iCal format" of a calendar, or "" for anything else."""
    m = _SECRET.fullmatch(pasted.strip().strip("<>\"'"))
    return f"{GOOGLE}{m[1]}/{m[2]}/basic.ics" if m else ""


# ---- what both have in common ----------------------------------------------------------------
class _Calendars:
    me = ""                                                # the user's own address there

    def close(self) -> None:
        pass                                               # it doesn't stay open

    def _events(self, first: datetime, last: datetime) -> list[tuple[dict, str, str]]:
        """What takes place then: (the event, how to find it again, the name of its calendar if there are several)"""
        raise NotImplementedError

    def search(self, words: str = "", since: float | None = None, until: float | None = None) -> dict:
        """{"found": how many, "items": [{"ref", "ts", "title", "text": all of it in one line}], "days": the first and the last one
        that it went through}. With words the ones closest to today, and one that repeats only once. Without, all in their order."""
        now = datetime.now()
        today, reach = datetime(now.year, now.month, now.day), timedelta(FAR if words else MONTH)
        first = datetime.fromtimestamp(since) if since else None
        last = datetime.fromtimestamp(until) if until else None
        if not first and not last:
            first, last = (today - reach, today + reach) if words else (today, today + timedelta(AHEAD))
        elif not last:
            last = first + reach
        elif not first:
            first = min(today, last - reach) if last > today else last - reach
        rows = self._events(first, last)
        if words:
            rows = self._matches(rows, words, now)
        found, most = len(rows), MATCHES if words else SHOWN
        return {"found": found, "days": (f"{first:%Y-%m-%d}", f"{last - timedelta(seconds=1):%Y-%m-%d}"), "items": [
            {"ref": ref, "ts": _stamp(x["at"]), "title": x["title"], "text": self._line(x, name)} for x, ref, name in rows[:most]]}

    @staticmethod
    def _matches(rows: list[tuple], words: str, now: datetime) -> list[tuple]:
        looks = [re.compile((r"(?<![^\W_])" if w[0].isascii() else "") + re.escape(w), re.I) for w in words.split()]
        fits: dict[tuple, int] = {}                        # one that repeats every day is a few hundred times in there
        best: dict[str, tuple] = {}

        def far(x):                                        # what is still to come counts as closer
            at = ics.midnight(x["at"])
            return (ics.midnight(x["until"]) < now, abs(at - now))
        for row in rows:
            x, entry = row[0], (row[0]["uid"], row[0]["instead"])
            if entry not in fits:
                people = " ".join(f"{p['name']} {p['address']}" for p in x["people"])
                fits[entry] = sum(bool(w.search(f"{x['title']} {x['where']} {row[2]} {people} {x['notes']}")) for w in looks)
            if not fits[entry]:
                continue
            key, rank = x["uid"] if x["repeats"] else row[1], (-fits[entry], *far(x))
            if key not in best or rank < best[key][0]:
                best[key] = rank, row
        found = sorted(best.values(), key=lambda r: r[0])
        return [row for (fit, *_), row in found if fit == found[0][0][0]]

    def _marks(self, x: dict) -> list[str]:
        mine = next((p["says"] for p in x["people"] if not p["asks"] and p["address"].lower() == self.me.lower()), "")
        return [*(["repeats"] if x["repeats"] else []), *(["the user declined"] if mine == "DECLINED" else []),
                *(["tentative"] if x["maybe"] or mine == "TENTATIVE" else ["not answered yet"] if mine == "NEEDS-ACTION" else []),
                *(["marked as free"] if x["free"] and isinstance(x["at"], datetime) else [])]

    def _line(self, x: dict, name: str) -> str:
        marks = [*([name] if name else []), *self._marks(x)]
        return (f"{when(x)}: {x['title'][:120] or '(no title)'}" + (f", {x['where'][:80]}" if x["where"] else "")
                + (f" ({'; '.join(marks)})" if marks else ""))

    def _found(self, ref: str) -> tuple[dict | None, str]:
        raise NotImplementedError

    def read(self, ref: str) -> dict:
        """One event: {"title", "ts", "when", "span": the same without words, "where", "calendar", "marks", "how": it repeats,
        "who": who invites, "guests": [(who, "yes" | "no" | "maybe" | "")], "link", "text"}"""
        x, name = self._found(ref)
        if not x:
            raise Gone
        said = {"ACCEPTED": "yes", "DECLINED": "no", "TENTATIVE": "maybe"}
        guests = [(p["name"] or p["address"], said.get(p["says"], "")) for p in x["people"] if not p["asks"]]
        asks = next((p["name"] or p["address"] for p in x["people"] if p["asks"]), "")
        return {"title": x["title"], "ts": _stamp(x["at"]), "when": when(x), "span": span(x), "where": x["where"], "calendar": name, "marks": self._marks(x),
                "how": x["how"], "who": asks, "guests": guests[:40], "link": x["url"], "text": _tidy(_bare(x["notes"]))}


def when(x: dict) -> str:
    """Wed 2026-12-30 14:00-15:00. With the day of the week, because the AI doesn't always get that right by itself."""
    def day(d):
        return f"{WEEK[d.weekday()]} {d:%Y-%m-%d}"
    at, until = x["at"], x["until"]
    if not isinstance(at, datetime):
        last = until - timedelta(1)
        return day(at) + (f" to {day(last)}" if last > at else "") + " (all day)"
    if until == at:
        return f"{day(at)} {at:%H:%M}"
    return f"{day(at)} {at:%H:%M}" + (f"-{until:%H:%M}" if until.date() == at.date() else f" to {day(until)} {until:%H:%M}")


def span(x: dict) -> str:
    """2026-12-30 14:00 – 15:00, for the person who opens it."""
    at, until = x["at"], x["until"]
    if not isinstance(at, datetime):
        last = until - timedelta(1)
        return f"{at:%Y-%m-%d}" + (f" – {last:%Y-%m-%d}" if last > at else "")
    return f"{at:%Y-%m-%d %H:%M}" + ("" if until == at else f" – {until:%H:%M}" if until.date() == at.date() else f" – {until:%Y-%m-%d %H:%M}")


def _stamp(at) -> float:
    try:
        return ics.midnight(at).timestamp()
    except (OSError, OverflowError, ValueError):           # Windows knows no clock before 1970
        return 0.0


# ---- Google ----------------------------------------------------------------------------------
class Google(_Calendars):
    def __init__(self, address: str):
        self.address = address
        self.me = unquote(address.removeprefix(GOOGLE).partition("/")[0])
        self.kept: ics.Calendar | None = None              # it is one file: once is enough for a question

    def _calendar(self) -> ics.Calendar:
        if self.kept is None:
            question = urllib.request.Request(self.address, headers={"User-Agent": f"DeskMemory/{__version__}", "Accept-Encoding": "gzip"})
            try:
                with urllib.request.urlopen(question, timeout=PATIENCE) as r:
                    raw = r.read(LARGEST)
                    raw = gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw
            except urllib.error.HTTPError as e:
                if e.code in (401, 403, 404, 410):         # there is no such address any more: the user has reset it
                    raise Refused from None
                raise
            if not raw.lstrip().startswith(b"BEGIN:VCALENDAR"):
                raise ConnectionError("this isn't a calendar")
            self.kept = ics.Calendar(raw)
        return self.kept

    def check(self) -> str:
        """What this calendar is called. The one that comes with an account has its address for a name."""
        return self._calendar().name or (self.me if not self.me.endswith("calendar.google.com") else "")

    def _events(self, first, last):
        return [(x, f"{x['which']} {x['uid']}", "") for x in self._calendar().between(first, last)]

    def _found(self, ref):
        which, _, uid = ref.partition(" ")
        return (self._calendar().one(uid, which) if re.fullmatch(r"\d{8}(T\d{6}Z)?", which) else None), ""


# ---- iCloud ----------------------------------------------------------------------------------
class ICloud(_Calendars):
    def __init__(self, address: str, password: str, home: str = ""):
        """home: where the calendars of this account are, if that is known from before."""
        self.me, self.password, self.home = address, password, home
        self.places: list[tuple[str, str]] | None = None   # (address, name) of each calendar

    def _ask(self, method: str, url: str, body: str = "", depth: str = "0") -> bytes:
        sign = base64.b64encode(f"{self.me}:{self.password}".encode()).decode()
        for _ in range(4):
            host = urlsplit(url).hostname or ""
            if host != urlsplit(ICLOUD).hostname and not (url.startswith("https://") and re.search(r"(?i)\.icloud\.com(\.cn)?$", host)):
                raise ConnectionError("iCloud sends us somewhere else")          # the password is only for Apple
            question = urllib.request.Request(url, body.encode() or None, {
                "User-Agent": f"DeskMemory/{__version__}", "Depth": depth, "Content-Type": "application/xml; charset=utf-8"}, method=method)
            question.add_unredirected_header("Authorization", f"Basic {sign}")
            try:
                with urllib.request.urlopen(question, timeout=PATIENCE) as r:
                    return r.read(LARGEST)
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 307, 308) and e.headers.get("Location"):
                    url = urljoin(url, e.headers["Location"])
                    continue
                if e.code == 401:
                    raise Refused from None
                raise
        raise ConnectionError("iCloud sends us in a circle")

    def _look_up(self, url: str, what: str, depth: str = "0") -> list[ET.Element]:
        """The answers to "what is that?"."""
        return self._answers(self._ask("PROPFIND", url, f'<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                                                        f'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>{what}</d:prop></d:propfind>', depth))

    @staticmethod
    def _answers(raw: bytes) -> list[ET.Element]:
        try:
            return ET.fromstring(raw).findall(f"{_DAV}response")
        except ET.ParseError:
            raise ConnectionError("iCloud says something odd") from None

    def check(self) -> str:
        """Sign in. Returns where the calendars of this account are."""
        at = ICLOUD
        for what, name in (("<d:current-user-principal/>", f"{_DAV}current-user-principal"), ("<c:calendar-home-set/>", f"{_CAL}calendar-home-set")):
            href = next((h for x in self._look_up(at, what) if (h := x.findtext(f".//{name}/{_DAV}href"))), "")
            if not href:
                raise ConnectionError("iCloud doesn't say where the calendars are")
            at = urljoin(at, href.strip())
        self.home = at
        return at

    def _calendars(self) -> list[tuple[str, str]]:
        if self.places is None:
            what = "<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/>"
            known = self.home
            try:
                answers = self._look_up(known or self.check(), what, "1")
            except urllib.error.HTTPError:                 # they have moved to another server
                if not known:
                    raise
                answers = self._look_up(self.check(), what, "1")
            places = []
            for x in answers:
                kinds = [c.get("name") for c in x.iter(f"{_CAL}comp")]
                if x.find(f".//{_DAV}resourcetype/{_CAL}calendar") is not None and (not kinds or "VEVENT" in kinds):          # not a list of reminders
                    places.append((urljoin(self.home, (x.findtext(f"{_DAV}href") or "").strip()), " ".join((x.findtext(f".//{_DAV}displayname") or "").split())))
            self.places = places
        return self.places

    def _events(self, first, last):
        places = self._calendars()
        span = f'start="{first - timedelta(1):%Y%m%dT%H%M%SZ}" end="{last + timedelta(1):%Y%m%dT%H%M%SZ}"'        # a day more: this isn't our clock
        body = ('<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><c:calendar-data/></d:prop>'
                f'<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range {span}/></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')

        def look(place):
            try:
                return self._answers(self._ask("REPORT", place[0], body, "1"))
            except urllib.error.HTTPError as e:            # one that somebody has stopped sharing, for example
                print(f"[connect] icloudcal: {e.code}")
                return e
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(look, places))
        if answers and all(isinstance(x, Exception) for x in answers):
            raise answers[0]
        out = []
        for (url, name), found in zip(places, answers):
            for x in found if isinstance(found, list) else ():
                at, raw = urljoin(url, (x.findtext(f"{_DAV}href") or "").strip()), x.findtext(f".//{_CAL}calendar-data") or ""
                out += [(event, f"{event['which']} {at}", name if len(places) > 1 else "") for event in ics.Calendar(raw.encode()).between(first, last)]
        return sorted(out, key=lambda r: (ics.midnight(r[0]["at"]), ics.midnight(r[0]["until"])))

    def _found(self, ref):
        which, _, at = ref.partition(" ")
        if not re.fullmatch(r"\d{8}(T\d{6}Z)?", which):
            return None, ""
        try:
            it = ics.Calendar(self._ask("GET", at))
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return None, ""
            raise
        x = next((x for uid in dict.fromkeys(e["uid"] for e in it.events) if (x := it.one(uid, which))), None)
        return x, next((name for url, name in self._calendars() if at.startswith(url)), "") if len(self._calendars()) > 1 else ""
