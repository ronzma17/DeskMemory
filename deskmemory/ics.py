"""Calendar files (iCalendar, RFC 5545): which events there are, and when each of them takes place in a span of days.

An event that repeats is in the file once, with a rule ("every other Tuesday until May"), the days left out, and an entry
of its own for every one that was moved or changed. Times come with the name of a place. What the clock says there is in the
file, too, which we need: Windows doesn't have the list of them.
"""
from __future__ import annotations

import calendar
import re
from bisect import bisect_right
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
STEPS = 30_000               # days, weeks, months or years that a rule goes on for, at most
LAST_YEAR = 2100             # of the clocks: until then we know when they are changed
_KNOWN = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS", "WKST"}
_PARAMETER = re.compile(r'([\w-]+)=((?:"[^"]*"|[^";:])*)')


# ---- the lines of the file -------------------------------------------------------------------
def _lines(raw: bytes) -> Iterator[tuple[str, dict, str]]:
    """(name, its parameters, value). A long line goes on in the next one, sometimes in the middle of a character."""
    raw = re.sub(rb"\r?\n[ \t]", b"", raw.replace(b"\r\n", b"\n"))
    for line in raw.decode("utf-8", "replace").split("\n"):
        m = re.match(r'([\w-]+)((?:;[\w-]+=(?:"[^"]*"|[^";:])*)*):(.*)', line)
        if m:
            yield m[1].upper(), {k.upper(): v.replace('"', "") for k, v in _PARAMETER.findall(m[2])}, m[3].rstrip("\r")


def _text(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


class Calendar:
    """raw: the file. name: what its owner calls it."""

    def __init__(self, raw: bytes):
        self.name, self.zones, self.events = "", {}, []    # every VEVENT: {"uid", "start", ...}, see _event()
        inside: list[str] = []
        parts: list[tuple] = []
        clocks: list[list] = []
        for name, more, value in _lines(raw):
            if name == "BEGIN":
                inside.append(value.strip().upper())
                if inside[-1] in ("VEVENT", "VTIMEZONE"):
                    parts, clocks = [], []
                elif inside[-1] in ("STANDARD", "DAYLIGHT"):
                    clocks.append([])
            elif name == "END":
                kind = value.strip().upper()
                if kind == "VTIMEZONE":
                    place = next((v for k, _, v in parts if k == "TZID"), "")
                    self.zones[place] = _clock(tuple(tuple((k, v) for k, _, v in part) for part in clocks))
                elif kind == "VEVENT" and (event := self._event(parts)):
                    self.events.append(event)
                while inside and inside.pop() != kind:     # one that never ended
                    pass
            elif inside[-1:] == ["VCALENDAR"] and name == "X-WR-CALNAME":
                self.name = _text(value)
            elif inside[-1:] in (["VEVENT"], ["VTIMEZONE"]):                 # not the alarm that is part of an event
                parts.append((name, more, value))
            elif inside[-1:] in (["STANDARD"], ["DAYLIGHT"]) and clocks:
                clocks[-1].append((name, more, value))
        self.changed: dict[str, dict] = {}                 # {uid: {which one of them: the entry that takes its place}}
        for event in self.events:
            if event["instead"] is not None:
                self.changed.setdefault(event["uid"], {})[event["instead"]] = event

    # ---- when
    def _zone(self, name: str) -> _Clock | ZoneInfo | None:
        """None: this computer's own."""
        if name and name not in self.zones:
            place = re.search(r"(?:^|/)([A-Z][\w-]+/[A-Z][\w/-]+)$", name)              # also "/example.org/2024/Europe/Berlin"
            try:
                self.zones[name] = ZoneInfo(place[1] if place else name)
            except (KeyError, ValueError, OSError):        # no such place, or a Windows PC without the list of them
                self.zones[name] = None
        return self.zones.get(name)

    def _time(self, more: dict, value: str) -> tuple[date | datetime, _Clock | ZoneInfo | timezone | None] | None:
        """(the day, or what the clock says, whose clock)"""
        m = re.match(r"(\d{4})(\d\d)(\d\d)(?:T(\d\d)(\d\d)(\d\d)?(Z)?)?", value.strip())
        try:
            if not m[4]:
                return date(int(m[1]), int(m[2]), int(m[3])), None
            wall = datetime(int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]), min(59, int(m[6] or 0)))
        except (TypeError, ValueError):
            return None
        return wall, timezone.utc if m[7] else self._zone(more.get("TZID", ""))

    # ---- one entry
    def _event(self, parts: list[tuple]) -> dict | None:
        one: dict[str, tuple[dict, str]] = {}
        for name, more, value in parts:
            one.setdefault(name, (more, value))
        start = self._time(*one["DTSTART"]) if "DTSTART" in one else None
        if not start:
            return None
        begins, clock = start
        end = self._time(*one["DTEND"]) if "DTEND" in one else None
        apart = bool(end) and isinstance(begins, datetime) and end[1] is not clock       # a flight ends by another clock than it begins
        if end and isinstance(end[0], datetime) == isinstance(begins, datetime):
            lasts = _moment(*end) - _moment(begins, clock) if apart else end[0] - begins
        elif "DURATION" in one:
            lasts = _span(one["DURATION"][1])
        else:
            lasts = timedelta(0 if isinstance(begins, datetime) else 1)
        dates = {k: [x for name, more, value in parts if name == k for v in value.split(",") if (x := self._time(more, v))] for k in ("EXDATE", "RDATE")}
        instead = self._time(*one["RECURRENCE-ID"]) if "RECURRENCE-ID" in one else None
        people = [{"name": p.get("CN", ""), "address": p.get("EMAIL") or re.sub(r"(?i)^mailto:", "", v.strip()), "says": p.get("PARTSTAT", "").upper(),
                   "asks": k == "ORGANIZER"} for k, p, v in parts if k in ("ATTENDEE", "ORGANIZER")]

        def said(*names):
            return next((t for n in names if n in one and (t := _text(one[n][1]))), "")
        return {"uid": one.get("UID", ({}, ""))[1].strip(), "start": begins, "clock": clock, "lasts": max(lasts, timedelta(0)), "apart": apart,
                "rule": _rule(one["RRULE"][1]) if "RRULE" in one else None, "how": one["RRULE"][1].strip() if "RRULE" in one else "",
                "repeats": "RRULE" in one or "RDATE" in one,
                "without": {_which(*x) for x in dates["EXDATE"]}, "also": dates["RDATE"], "instead": _which(*instead) if instead else None,
                "title": " ".join(said("SUMMARY").split()), "where": " ".join(said("LOCATION").split()), "notes": said("DESCRIPTION"),
                "url": said("X-GOOGLE-CONFERENCE", "CONFERENCE", "URL"), "people": people,
                "off": said("STATUS").upper() == "CANCELLED", "maybe": said("STATUS").upper() == "TENTATIVE",
                "free": said("TRANSP").upper() == "TRANSPARENT"}

    # ---- one of them
    def one(self, uid: str, which: str) -> dict | None:
        """The event that between() has found before."""
        if moved := self.changed.get(uid, {}).get(which):
            return None if moved["off"] else self._there(moved, moved["start"], which)
        day = datetime.strptime(which[:8], "%Y%m%d")
        return next((x for x in self.between(day - timedelta(1), day + timedelta(3)) if x["uid"] == uid and x["which"] == which), None)

    def _there(self, event: dict, begins: date | datetime, which: str) -> dict:
        clock, lasts = event["clock"], event["lasts"]
        if isinstance(begins, datetime):                   # a night shift ends at six, also in the night when the clocks change
            at = _here(_moment(begins, clock))
            until = _here(_moment(begins, clock) + lasts if event["apart"] else _moment(begins + lasts, clock))
        else:
            at, until = begins, begins + max(lasts, timedelta(1))
        return {**event, "at": at, "until": until, "which": which, "repeats": event["repeats"] or event["instead"] is not None}

    # ---- between two days
    def between(self, first: datetime, last: datetime) -> list[dict]:
        """What takes place from first up to last, both by this computer's clock. Each is the event with "at" and "until"
        (by this clock, too, or two days when it takes whole ones: the second one is the day after it), and "which" one it
        is of those that repeat."""
        out = []
        for event in self.events:
            if event["off"]:
                continue
            alone = event["instead"] is not None or not event["repeats"]
            for begins, clock in [(event["start"], event["clock"])] if alone else self._all(event, first, last):
                which = event["instead"] or _which(begins, clock)
                if not alone and (which in event["without"] or which[:8] in event["without"] or which in self.changed.get(event["uid"], ())):
                    continue
                x = self._there({**event, "clock": clock}, begins, which)
                if isinstance(begins, datetime):
                    there = x["at"] < last and (x["until"] > first or x["at"] == x["until"] and x["at"] >= first)
                else:
                    there = x["at"] < _date_after(last) and x["until"] > first.date()
                if there:
                    out.append(x)
        return sorted(out, key=lambda x: (midnight(x["at"]), midnight(x["until"])))

    def _all(self, event: dict, first: datetime, last: datetime) -> Iterator[tuple]:
        """When an event that repeats begins, by its own clock. first and last may leave out what is a day away from them."""
        start, clock = event["start"], event["clock"]
        whole = not isinstance(start, datetime)
        base = datetime(start.year, start.month, start.day) if whole else start
        early, late = first - event["lasts"] - timedelta(2), last + timedelta(2)
        seen = set()
        for wall in _repeats(base, event["rule"], early):
            if wall > late or event["rule"] and _over(wall, event["rule"], clock, whole):
                break
            seen.add(wall)
            yield (wall.date() if whole else wall), clock
        for wall, clock in event["also"]:
            if midnight(wall) not in seen:
                yield wall, clock


def _here(moment: datetime) -> datetime:
    """By this computer's clock."""
    try:
        return moment.astimezone().replace(tzinfo=None)
    except (OSError, OverflowError, ValueError):           # Windows knows no clock before 1970
        return moment.replace(tzinfo=None)


def _moment(wall: datetime, clock) -> datetime:
    if clock is None:
        try:
            return wall.astimezone(timezone.utc)
        except (OSError, OverflowError, ValueError):
            return wall.replace(tzinfo=timezone.utc)
    if isinstance(clock, _Clock):
        return (wall - clock.ahead(wall)).replace(tzinfo=timezone.utc)
    return wall.replace(tzinfo=clock).astimezone(timezone.utc)


def _which(wall: date | datetime, clock) -> str:
    """The name of one of those that repeat: 20261230 or 20261230T220000Z."""
    return f"{_moment(wall, clock):%Y%m%dT%H%M%SZ}" if isinstance(wall, datetime) else f"{wall:%Y%m%d}"


def midnight(x: date | datetime) -> datetime:
    return x if isinstance(x, datetime) else datetime(x.year, x.month, x.day)


def _date_after(last: datetime) -> date:
    """The first day that doesn't belong to a span that ends then."""
    return last.date() + timedelta(1 if last.time() > datetime.min.time() else 0)


def _span(value: str) -> timedelta:
    """P1DT2H30M"""
    m = re.fullmatch(r"([+-]?)P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", value.strip().upper())
    if not m or m[1] == "-":
        return timedelta(0)
    weeks, days, hours, minutes, seconds = (int(x or 0) for x in m.groups()[1:])
    return timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


# ---- the clock of a place --------------------------------------------------------------------
class _Clock:
    """How far it is ahead of UTC, from the changes to and from summer time that the file lists."""

    def __init__(self, parts: tuple):
        self.changes: list[tuple[datetime, timedelta]] = []
        first = None
        for part in parts:
            row = dict(reversed(part))
            start = re.match(r"(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)", row.get("DTSTART", ""))
            if not start:
                continue
            at, to, before = datetime(*map(int, start.groups())), _ahead(row.get("TZOFFSETTO", "")), _ahead(row.get("TZOFFSETFROM", ""))
            rule = _rule(row["RRULE"]) if "RRULE" in row else None
            for wall in _repeats(at, rule):
                if wall.year > LAST_YEAR or rule and _over(wall, rule, timezone(before), False):
                    break
                self.changes.append((wall, to))
            for name, value in part:
                if name == "RDATE":
                    self.changes += [(datetime(*map(int, m)), to) for m in re.findall(r"(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)", value)]
            if first is None or at < first[0]:
                first = at, before
        self.changes.sort(key=lambda x: x[0])
        self.before = first[1] if first else timedelta(0)

    def ahead(self, wall: datetime) -> timedelta:
        n = bisect_right(self.changes, wall, key=lambda x: x[0])
        return self.changes[n - 1][1] if n else self.before


@lru_cache(64)
def _clock(parts: tuple) -> _Clock:
    """iCloud sends every event with the clock of its place."""
    return _Clock(parts)


def _ahead(value: str) -> timedelta:
    """-0730"""
    m = re.match(r"([+-]?)(\d\d)(\d\d)", value.strip())
    return timedelta(hours=int(m[2]), minutes=int(m[3])) * (-1 if m[1] == "-" else 1) if m else timedelta(0)


# ---- what repeats ----------------------------------------------------------------------------
def _rule(value: str) -> dict | None:
    """FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH. None: one that we don't know (every hour, or by the Chinese calendar)."""
    row = {k.strip().upper(): v.strip().upper() for k, _, v in (x.partition("=") for x in value.split(";")) if v}
    if row.get("RSCALE") == "GREGORIAN":
        row = {k: v for k, v in row.items() if k not in ("RSCALE", "SKIP")}
    try:
        if row["FREQ"] not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or not row.keys() <= _KNOWN:
            return None
        rule = {"every": row["FREQ"], "step": max(1, int(row.get("INTERVAL", 1))), "count": int(row["COUNT"]) if "COUNT" in row else None,
                "until": re.sub(r"\W", "", row["UNTIL"]) if "UNTIL" in row else "", "week": DAYS.index(row.get("WKST", "MO")),
                "days": [(int(x[:-2] or 0), DAYS.index(x[-2:])) for x in row["BYDAY"].split(",")] if "BYDAY" in row else [],
                **{k: [int(x) for x in row[name].split(",")] if name in row else [] for k, name in (("dates", "BYMONTHDAY"), ("months", "BYMONTH"), ("only", "BYSETPOS"))}}
    except (KeyError, ValueError):
        return None
    return rule


def _over(wall: datetime, rule: dict, clock, whole: bool) -> bool:
    """Is the rule at its end before this one?"""
    until = rule["until"]
    if not until:
        return False
    if whole or "T" not in until:
        return f"{wall:%Y%m%d}" > until[:8]
    return (_which(wall, clock) if until.endswith("Z") else f"{wall:%Y%m%dT%H%M%S}") > until


def _repeats(start: datetime, rule: dict | None, early: datetime | None = None) -> Iterator[datetime]:
    """When it takes place, by its own clock. The first one is the start. early: what comes before it may be left out."""
    yield start
    if not rule:
        return
    count, step, left = rule["count"], rule["step"], STEPS
    done = 1
    skip = 0
    if early and count is None and early > start:          # a rule from ten years ago needn't go through every day since
        skip = {"DAILY": (early - start).days // step - 1, "WEEKLY": (early - start).days // (7 * step) - 1}.get(rule["every"], 0)
    for period in range(max(0, skip), max(0, skip) + left):
        try:
            days = _period(start, rule, period * step)
        except (ValueError, OverflowError):                # after the year 9999
            return
        if rule["only"]:
            days = sorted({days[n - 1 if n > 0 else n] for n in rule["only"] if n and -len(days) <= (n - 1 if n > 0 else n) < len(days)})
        for day in days:
            wall = datetime(day.year, day.month, day.day, start.hour, start.minute, start.second)
            if wall <= start:
                continue
            if count is not None and done >= count:
                return
            done += 1
            yield wall
        if count is not None and done >= count:
            return


def _period(start: datetime, rule: dict, n: int) -> list[date]:
    """The days that a rule means in one day, week, month or year: the n-th after that of the start."""
    months, dates, days = rule["months"], rule["dates"], rule["days"]
    if rule["every"] == "DAILY":
        found = [start.date() + timedelta(n)]
    elif rule["every"] == "WEEKLY":
        monday = start.date() - timedelta((start.weekday() - rule["week"]) % 7) + timedelta(7 * n)
        found = sorted(monday + timedelta((day - rule["week"]) % 7) for day in {d for _, d in days} or {start.weekday()})
    elif rule["every"] == "MONTHLY":
        year, month = divmod(start.year * 12 + start.month - 1 + n, 12)
        found = _in_month(year, month + 1, start, dates, days)
    else:
        year = start.year + n
        if days and not months and not dates:              # "the last Friday of the year", or every Friday of it
            first, size = date(year, 1, 1), 366 if calendar.isleap(year) else 365
            found = _by_weekday([first + timedelta(i) for i in range(size)], days)
        else:
            found = [d for month in sorted(months or ([start.month] if not dates else range(1, 13))) for d in _in_month(year, month, start, dates, days)]
    if rule["every"] in ("DAILY", "WEEKLY"):
        found = [d for d in found if not dates or d.day in dates or d.day - calendar.monthrange(d.year, d.month)[1] - 1 in dates]
        if rule["every"] == "DAILY" and days:
            found = [d for d in found if d.weekday() in {x for _, x in days}]
    return [d for d in found if not months or d.month in months]


def _in_month(year: int, month: int, start: datetime, dates: list[int], days: list[tuple[int, int]]) -> list[date]:
    size = calendar.monthrange(year, month)[1]
    every = [date(year, month, n + 1) for n in range(size)]
    if dates:
        found = [d for d in every if d.day in dates or d.day - size - 1 in dates]
        return [d for d in found if d in _by_weekday(every, days)] if days else found
    return _by_weekday(every, days) if days else [d for d in every if d.day == start.day]


def _by_weekday(every: list[date], days: list[tuple[int, int]]) -> list[date]:
    """(2, 1) = the second Tuesday, (-1, 4) = the last Friday, (0, 0) = each Monday"""
    found = set()
    for n, day in days:
        these = [d for d in every if d.weekday() == day]
        found.update(these if not n else these[n - 1:n] if n > 0 else these[n:][:1] if -n <= len(these) else [])
    return sorted(found)
