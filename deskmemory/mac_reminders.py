"""Read the open reminders on this Mac (EventKit). macOS asks the person once. Nothing is changed there."""
from __future__ import annotations

import threading

REMINDER = 1            # EKEntityTypeReminder
NOT_ASKED, FULL = 0, 3  # EKAuthorizationStatus
WAIT = 120              # seconds for the person to answer macOS
UNSET = 1 << 40         # NSDateComponentUndefined is NSIntegerMax


def _priority(value: int) -> int:
    """Apple: 1-4 high, 5 medium, 6-9 low, 0 none. Ours: 3, 2, 1, 0."""
    return 0 if not 0 < value < 10 else 3 if value < 5 else 2 if value == 5 else 1


def _due(parts) -> tuple[str, str]:
    if parts is None or max(parts.year(), parts.month(), parts.day()) > UNSET:
        return "", ""
    timed = max(parts.hour(), parts.minute()) < UNSET
    return (f"{parts.year():04d}-{parts.month():02d}-{parts.day():02d}",
            f"{parts.hour():02d}:{parts.minute():02d}" if timed else "")


def _repeat(rules) -> tuple[str, bool]:
    """(one of diary.REPEATS, True if its real schedule is more than we can keep)"""
    if not rules:
        return "", False
    rule = rules[0]
    days = sorted(d.dayOfTheWeek() for d in rule.daysOfTheWeek() or ())
    fancy = (len(rules) > 1 or rule.recurrenceEnd() is not None or rule.setPositions() or rule.daysOfTheYear()
             or rule.weeksOfTheYear() or len(rule.daysOfTheMonth() or ()) > 1 or len(rule.monthsOfTheYear() or ()) > 1)
    if not fancy:
        kind, every = rule.frequency(), rule.interval()
        if kind == 1 and every == 1 and days == [2, 3, 4, 5, 6]:
            return "weekdays", False
        if len(days) <= (1 if kind == 1 else 0):
            name = {(0, 1): "daily", (1, 1): "weekly", (1, 2): "biweekly", (2, 1): "monthly", (3, 1): "yearly"}.get((kind, every))
            if name:
                return name, False
    return "", True


def _item(reminder) -> dict:
    due, clock = _due(reminder.dueDateComponents())
    repeat, custom = _repeat(reminder.recurrenceRules()) if due else ("", False)
    url = reminder.URL()
    return {"id": str(reminder.calendarItemIdentifier()), "title": str(reminder.title() or ""),
            "notes": str(reminder.notes() or ""), "due": due, "time": clock, "priority": _priority(reminder.priority()),
            "repeat": repeat, "custom_repeat": custom, "url": str(url.absoluteString()) if url else ""}


def _allowed(store, status) -> bool:
    if status == NOT_ASKED:
        answered, answer = threading.Event(), []

        def reply(granted, _error):
            answer.append(bool(granted))
            answered.set()
        store.requestFullAccessToRemindersWithCompletion_(reply)
        return answered.wait(WAIT) and answer[0]
    return status == FULL


def read() -> dict:
    """{"state": "ok" | "denied" | "error", "lists": [{id, name, default, items}]}"""
    import objc
    from EventKit import EKEventStore
    with objc.autorelease_pool():
        store = EKEventStore.alloc().init()
        if not _allowed(store, EKEventStore.authorizationStatusForEntityType_(REMINDER)):
            return {"state": "denied", "lists": []}
        store = EKEventStore.alloc().init()        # one made before the answer keeps seeing nothing
        calendars = list(store.calendarsForEntityType_(REMINDER) or ())
        if not calendars:                          # nil would mean every calendar
            return {"state": "ok", "lists": []}
        main = store.defaultCalendarForNewReminders()
        main = main.calendarIdentifier() if main else None
        done, found = threading.Event(), []

        def fetched(reminders):
            if reminders is not None:
                found.append(list(reminders))
            done.set()
        store.fetchRemindersMatchingPredicate_completion_(
            store.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(None, None, calendars), fetched)
        if not done.wait(60) or not found:
            return {"state": "error", "lists": []}
        lists = {str(c.calendarIdentifier()): {"id": str(c.calendarIdentifier()), "name": str(c.title() or ""),
                                               "default": c.calendarIdentifier() == main, "items": []} for c in calendars}
        for reminder in found[0]:
            calendar = reminder.calendar()
            home = lists.get(str(calendar.calendarIdentifier())) if calendar else None
            if home and str(reminder.title() or "").strip():
                home["items"].append(_item(reminder))
        return {"state": "ok", "lists": [x for x in lists.values() if x["items"]]}
