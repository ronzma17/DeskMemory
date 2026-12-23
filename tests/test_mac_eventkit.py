"""Reading Apple's reminders and calendar (mac_eventkit.py). Made-up content only."""
import contextlib
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import pytest

from deskmemory import mac_eventkit

NOW = datetime(2026, 12, 23, 10, 0)


def rule(frequency, interval=1, days=(), **kw):
    value = {"recurrenceEnd": None, "setPositions": None, "daysOfTheYear": None, "weeksOfTheYear": None,
             "daysOfTheMonth": None, "monthsOfTheYear": None, "frequency": frequency, "interval": interval,
             "daysOfTheWeek": [NS(dayOfTheWeek=lambda d=d: d) for d in days], **kw}
    return obj(**value)


def obj(**kw):
    return NS(**{k: (lambda v=v: v) for k, v in kw.items()})


@pytest.mark.parametrize("rules, expected", [
    ([], ("", False)), ([rule(0)], ("daily", False)), ([rule(1, days=[2, 3, 4, 5, 6])], ("weekdays", False)),
    ([rule(1, days=[3])], ("weekly", False)), ([rule(1, 2)], ("biweekly", False)), ([rule(2)], ("monthly", False)),
    ([rule(3)], ("yearly", False)), ([rule(0, 3)], ("", True)), ([rule(1, days=[2, 4])], ("", True)),
    ([rule(2, days=[2])], ("", True)), ([rule(0, recurrenceEnd=1)], ("", True))])
def test_apple_repeats(rules, expected):
    assert mac_eventkit._repeat(rules) == expected


def test_apple_dates_and_priorities():
    unset = 2 ** 63 - 1

    def parts(h, m, zone=None, moment=None):
        return obj(year=2026, month=12, day=5, hour=h, minute=m, timeZone=zone, date=moment)
    assert mac_eventkit._due(parts(9, 5)) == ("2026-12-05", "09:05")                     # the same clock time everywhere
    assert mac_eventkit._due(parts(unset, unset)) == ("2026-12-05", "")
    assert mac_eventkit._due(None) == ("", "")
    here = obj(timeIntervalSince1970=datetime(2026, 12, 4, 20, 5).timestamp())           # set while travelling
    assert mac_eventkit._due(parts(9, 5, "Asia/Shanghai", here)) == ("2026-12-04", "20:05")
    assert mac_eventkit._due(parts(unset, unset, "Asia/Shanghai", here)) == ("2026-12-05", "")      # a day stays that day
    assert mac_eventkit._due(parts(9, 5, "Asia/Shanghai")) == ("2026-12-05", "09:05")
    assert [mac_eventkit._priority(n) for n in (0, 1, 5, 9)] == [0, 3, 2, 1]


def fake_eventkit(monkeypatch, status, reminders=(), finished=(), events=()):
    """EventKit as mac_eventkit uses it, without a Mac."""
    asked = []

    class Store:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

        @staticmethod
        def authorizationStatusForEntityType_(kind):
            return status[kind]

        def requestFullAccessToRemindersWithCompletion_(self, reply):
            asked.append("reminders"), reply(True, None)

        def requestFullAccessToEventsWithCompletion_(self, reply):
            asked.append("calendar"), reply(False, None)

        def calendarsForEntityType_(self, kind):
            return [LIST, EMPTY] if kind == mac_eventkit.REMINDER else [LIST]

        def defaultCalendarForNewReminders(self):
            return LIST

        def predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(self, a, b, calendars):
            return "open"

        def predicateForCompletedRemindersWithCompletionDateStarting_ending_calendars_(self, a, b, calendars):
            return "finished"

        def fetchRemindersMatchingPredicate_completion_(self, which, reply):
            reply(list(reminders if which == "open" else finished))

        def predicateForEventsWithStartDate_endDate_calendars_(self, a, b, calendars):
            assert (b - a) / 86400 < 4 * 365                       # EventKit looks at four years at most
            return None

        def eventsMatchingPredicate_(self, _predicate):
            return list(events)
    monkeypatch.setitem(sys.modules, "objc", NS(autorelease_pool=contextlib.nullcontext))
    monkeypatch.setitem(sys.modules, "EventKit", NS(EKEventStore=Store))
    monkeypatch.setitem(sys.modules, "Foundation", NS(NSDate=NS(dateWithTimeIntervalSince1970_=lambda ts: ts)))
    monkeypatch.setitem(sys.modules, "AppKit", None)
    return asked


LIST, EMPTY = obj(calendarIdentifier="L", title="Reminders"), obj(calendarIdentifier="E", title="Empty")


def ek(local, server, title, **kw):
    return obj(**{"calendarItemIdentifier": local, "calendarItemExternalIdentifier": server, "title": title, "calendar": LIST,
                  "notes": None, "URL": None, "dueDateComponents": None, "recurrenceRules": None, "priority": 0, "status": 0,
                  "hasAttendees": False, "attendees": None, "isAllDay": False, "location": None,
                  "startDate": obj(timeIntervalSince1970=NOW.timestamp()), "endDate": obj(timeIntervalSince1970=NOW.timestamp() + 3600), **kw})


def test_reading_a_mac(monkeypatch):
    me = [obj(isCurrentUser=True, participantStatus=3)]
    asked = fake_eventkit(monkeypatch, {0: 3, 1: 3}, [ek("2", "s", "Copy"), ek("1", "s", "First"), ek("3", None, "Local")], [ek("9", "f", "Old")],
                          [ek("1", "m", "Standup"), ek("2", "n", "Off", status=3), ek("3", "o", "No thanks", hasAttendees=True, attendees=me)])
    r = mac_eventkit.read(ask=False, since=0)
    assert not asked and (r["state"], r["denied"], r["done"]) == ("ok", [], {"f"})
    assert [(x["id"], x["default"], [(i["id"], i["title"]) for i in x["items"]]) for x in r["lists"]] == [
        ("L", True, [("s", "First"), ("s/2", "Copy"), ("3", "Local")]), ("E", False, [])]
    assert [(e["title"], e["item"], e["calendar"]) for e in r["events"]] == [("Standup", "m/L", "Reminders")]


def test_calendars_that_are_still_loading_do_not_empty_our_copy(monkeypatch):
    fake_eventkit(monkeypatch, {0: 3, 1: 3}, events=[ek("1", "m", "Standup")])
    monkeypatch.setattr(sys.modules["EventKit"].EKEventStore, "calendarsForEntityType_", lambda self, kind: None)
    r = mac_eventkit.read(ask=False, since=0)
    assert (r["state"], r["lists"], r["events"]) == ("ok", [], None)


def test_a_mac_asks_only_when_you_clicked(monkeypatch):
    asked = fake_eventkit(monkeypatch, {0: 0, 1: 0}, [ek("1", "a", "One")])
    assert mac_eventkit.read(ask=False, since=0) == {"state": "ask", "denied": ["reminders", "calendar"]} and not asked
    r = mac_eventkit.read(ask=True, since=0)
    assert asked == ["reminders", "calendar"] and r["denied"] == ["calendar"] and r["events"] is None and len(r["lists"]) == 2


def test_a_mac_that_said_no(monkeypatch):
    asked = fake_eventkit(monkeypatch, {0: 2, 1: 0})
    assert mac_eventkit.read(ask=False, since=0)["state"] == "denied" and not asked


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple's own EventKit")
def test_apple_still_calls_it_that():
    """The names and numbers we use, on a real Mac. Nobody is asked for permission."""
    import EventKit
    from Foundation import NSCalendar, NSCalendarIdentifierGregorian, NSDateComponents, NSTimeZone
    parts = NSDateComponents.alloc().init()
    parts.setCalendar_(NSCalendar.calendarWithIdentifier_(NSCalendarIdentifierGregorian))
    parts.setTimeZone_(NSTimeZone.timeZoneWithName_("Asia/Shanghai"))
    assert mac_eventkit._due(parts) == ("", "")
    parts.setYear_(2026), parts.setMonth_(12), parts.setDay_(5)
    assert mac_eventkit._due(parts) == ("2026-12-05", "")
    parts.setHour_(9), parts.setMinute_(5)
    here = datetime(2026, 12, 5, 9, 5, tzinfo=timezone(timedelta(hours=8))).astimezone()
    assert mac_eventkit._due(parts) == (f"{here:%Y-%m-%d}", f"{here:%H:%M}")
    assert (EventKit.EKEntityTypeEvent, EventKit.EKEntityTypeReminder) == (mac_eventkit.EVENT, mac_eventkit.REMINDER)
    assert (EventKit.EKAuthorizationStatusNotDetermined, EventKit.EKAuthorizationStatusFullAccess) == (mac_eventkit.NOT_ASKED, mac_eventkit.FULL)
    assert (EventKit.EKEventStatusCanceled, EventKit.EKParticipantStatusDeclined) == (mac_eventkit.CANCELED, mac_eventkit.DECLINED)
    assert [EventKit.EKRecurrenceFrequencyDaily, EventKit.EKRecurrenceFrequencyWeekly, EventKit.EKRecurrenceFrequencyMonthly,
            EventKit.EKRecurrenceFrequencyYearly] == [0, 1, 2, 3]
    store = EventKit.EKEventStore.alloc().init()
    for name in ("requestFullAccessToRemindersWithCompletion_", "requestFullAccessToEventsWithCompletion_", "calendarsForEntityType_",
                 "defaultCalendarForNewReminders", "fetchRemindersMatchingPredicate_completion_", "eventsMatchingPredicate_",
                 "predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_", "predicateForEventsWithStartDate_endDate_calendars_",
                 "predicateForCompletedRemindersWithCompletionDateStarting_ending_calendars_"):
        assert hasattr(store, name), name
    assert mac_eventkit.read(ask=False, since=0)["state"] in ("ask", "denied", "ok")
