"""To-dos and calendars copied from other apps and kept up to date. Made-up content only."""
import ctypes
import sys
import time
import urllib.error
import urllib.parse
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from deskmemory import accounts, diary, mac_eventkit, memories, merge, microsoft, outside, web
from deskmemory.login import LoginError
from deskmemory.store import Store

NOW = datetime(2026, 12, 23, 10, 0)
DAY = "2026-12-23"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "a.db", bytes(range(32)), threads=True)
    yield s
    s.close()


@pytest.fixture
def new_york(monkeypatch):
    """A computer in New York."""
    def read_again():
        time.tzset() if hasattr(time, "tzset") else ctypes.CDLL("ucrtbase")._tzset()     # Windows: Python has no name for it
    monkeypatch.setenv("TZ", "EST5EDT")
    read_again()
    assert datetime(2026, 12, 24).astimezone().utcoffset() == timedelta(hours=-5)
    yield
    monkeypatch.undo()
    read_again()


def reminder(key, title="Buy milk", **kw):
    return {"id": key, "title": title, "notes": "", "due": "", "time": "", "priority": 0, "repeat": "",
            "custom_repeat": False, "url": "", **kw}


def home(*items, key="L1", name="Reminders", default=True):
    return {"id": key, "name": name, "default": default, "items": list(items)}


def todos(store, day=DAY):
    return {o["text"]: o for o in diary.loops(store, day)}


def sync(store, *lists, done=(), now=NOW):
    return outside.sync_todos(store, "apple", list(lists), done, "zh-Hans", now)


# ---- to-dos ----------------------------------------------------------------------------------------------
def test_everything_comes_in_once(store):
    lists = [home(reminder("a", notes="2 l", priority=3)),
             home(reminder("b", "Report", due=DAY, time="09:00", repeat="weekly", url="https://example.com/r"),
                  reminder("c", "Rent", due="2027-01-01", custom_repeat=True), reminder("d", "x" * 350), reminder("e", "  "),
                  key="L2", name="Work", default=False), home(key="L3", name="Empty", default=False)]
    assert sync(store, *lists) == (4, True)
    have, work = todos(store), diary.get_lists(store)[0]
    assert work["name"] == "Work" and len(diary.get_lists(store)) == 1
    assert (have["Buy milk"]["list"], have["Buy milk"]["notes"], have["Buy milk"]["priority"]) == ("", "2 l", 3)
    assert (have["Report"]["list"], have["Report"]["repeat"], have["Report"]["url"]) == (work["id"], "weekly", "https://example.com/r")
    assert "自定义规则" in have["Rent"]["notes"] and have["x" * 299 + "…"]["notes"] == "x" * 350
    assert not diary.due_now(store, NOW.timestamp())                     # Apple already said so
    before = store.get_meta("todo-generation")
    assert sync(store, *lists) == (0, False)
    assert store.get_meta("todo-generation") == before                   # nothing written, nothing sent to the phone


def test_only_what_changed_there_is_copied_again(store):
    sync(store, home(reminder("a", notes="2 l", due="2026-12-24")))
    o = todos(store)["Buy milk"]
    diary.update_loop(store, DAY, o["id"], "set", item={"notes": "the green one", "flag": True})
    assert sync(store, home(reminder("a", "Buy oat milk", notes="2 l", due="2026-12-26", time="18:00"))) == (0, True)
    new = todos(store)["Buy oat milk"]
    assert (new["id"], new["due"], new["time"], new["notes"], new["flag"]) == (o["id"], "2026-12-26", "18:00", "the green one", True)
    # moved to another list there
    sync(store, home(), home(reminder("a", "Buy oat milk", notes="2 l", due="2026-12-26", time="18:00"), key="L2", name="Shop", default=False))
    assert todos(store)["Buy oat milk"]["list"] == diary.get_lists(store)[0]["id"]


def test_finished_there_is_ticked_here_and_opened_again(store):
    sync(store, home(reminder("a"), reminder("b", "Call Dana")))
    diary.update_loop(store, DAY, todos(store)["Call Dana"]["id"], "done")
    assert sync(store, home(reminder("b", "Call Dana")), done={"a"}) == (0, True)
    assert [todos(store)[x]["status"] for x in ("Buy milk", "Call Dana")] == ["done", "done"]    # yours stays ticked
    sync(store, home(reminder("a"), reminder("b", "Call Dana")))
    assert [todos(store)[x]["status"] for x in ("Buy milk", "Call Dana")] == ["open", "done"]


def test_a_repeating_one_ticked_on_both_sides_stays_one(store):
    sync(store, home(reminder("a", "Water plants", due="2026-12-23", repeat="weekly")))
    diary.update_loop(store, DAY, todos(store)["Water plants"]["id"], "done")
    sync(store, home(reminder("a", "Water plants", due="2026-12-23", repeat="weekly")))
    sync(store, home(reminder("a", "Water plants", due="2026-12-30", repeat="weekly")))
    open_ones = [o for o in diary.loops(store, DAY) if o["status"] == "open"]
    assert [o["due"] for o in open_ones] == ["2026-12-30"]
    sync(store, home(reminder("a", "Water plants", due="2027-01-06", repeat="weekly")))
    assert [o["due"] for o in diary.loops(store, DAY) if o["status"] == "open"] == ["2027-01-06"]


def test_deleted_there_leaves_only_what_you_worked_on(store):
    sync(store, home(reminder("a"), reminder("b", "Call Dana"), reminder("c", "Stays")))
    diary.update_loop(store, DAY, todos(store)["Call Dana"]["id"], "set", item={"notes": "ask about June"})
    assert sync(store, home(reminder("c", "Stays"))) == (0, False)       # once could be the app still loading
    assert sync(store, home(reminder("c", "Stays"))) == (0, True)
    assert set(todos(store)) == {"Call Dana", "Stays"}
    # a list or an account that is gone altogether takes nothing with it
    for _ in range(3):
        sync(store)
    assert set(todos(store)) == {"Call Dana", "Stays"}


def test_deleted_here_never_comes_back(store):
    sync(store, home(reminder("a")))
    diary.update_loop(store, DAY, todos(store)["Buy milk"]["id"], "delete")
    sync(store, home(reminder("a", "Buy milk today")))
    assert not todos(store)


def test_a_new_id_for_the_same_reminder_is_not_a_second_one(store):
    sync(store, home(reminder("a", due="2026-12-24")), home(key="L2", name="Shop", default=False))
    o = todos(store)["Buy milk"]
    assert sync(store, home(), home(reminder("z", due="2026-12-24"), key="L2", name="Shop", default=False))[0] == 0
    assert [x["id"] for x in diary.loops(store, DAY)] == [o["id"]]
    assert sync(store, home(), home(key="L2", name="Shop", default=False), done={"z"}) == (0, True)


def test_more_than_a_day_holds_goes_to_the_days_before(store):
    diary.update_loop(store, DAY, "", "add", text="Mine")
    big = home(*[reminder(str(i), f"Thing {i}") for i in range(700)])
    assert sync(store, big)[0] == 700 and sync(store, big) == (0, False)
    assert [len(diary.loops(store, d)) for d in (DAY, "2026-12-22", "2026-12-21")] == [300, 300, 101]
    diary.update_loop(store, DAY, "", "add", text="Mine too")                       # today still has room
    assert [diary.loops(store, DAY)[i]["text"] for i in (0, -1)] == ["Mine", "Mine too"]


def test_a_reminder_does_not_pop_up_twice(store, monkeypatch):
    sync(store, home(reminder("a", due="2026-12-24", time="09:00"), reminder("b", "Call Dana", due="2026-12-24", time="09:00")))
    diary.update_loop(store, DAY, "", "add", text="Mine", item={"due": "2026-12-24", "time": "09:00"})
    later = todos(store)["Call Dana"]
    diary.update_loop(store, DAY, later["id"], "set", item={"time": "08:30", "early": 10})
    outside._connect(store, "apple", {"id": "x"})
    told = lambda: {o["text"] for o in due if outside.told_there(store, o)}  # noqa: E731
    monkeypatch.setattr(sys, "platform", "darwin")
    due = diary.due_now(store, datetime(2026, 12, 24, 8, 21).timestamp())
    assert [o["in_min"] for o in due] == [9] and not told()                          # a heads-up is only ours
    due = diary.due_now(store, datetime(2026, 12, 24, 9, 0, 5).timestamp())
    assert len(due) == 3 and told() == {"Buy milk"}                                  # Apple's app says that one
    monkeypatch.setattr(sys, "platform", "win32")
    assert not told()                                                                # there is no such app here
    monkeypatch.setattr(sys, "platform", "darwin")
    outside.stop(store, "apple")
    assert not told()


# ---- calendar ----------------------------------------------------------------------------------------------
def event(key="e", title="Standup", start=datetime(2026, 12, 24, 9), until=None, all_day=False, **kw):
    return outside.event("apple", key, title, start, until or start + timedelta(hours=1), all_day, **kw)


def test_events_by_day(store):
    outside.sync_events(store, "apple", [
        event(calendar="Work", color="#1a2b3c", place=" Room\n 5 ", url="https://example.com/m"), event("s", " "),
        event("late", "Night bus", datetime(2026, 12, 24, 23), datetime(2026, 12, 25, 1)),
        event("till", "Until midnight", datetime(2026, 12, 25, 20), datetime(2026, 12, 26)),
        event("trip", "Trip", datetime(2026, 12, 25), datetime(2026, 12, 27, 23, 59, 59), True, url="javascript:x"),
        event("one", "Holiday", datetime(2026, 12, 25), datetime(2026, 12, 26), True)], NOW)
    first = outside.between(store, "2026-12-24", "2026-12-24")
    assert [(e["title"], e["time"], e["end"], e["to"]) for e in first] == [
        ("Standup", "09:00", "10:00", "2026-12-24"), ("Night bus", "23:00", "01:00", "2026-12-25")]
    assert first[0] == {**first[0], "calendar": "Work", "color": "#1a2b3c", "place": "Room 5", "url": "https://example.com/m", "all_day": False}
    assert [(e["title"], e["from"], e["to"], e["url"]) for e in outside.between(store, "2026-12-26", "2026-12-26")] == [
        ("Trip", "2026-12-25", "2026-12-27", "")]
    assert [e["title"] for e in outside.between(store, "2026-12-25", "2026-12-25")] == ["Holiday", "Trip", "Night bus", "Until midnight"]
    with pytest.raises(ValueError):
        outside.between(store, "2020-01-01", "2026-12-25")


def test_the_copy_follows_the_calendar_but_keeps_old_events(store):
    old, soon = event("o", "Old", NOW - timedelta(days=300)), event()
    assert outside.sync_events(store, "apple", [old, soon], NOW) and not outside.sync_events(store, "apple", [old, soon], NOW)
    # reading only the days around today says nothing about the rest
    near = (NOW - timedelta(days=30), NOW + timedelta(days=90))
    far = event("f", "Far", NOW + timedelta(days=200))
    outside.sync_events(store, "apple", [old, soon, far], NOW)
    assert not outside.sync_events(store, "apple", [soon], NOW, near) and outside.sync_events(store, "apple", [], NOW, near)
    assert [len(outside.search(store, x)) for x in ("Old", "Far", "Standup")] == [1, 1, 0]
    outside.sync_events(store, "apple", [old, soon], NOW)
    later = NOW + timedelta(days=200)
    assert outside.sync_events(store, "apple", [event(title="Moved", start=datetime(2026, 12, 25, 9))], later)
    assert [e["title"] for e in outside.between(store, "2026-12-20", "2026-12-31")] == ["Moved"]
    assert outside.between(store, "2026-02-26", "2026-02-26")[0]["title"] == "Old"


def test_searching_events(store):
    outside.sync_events(store, "apple", [event("a", "Dentist 100%"), event("b", "Dentist", NOW - timedelta(days=9)), event("c", "牙医", place="人民路")], NOW)
    assert [e["title"] for e in outside.search(store, "dentist", now=NOW.timestamp())] == ["Dentist 100%", "Dentist"]
    assert [len(outside.search(store, x)) for x in ("0%", "人民", "%", "  ", "nothing")] == [1, 1, 1, 0, 0]


# ---- connecting, updating, taking back -------------------------------------------------------------------------
@pytest.fixture
def apple(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    box = NS(found={"state": "ok", "denied": [], "done": set(), "lists": [home(reminder("a")), home(reminder("b", "Report"), key="L2", name="Work", default=False)],
                    "events": [event(start=datetime.now()), event(start=datetime.now() + timedelta(days=7))]}, asked=[])

    def read(ask, since):
        box.asked.append((ask, since))
        if isinstance(box.found, Exception):
            raise box.found
        return box.found
    monkeypatch.setattr(mac_eventkit, "read", read)
    return box


def test_connect_update_undo(store, tmp_path, apple):
    today = datetime.now().strftime("%Y-%m-%d")
    assert outside.refresh(store, tmp_path, "apple") == {"state": "off", "changed": False} and not apple.asked
    assert outside.refresh(store, tmp_path, "apple", connect="ab")["todos"] == 2
    s = outside.summary(store)["apple"]
    assert (s["todos"], s["events"], s["state"]) == (2, 1, "ok")
    assert apple.asked[0][0] is True
    outside.refresh(store, tmp_path, "apple")
    assert apple.asked[1][0] is False and time.time() - apple.asked[1][1] == pytest.approx(outside.DONE_BACK, abs=60)
    diary.update_loop(store, today, todos(store, today)["Buy milk"]["id"], "set", item={"flag": True})
    assert outside.undo(store, "apple") == {"kept": 1}
    assert set(todos(store, today)) == {"Buy milk"} and not outside.summary(store) and not diary.get_lists(store)
    assert not store.conn.execute("SELECT * FROM outside_events").fetchall()
    outside.refresh(store, tmp_path, "apple", connect="cd")
    assert sorted(o["text"] for o in diary.loops(store, today)) == ["Buy milk", "Report"]        # not twice


def test_trouble_changes_nothing(store, tmp_path, apple):
    good = apple.found
    apple.found = {"state": "denied", "denied": ["reminders", "calendar"]}
    assert outside.refresh(store, tmp_path, "apple", connect="ab")["state"] == "denied" and not outside.summary(store)
    apple.found = {**good, "denied": ["reminders"], "lists": None}
    assert outside.refresh(store, tmp_path, "apple", connect="ab") == {"state": "ok", "denied": ["reminders"], "todos": 0, "changed": True}
    for apple.found, state in ((RuntimeError("x"), "ok"), ({"state": "denied"}, "denied"), ({"state": "ask"}, "ask"), (good, "ok")):
        outside.refresh(store, tmp_path, "apple")
        s = outside.summary(store)["apple"]
        assert (s["state"], s["events"]) == (state, 1)
    outside.stop(store, "apple")
    assert outside.refresh(store, tmp_path, "apple")["state"] == "off" and len(outside.search(store, "standup")) == 2


def test_deleting_everything_takes_the_imports_and_the_connection(store, tmp_path, apple):
    outside.refresh(store, tmp_path, "apple", connect="ab")
    memories.add_many(store, [{"text": "Has a cat"}], "manual")
    store.delete_everything()
    assert not outside.summary(store) and not memories.rows(store)
    assert [store.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("outside_events", "outside_todos")] == [0, 0]


def test_the_same_reminders_from_two_computers_are_kept_once(tmp_path):
    a, b = (tmp_path / n for n in "ab")
    a.mkdir(), b.mkdir()
    dst, src = Store(a / "screenmemory.db", bytes(32)), Store(b / "screenmemory.db", bytes(32))
    work = home(reminder("a", "Report"), key="L2", name="Work", default=False)
    sync(dst, work)
    made = []
    outside.sync_todos(src, "apple", [home(reminder("b", "Only there"), key="L1"), work], now=NOW - timedelta(days=3), made=made)
    outside._connect(src, "apple", {"id": "x", "lists": made})
    outside.sync_events(src, "apple", [event()], NOW)
    merge.merge(src, b, dst, a)
    assert sorted(o["text"] for d in diary._days_with_loops(dst) for o in diary.loops(dst, d)) == ["Only there", "Report"]
    assert len(diary.get_lists(dst)) == 1 and list(outside.summary(dst)) == ["apple"]
    assert len(outside.between(dst, "2026-12-24", "2026-12-24")) == 1
    assert sync(dst, home(reminder("b", "Only there")), work)[0] == 0
    dst.close(), src.close()


# ---- the same thing from two sources ------------------------------------------------------------------
@pytest.fixture
def both(store, tmp_path, apple):
    """A Mac that is connected, with "Buy milk" (a) and "Report" (b) in Reminders."""
    outside.refresh(store, tmp_path, "apple", connect="ab")
    return store


def phone(store, *lists, n=1, key="p" * 32, **found):
    return outside.receive(store, {"id": key, "n": n, "off": False, "lists": list(lists) or None, "events": None, **found}, "zh-Hans")


def test_a_mac_and_an_iphone_make_one_to_do(both, tmp_path, apple):
    today = datetime.now().strftime("%Y-%m-%d")
    assert phone(both, home(reminder("a"), reminder("x", "Only on the phone"), key="P1"))["todos"] == 1
    have = todos(both, today)
    assert sorted(have) == ["Buy milk", "Only on the phone", "Report"] and outside.summary(both)["iphone"]["todos"] == 2
    # changed on the Mac, then here. What the phone still remembers doesn't bring the old words back
    apple.found["lists"][0]["items"][0] = reminder("a", "Buy oat milk", notes="2 l")
    outside.refresh(both, tmp_path, "apple")
    diary.update_loop(both, today, have["Buy milk"]["id"], "set", item={"notes": "the green one"})
    phone(both, home(reminder("a"), key="P1"), n=2)
    phone(both, home(reminder("a", "Buy oat milk", notes="2 l"), key="P1"), n=3)
    o = todos(both, today)["Buy oat milk"]
    assert (o["id"], o["notes"]) == (have["Buy milk"]["id"], "the green one")
    # changed again, and the phone is the first to say so
    phone(both, home(reminder("a", "Buy oat milk", notes="3 l"), key="P1"), n=4)
    assert todos(both, today)["Buy oat milk"]["notes"] == "3 l"
    # finished on either side
    phone(both, home(key="P1"), n=5, done={"a"})
    assert todos(both, today)["Buy oat milk"]["status"] == "done"


def test_deleted_only_when_nobody_has_it_any_more(both, tmp_path, apple):
    today = datetime.now().strftime("%Y-%m-%d")
    phone(both, home(reminder("a"), key="P1"))
    apple.found["lists"][0]["items"][0] = reminder("a", "Buy oat milk")
    outside.refresh(both, tmp_path, "apple")                                  # still "not touched by you" for both
    for n in (2, 3):
        phone(both, home(key="P1"), n=n)
        assert outside.for_phone(both)["again"] is (n == 2)
    assert "Buy oat milk" in todos(both, today)
    del apple.found["lists"][0]["items"][0]
    for _ in range(2):
        outside.refresh(both, tmp_path, "apple")
    assert set(todos(both, today)) == {"Report"}
    phone(both, home(reminder("b", "Report"), key="P1"), n=4)
    diary.update_loop(both, today, todos(both, today)["Report"]["id"], "delete")
    phone(both, home(reminder("b", "Report"), key="P1"), n=5)
    assert not todos(both, today)                                             # deleted here stays deleted


def test_undo_leaves_what_the_other_one_brought_in(both, tmp_path):
    today = datetime.now().strftime("%Y-%m-%d")
    phone(both, home(reminder("a"), reminder("x", "Only on the phone"), key="P1"))
    assert outside.undo(both, "iphone") == {"kept": 0} and set(todos(both, today)) == {"Buy milk", "Report"}
    phone(both, home(reminder("a"), reminder("x", "Only on the phone"), key="P1"), key="q" * 32)
    assert outside.undo(both, "apple") == {"kept": 0} and set(todos(both, today)) == {"Buy milk", "Only on the phone"}


def test_the_same_words_and_date_from_another_app_are_one(store, monkeypatch):
    outside.sync_todos(store, "microsoft", [home(reminder("m1", "Pay rent", due="2027-01-01", notes="by card"), reminder("m2", "Call"))], now=NOW)
    new, _ = outside.sync_todos(store, "iphone", [home(
        reminder("p1", "Pay rent", due="2027-01-01"), reminder("p2", "Pay rent", due="2027-02-01"), reminder("p3", "Call"), reminder("p4", "Call"))], now=NOW)
    rows = [(o["text"], o["due"], o["notes"]) for o in diary.loops(store, DAY)]
    assert new == 2 and sorted(rows) == [("Call", "", ""), ("Call", "", ""), ("Pay rent", "2027-01-01", "by card"), ("Pay rent", "2027-02-01", "")]


def test_one_copy_of_an_event_on_both(both, tmp_path, apple):
    def there(key, title, hour, cal="P", source="iphone"):
        start = datetime.now().replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return outside.event(source, f"{key}/{cal}", title, start, start + timedelta(hours=1), False)
    day = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    titles = lambda: [(e["title"], e["time"]) for e in outside.between(both, day, day)]
    apple.found["events"] = [there("e", "Standup", 9, "M", "apple")]
    outside.refresh(both, tmp_path, "apple")
    phone(both, events=[there("e", "Standup", 8), there("f", "Yoga", 19)])        # not opened since it moved to 9
    assert titles() == [("Standup", "09:00"), ("Yoga", "19:00")]
    outside.sync_events(both, "microsoft", [there("ms", "Yoga", 19, source="microsoft")], datetime.now())
    assert titles() == [("Standup", "09:00"), ("Yoga", "19:00")] and len(outside.search(both, "yoga")) == 1
    outside.stop(both, "apple")                                                   # the phone goes on alone
    phone(both, n=2, events=[there("e", "Standup", 10), there("f", "Yoga", 19)])
    assert titles() == [("Standup", "10:00"), ("Yoga", "19:00")]
    outside.refresh(both, tmp_path, "apple", connect="cd")
    assert titles() == [("Standup", "09:00"), ("Yoga", "19:00")]


def test_what_was_stopped_here_stays_away(store):
    lists = home(reminder("a"))
    assert outside.for_phone(store) == {"id": "", "ask": "", "on": False, "n": 0, "again": False}
    outside.ask_phone(store)
    assert outside.for_phone(store)["ask"]
    assert phone(store, lists)["changed"] and outside.for_phone(store) == {"id": "p" * 32, "ask": "", "on": True, "n": 1, "again": False}
    assert phone(store, home(reminder("a", "Late")))["changed"] is False          # n = 1 again: that was the same file
    for away in (lambda: outside.stop(store, "iphone"), lambda: outside.undo(store, "iphone"), store.delete_everything):
        away()
        assert phone(store, lists, n=9)["state"] == "off" and not outside.summary(store)
        assert outside.for_phone(store)["on"] is False
        key = outside.new_id() * 2                                                # tapped again on the phone
        assert phone(store, lists, key=key)["state"] == "ok"
        assert phone(store, key=key, n=2, off=True)["state"] == "off" and not outside.summary(store)      # stopped there
        assert phone(store, lists, key="p" * 32)["state"] == "ok"
    assert len(diary.loops(store, datetime.now().strftime("%Y-%m-%d"))) == 1


def test_a_mac_and_a_pc_joining_have_one_of_each(tmp_path):
    a, b = (tmp_path / n for n in "ab")
    a.mkdir(), b.mkdir()
    dst, src = Store(a / "screenmemory.db", bytes(32)), Store(b / "screenmemory.db", bytes(32))
    outside.sync_todos(dst, "iphone", [home(reminder("a", "Report"), reminder("c", "Yours"))], now=NOW)
    sync(src, home(reminder("a", "Report"), reminder("b", "Only there"), reminder("c", "Yours")), now=NOW - timedelta(days=3))
    diary.update_loop(src, "2026-12-20", todos(src, "2026-12-20")["Yours"]["id"], "set", item={"notes": "changed there"})
    merge.merge(src, b, dst, a)
    assert sorted(o["text"] for d in diary._days_with_loops(dst) for o in diary.loops(dst, d)) == ["Only there", "Report", "Yours", "Yours"]
    assert sync(dst, home(reminder("a", "Report"), reminder("b", "Only there"), reminder("c", "Yours")))[0] == 0
    dst.close(), src.close()


def wait(api):
    for _ in range(200):
        s = api.import_data({"action": "sources"})
        if not s["job"].get("running"):
            return s
        time.sleep(.01)
    raise AssertionError


def test_the_page(store, tmp_path, apple, monkeypatch):
    api = web.Api(store, tmp_path)
    assert api.import_data({"action": "sources"}) == {"offer": ["apple"], "connected": {}, "job": {}, "scan": False}
    with pytest.raises(ValueError):                                                      # nobody has tried it with a real account
        api.import_data({"action": "connect", "source": "todoist"})
    monkeypatch.setattr(outside, "UNTRIED", ("dida", "ticktick"))
    assert api.import_data({"action": "sources"})["offer"] == ["apple", "todoist"]
    monkeypatch.setattr("deskmemory.phone_sync.APP_STORE_ID", "1234567890")
    assert api.import_data({"action": "sources"})["scan"]
    api.import_data({"action": "connect", "source": "apple"})
    s = wait(api)
    assert (s["job"]["state"], s["job"]["new"], s["connected"]["apple"]["todos"]) == ("ok", 2, 2)
    today = datetime.now().strftime("%Y-%m-%d")
    assert len(api.events(today, today)["events"]) == 1 and len(api.events("", "", "stand")["events"]) == 2
    assert api.import_data({"action": "refresh"}) == {"changed": False} and len(apple.asked) == 1        # just read
    apple.found = {**apple.found, "events": []}
    monkeypatch.setattr(outside, "FRESH", {"apple": (0, 600)})
    assert api.refresh_outside(background=True) is False and api.import_data({"action": "refresh"}) == {"changed": True}
    assert api.import_data({"action": "undo", "source": "apple"})["connected"] == {}
    for bad in ({"action": "everything"}, {"action": "connect", "source": "microsoft"}, {"action": "stop", "source": "x"}, {"action": "undo"}):
        with pytest.raises(ValueError):
            api.import_data(bad)


# ---- Microsoft ----------------------------------------------------------------------------------------------------
def test_microsoft_due_days(new_york):
    utc = lambda x: {"dateTime": x + ".0000000", "timeZone": "UTC"}  # noqa: E731
    assert [microsoft._due_day(utc(x)) for x in (
        "2026-12-24T05:00:00",        # set in New York, where we are
        "2026-12-23T16:00:00",        # set in Shanghai
        "2026-12-23T22:00:00",        # set in Helsinki
        "2026-12-24T08:00:00",        # set in California
        "2026-12-24T00:00:00")] == ["2026-12-24"] * 5
    assert microsoft._due_day(None) == ""


@pytest.mark.parametrize("pattern, until, expected", [
    ({"type": "daily", "interval": 1}, "noEnd", ("daily", False)),
    ({"type": "weekly", "interval": 1, "daysOfWeek": ["monday", "tuesday", "wednesday", "thursday", "friday"]}, "noEnd", ("weekdays", False)),
    ({"type": "weekly", "interval": 2, "daysOfWeek": ["monday"]}, "noEnd", ("biweekly", False)),
    ({"type": "weekly", "interval": 1, "daysOfWeek": ["monday", "friday"]}, "noEnd", ("", True)),
    ({"type": "absoluteYearly", "interval": 1}, "noEnd", ("yearly", False)), ({"type": "relativeMonthly", "interval": 1}, "noEnd", ("", True)),
    ({"type": "daily", "interval": 1}, "numbered", ("", True))])
def test_microsoft_repeats(pattern, until, expected):
    assert microsoft._repeat({"pattern": pattern, "range": {"type": until}}) == expected and microsoft._repeat(None) == ("", False)


def graph(monkeypatch, pages):
    calls = []

    def get(url, token):
        assert token == "access"
        path = urllib.parse.unquote(url.removeprefix(microsoft.GRAPH))
        calls.append(path)
        found = next((v for k, v in pages.items() if path.startswith(k)), 404)
        if isinstance(found, int):
            raise urllib.error.HTTPError(url, found, "", {}, None)
        return found
    monkeypatch.setattr(accounts, "ask", get)
    monkeypatch.setattr(microsoft, "_access", lambda data_dir, conn: "access")
    return calls


def test_reading_microsoft(monkeypatch, tmp_path, new_york):
    utc = lambda x: {"dateTime": x + ".0000000", "timeZone": "UTC"}  # noqa: E731
    pages = {"/me/todo/lists/L=/tasks?": {"value": [
                 {"id": "t1", "title": "Quote", "importance": "high", "dueDateTime": utc("2026-12-24T05:00:00"), "isReminderOn": True,
                  "reminderDateTime": utc("2026-12-24T14:30:00"), "body": {"contentType": "html", "content": "<p>Ask &amp; send</p>"}},
                 {"id": "t2", "title": "Plain", "importance": "normal", "body": {"contentType": "text", "content": "a < b"}}]},
             "/me/todo/lists/L=/tasks/old": {"id": "old", "status": "completed"},
             "/me/todo/lists/L=/tasks/left out": {"id": "left out", "title": "Still open", "status": "notStarted"},
             "/me/todo/lists/L=/tasks/gone": 404,
             "/me/todo/lists": {"value": [{"id": "L=", "displayName": "Tasks", "wellknownListName": "defaultList"},
                                          {"id": "F", "displayName": "Flagged", "wellknownListName": "flaggedEmails"}]},
             "/me/calendars/C/calendarView": {"value": [
                 {"id": "e1", "seriesMasterId": "s", "subject": "Standup", "start": utc("2026-12-24T14:00:00"), "end": utc("2026-12-24T14:30:00"),
                  "location": {"displayName": "Room 5"}, "webLink": "https://outlook.live.com/x"},
                 {"id": "e2", "subject": "Holiday", "isAllDay": True, "start": utc("2026-12-25T00:00:00"), "end": utc("2026-12-26T00:00:00")},
                 {"id": "e3", "subject": "Off", "isCancelled": True, "start": utc("2026-12-25T00:00:00"), "end": utc("2026-12-26T00:00:00")}],
                 "@odata.nextLink": microsoft.GRAPH + "/page2"},
             "/page2": {"value": [{"id": "e4", "subject": "No", "responseStatus": {"response": "declined"}}]},
             "/me/calendars": {"value": [{"id": "C", "name": "Calendar", "hexColor": "#0078d4"}]}}
    calls = graph(monkeypatch, pages)
    questions = lambda: [x for x in calls if "/calendarView?" in x]  # noqa: E731
    r = microsoft.read(tmp_path, "ab", {"old": "L=", "gone": "L=", "left out": "L=", "t1": "L=", "far": "other list"})
    assert len(questions()) == 7 and all("$select=" + microsoft.EVENT + "&" in x for x in questions())
    a, b = r["window"]
    assert f"startDateTime={microsoft._utc(a)}&" in questions()[0] and f"endDateTime={microsoft._utc(b)}&" in questions()[-1]
    assert (r["state"], r["denied"], r["done"], len(r["lists"])) == ("ok", [], {"old"}, 1)
    a, b, c = r["lists"][0]["items"]
    assert c["id"] == "left out" and (a["due"], a["time"], a["priority"], a["notes"]) == ("2026-12-24", "09:30", 3, "Ask & send") and (b["due"], b["notes"]) == ("", "a < b")
    assert [(e["title"], e["item"], e["day"], e["last_day"], e["color"]) for e in r["events"]] == [
        ("Standup", "s", "", "", "#0078d4"), ("Holiday", "e2", "2026-12-25", "2026-12-25", "#0078d4")]
    assert datetime.fromtimestamp(r["events"][0]["start"]).strftime("%H:%M") == "09:00"
    assert "/me/todo/lists/L=/tasks?$filter=status ne 'completed'" in calls and not any("far" in x or "/F/" in x for x in calls)
    calls.clear()
    r = microsoft.read(tmp_path, "ab", {}, full=False)                                # most updates: only the days around today
    assert len(questions()) == 1 and (r["window"][1] - r["window"][0]).days == 120 and len(r["events"]) == 2


def test_all_of_the_calendar_is_read_once_a_day(store, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(microsoft, "read", lambda data_dir, conn, waiting, full, since: (asked.append(full), {"state": "ok", "events": []})[1])
    outside.refresh(store, tmp_path, "microsoft", connect="ab")
    outside.refresh(store, tmp_path, "microsoft")
    conn = outside.connections(store)["microsoft"]
    outside._connect(store, "microsoft", {**conn, "full": conn["full"] - 86400})
    outside.refresh(store, tmp_path, "microsoft"), outside.refresh(store, tmp_path, "microsoft")
    assert asked == [True, False, True, False]


def test_answers_come_compressed_and_a_busy_server_is_asked_again(monkeypatch):
    import gzip
    import io
    seen = []

    def urlopen(request, timeout):
        seen.append(request.get_header("Accept-encoding"))
        if len(seen) == 1:
            raise urllib.error.HTTPError(request.full_url, 503, "", {"Retry-After": "0"}, None)
        packed = len(seen) == 2
        answer = io.BytesIO(gzip.compress(b'{"value": [1]}') if packed else b'{"value": [2]}')
        answer.headers = {"Content-Encoding": "gzip"} if packed else {}
        return answer
    monkeypatch.setattr(accounts.urllib.request, "urlopen", urlopen)
    assert [microsoft._get(microsoft.GRAPH + "/me", "t")["value"] for _ in range(2)] == [[1], [2]] and seen == ["gzip"] * 3


@pytest.mark.parametrize("todo, calendar, state, denied", [
    (403, 403, "denied", ["reminders", "calendar"]), (401, 401, "denied", ["reminders", "calendar"]), (403, None, "ok", ["reminders"]),
    (None, 401, "ok", ["calendar"]), (None, 404, "ok", ["calendar"]),        # an account without Outlook: its to-dos still come
    (500, None, "ok", []), (None, 503, "ok", []), (500, 403, "error", None), (None, {"value": []}, "ok", [])])
def test_microsoft_says_no(monkeypatch, tmp_path, todo, calendar, state, denied):
    graph(monkeypatch, {"/me/todo/lists": todo or {"value": []}, "/me/calendars/C": {"value": []},
                        "/me/calendars": calendar or {"value": [{"id": "C"}]}})
    r = microsoft.read(tmp_path, "ab", {})
    assert (r["state"], r.get("denied")) == (state, denied)
    if state == "ok":
        assert (r["lists"] is None, r["events"] is None) == (bool(todo), bool(calendar))


def test_a_list_or_calendar_that_does_not_open_is_left_out(monkeypatch, tmp_path):
    utc = lambda x: {"dateTime": x, "timeZone": "UTC"}  # noqa: E731
    pages = {"/me/todo/lists/mine/tasks?": {"value": [{"id": "t", "title": "Quote"}]}, "/me/todo/lists/shared/tasks?": 404,
             "/me/todo/lists": {"value": [{"id": "shared", "displayName": "Theirs"}, {"id": "mine", "displayName": "Tasks"}]},
             "/me/calendars/mine/calendarView": {"value": [{"id": "e", "subject": "Lunch", "start": utc("2026-12-24T14:00:00"), "end": utc("2026-12-24T15:00:00")}]},
             "/me/calendars/shared/calendarView": 403, "/me/calendars": {"value": [{"id": "shared"}, {"id": "mine", "name": "Calendar"}]}}
    calls = graph(monkeypatch, pages)
    r = microsoft.read(tmp_path, "ab", {"far": "shared"})
    assert (r["state"], r["denied"], [x["id"] for x in r["lists"]], [e["title"] for e in r["events"]]) == ("ok", [], ["mine"], ["Lunch"])
    assert "/me/calendars?$select=id,name,hexColor" in calls and not any("far" in x for x in calls)
    pages["/me/calendars/mine/calendarView"] = pages["/me/todo/lists/mine/tasks?"] = 403                 # none of them opens
    assert microsoft.read(tmp_path, "ab", {}) == {"state": "denied", "denied": ["reminders", "calendar"]}


def test_microsoft_token_belongs_to_one_connection(monkeypatch, tmp_path):
    answers = [{"access_token": "a", "refresh_token": "second"}, {"access_token": "b"}]
    sent = []
    monkeypatch.setattr(microsoft, "_json", lambda url, data: (sent.append(data), answers.pop(0))[1])
    microsoft.KEPT.save(tmp_path, "ab", {"token": "first"})
    assert [microsoft._access(tmp_path, "ab"), microsoft._access(tmp_path, "ab")] == ["a", "b"]
    assert [x["refresh_token"] for x in sent] == ["first", "second"]
    assert microsoft.read(tmp_path, "cd", {}) == {"state": "signin"}

    def refused(url, data):
        raise LoginError('login.microsoftonline.com said 400: {"error":"invalid_grant"}', status=400)
    monkeypatch.setattr(microsoft, "_json", refused)
    assert microsoft.read(tmp_path, "ab", {}) == {"state": "signin"}
    microsoft.forget(tmp_path, "cd")                                                  # not that connection's
    assert microsoft.KEPT.load(tmp_path, "ab")
    microsoft.forget(tmp_path, "ab")
    assert microsoft.read(tmp_path, "ab", {}) == {"state": "signin"} and not list(tmp_path.glob("*microsoft*"))


def test_disconnecting_while_reading_leaves_no_token(store, monkeypatch, tmp_path):
    outside._connect(store, "microsoft", {"id": "ab"})

    def read(data_dir, conn, waiting, full, since):
        outside.stop(store, "microsoft")                                              # the person disconnects meanwhile
        microsoft.forget(tmp_path)
        microsoft.KEPT.save(tmp_path, conn, {"token": "a newer one"})
        return {"state": "ok", "lists": [], "events": [event()]}
    monkeypatch.setattr(microsoft, "read", read)
    assert outside.refresh(store, tmp_path, "microsoft") == {"state": "off", "changed": False}
    assert not list(tmp_path.glob("*microsoft*")) and not outside.search(store, "standup")


def test_microsoft_token_only_goes_to_microsoft():
    with pytest.raises(ValueError):
        microsoft._get("https://graph.microsoft.com.example.com/v1.0/me", "secret")


def test_signing_in_to_microsoft(monkeypatch, tmp_path):
    from urllib.parse import parse_qs, urlparse
    from urllib.request import urlopen
    monkeypatch.setattr(microsoft, "CLIENT_ID", "app-id")
    seen = {}

    def browser(url):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        seen.update(q)
        assert "client_secret" not in q and q["redirect_uri"].startswith("http://localhost:")
        urlopen(q["redirect_uri"].replace("localhost", "127.0.0.1") + "/?" + urllib.parse.urlencode({"code": "xyz", "state": q["state"]})).read()
    monkeypatch.setattr(microsoft, "_json", lambda url, data: (seen.update(sent=data), {"access_token": "a", "refresh_token": "long"})[1])
    microsoft.sign_in(tmp_path, "ab", browser)
    assert seen["sent"]["code"] == "xyz" and seen["sent"]["redirect_uri"] == seen["redirect_uri"] and "client_secret" not in seen["sent"]
    assert microsoft.KEPT.load(tmp_path, "ab")["token"] == "long"
    api_scopes = set(seen["scope"].split())
    assert api_scopes == {"offline_access", "Tasks.Read", "Calendars.Read"}                  # nothing that can write
