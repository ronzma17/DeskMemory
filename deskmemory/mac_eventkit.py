"""Read the open reminders and the calendar on this Mac (EventKit). macOS asks the person once for each.
Nothing is changed there."""
from __future__ import annotations

import threading
from datetime import datetime

from . import outside

EVENT, REMINDER = 0, 1      # EKEntityType
NOT_ASKED, FULL = 0, 3      # EKAuthorizationStatus
CANCELED, DECLINED = 3, 3   # EKEventStatusCanceled, EKParticipantStatusDeclined
WAIT = 120                  # seconds for the person to answer macOS
UNSET = 1 << 40             # NSDateComponentUndefined is NSIntegerMax


def priority(value: int) -> int:
    """Apple: 1-4 high, 5 medium, 6-9 low, 0 none. Ours: 3, 2, 1, 0."""
    return 0 if not 0 < value < 10 else 3 if value < 5 else 2 if value == 5 else 1


def _due(parts) -> tuple[str, str]:
    if parts is None or max(parts.year(), parts.month(), parts.day()) > UNSET:
        return "", ""
    timed = max(parts.hour(), parts.minute()) < UNSET
    moment = parts.date() if timed and parts.timeZone() is not None else None
    if moment is not None:                                 # it can be set in another time zone: what that is here
        here = datetime.fromtimestamp(moment.timeIntervalSince1970())
        return f"{here:%Y-%m-%d}", f"{here:%H:%M}"
    return (f"{parts.year():04d}-{parts.month():02d}-{parts.day():02d}",
            f"{parts.hour():02d}:{parts.minute():02d}" if timed else "")


def _repeat(rules) -> tuple[str, bool]:
    if not rules:
        return "", False
    rule = rules[0]
    days = sorted(d.dayOfTheWeek() for d in rule.daysOfTheWeek() or ())
    fancy = (len(rules) > 1 or rule.recurrenceEnd() is not None or rule.setPositions() or rule.daysOfTheYear()
             or rule.weeksOfTheYear() or len(rule.daysOfTheMonth() or ()) > 1 or len(rule.monthsOfTheYear() or ()) > 1)
    return repeat_name(rule.frequency(), rule.interval(), days, bool(fancy))


def repeat_name(kind: int, every: int, days: list[int], fancy: bool) -> tuple[str, bool]:
    """(one of diary.REPEATS, True if its real schedule is more than we can keep)
    kind: 0 daily, 1 weekly, 2 monthly, 3 yearly. days: 1 = Sunday. An iPhone sends the same (phone_import.py)."""
    if not fancy:
        if kind == 1 and every == 1 and days == [2, 3, 4, 5, 6]:
            return "weekdays", False
        if len(days) <= (1 if kind == 1 else 0):
            name = {(0, 1): "daily", (1, 1): "weekly", (1, 2): "biweekly", (2, 1): "monthly", (3, 1): "yearly"}.get((kind, every))
            if name:
                return name, False
    return "", True


def _ids(items) -> list[tuple[str, object]]:
    """The calendar server's own id: it stays the same when a Mac loads everything again, and on another
    Mac. The local one doesn't. Copies that share one get the local id behind it."""
    seen, out = set(), []
    for x in sorted(items, key=lambda x: str(x.calendarItemIdentifier())):
        local = str(x.calendarItemIdentifier())
        key = str(x.calendarItemExternalIdentifier() or local)
        out.append((f"{key}/{local}" if key in seen else key, x))
        seen.add(key)
    return out


def _url(item) -> str:
    url = item.URL()
    return str(url.absoluteString() or "") if url else ""


def _reminder(key: str, reminder) -> dict:
    due, clock = _due(reminder.dueDateComponents())
    repeat, custom = _repeat(reminder.recurrenceRules()) if due else ("", False)
    return {"id": key, "title": str(reminder.title() or ""), "notes": str(reminder.notes() or ""), "due": due, "time": clock,
            "priority": priority(reminder.priority()), "repeat": repeat, "custom_repeat": custom, "url": _url(reminder)}


def _color(calendar) -> str:
    try:
        from AppKit import NSColorSpace
        c = calendar.color().colorUsingColorSpace_(NSColorSpace.sRGBColorSpace())
        return "#" + "".join(f"{round(max(0, min(1, x)) * 255):02x}" for x in (c.redComponent(), c.greenComponent(), c.blueComponent()))
    except Exception:                                      # no colour: the page has one of its own
        return ""


def _declined(event) -> bool:
    return bool(event.hasAttendees()) and any(p.isCurrentUser() and p.participantStatus() == DECLINED for p in event.attendees() or ())


def _events(found, colors: dict) -> list[dict]:
    out = []
    for e in found:
        if e.status() == CANCELED or not str(e.title() or "").strip() or _declined(e):
            continue
        calendar = e.calendar()
        name = str(calendar.calendarIdentifier()) if calendar else ""
        if name not in colors:
            colors[name] = _color(calendar) if calendar else ""
        out.append(outside.event(
            "apple", str(e.calendarItemExternalIdentifier() or e.calendarItemIdentifier()) + "/" + name, str(e.title()),
            datetime.fromtimestamp(e.startDate().timeIntervalSince1970()), datetime.fromtimestamp(e.endDate().timeIntervalSince1970()),
            bool(e.isAllDay()), calendar=str(calendar.title() or "") if calendar else "", color=colors[name],
            place=str(e.location() or ""), url=_url(e)))
    return out


def _allowed(store, kind: int, ask: bool) -> bool:
    status = type(store).authorizationStatusForEntityType_(kind)
    if status != NOT_ASKED or not ask:
        return status == FULL
    answered, answer = threading.Event(), []

    def reply(granted, _error):
        answer.append(bool(granted))
        answered.set()
    if kind == REMINDER:
        store.requestFullAccessToRemindersWithCompletion_(reply)
    else:
        store.requestFullAccessToEventsWithCompletion_(reply)
    return answered.wait(WAIT) and answer[0]


def _fetch(store, predicate) -> list | None:
    done, found = threading.Event(), []

    def fetched(reminders):
        if reminders is not None:
            found.append(list(reminders))
        done.set()
    store.fetchRemindersMatchingPredicate_completion_(predicate, fetched)
    return found[0] if done.wait(60) and found else None


def read(ask: bool, since: float) -> dict:
    """See outside.py. since = how far back to look for finished reminders."""
    import objc
    from EventKit import EKEventStore
    from Foundation import NSDate
    with objc.autorelease_pool():
        asking = EKEventStore.alloc().init()
        may = {kind: _allowed(asking, kind, ask) for kind in (REMINDER, EVENT)}
        denied = [name for kind, name in ((REMINDER, "reminders"), (EVENT, "calendar")) if not may[kind]]
        if len(denied) == 2:
            # never asked: these came with another Mac's backup, or macOS forgot. Only a click may ask
            new_here = not ask and all(EKEventStore.authorizationStatusForEntityType_(kind) == NOT_ASKED for kind in may)
            return {"state": "ask" if new_here else "denied", "denied": denied}
        store = EKEventStore.alloc().init()                # one made before the answer keeps seeing nothing
        out = {"state": "ok", "denied": denied, "lists": None, "done": set(), "events": None}
        when = NSDate.dateWithTimeIntervalSince1970_
        if may[REMINDER]:
            out["lists"] = []
            calendars = list(store.calendarsForEntityType_(REMINDER) or ())
            if calendars:                                  # nil would mean every calendar
                main = store.defaultCalendarForNewReminders()
                main = main.calendarIdentifier() if main else None
                open_ones = _fetch(store, store.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(None, None, calendars))
                finished = _fetch(store, store.predicateForCompletedRemindersWithCompletionDateStarting_ending_calendars_(
                    when(since), None, calendars))
                if open_ones is None or finished is None:
                    return {"state": "error"}
                lists = {str(c.calendarIdentifier()): {"id": str(c.calendarIdentifier()), "name": str(c.title() or ""),
                                                       "default": c.calendarIdentifier() == main, "items": []} for c in calendars}
                for key, reminder in _ids(open_ones):
                    home = lists.get(str(reminder.calendar().calendarIdentifier())) if reminder.calendar() else None
                    if home:
                        home["items"].append(_reminder(key, reminder))
                out["lists"] = list(lists.values())
                out["done"] = {str(x.calendarItemExternalIdentifier() or x.calendarItemIdentifier()) for x in finished}
        if may[EVENT]:
            calendars = list(store.calendarsForEntityType_(EVENT) or ())
            if calendars:                                  # none at all: the Mac is still loading them
                a, b = outside.span(datetime.now())
                out["events"] = _events(store.eventsMatchingPredicate_(store.predicateForEventsWithStartDate_endDate_calendars_(
                    when(a.timestamp()), when(b.timestamp()), calendars)) or (), {})
        return out
