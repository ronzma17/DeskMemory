"""Bringing in what you already have: another AI's memories and Apple's reminders. Made-up content only."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from deskmemory import diary, importing, mac_reminders, memories, merge, web
from deskmemory.store import Store

NOW = datetime(2026, 12, 23, 10, 0)
ANSWER = """Here is what I remember:
```text
DESKMEMORY-MEMORY-1
me | 2026-03 | Works in ocean freight
preference | 2026-08-01 | Answer first | then the reasons
- project | | Preparing the November quote
other | sometime | The password: hunter2Hunter2
preference | 2026-08-02 | answer first, then the reasons!
```
Anything else?"""


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "a.db", bytes(range(32)), threads=True)
    yield s
    s.close()


def test_reads_only_the_marked_lines():
    r = importing.parse(ANSWER)
    assert [(x["kind"], x["source_date"], x["text"]) for x in r["items"]] == [
        ("me", "2026-03-01", "Works in ocean freight"),
        ("preference", "2026-08-01", "Answer first | then the reasons"),
        ("project", "", "Preparing the November quote"),
        ("other", "", "The password: [SECRET]")]
    assert r["removed"] == 1 and [x.get("cut", False) for x in r["items"]] == [False, False, False, True]


def test_pasted_without_the_marker_every_line_counts():
    r = importing.parse("- Likes short answers\n2) Has a cat\n\n| me | 2025-11-02 | Speaks Spanish |\n|---|---|---|")
    assert [(x["kind"], x["text"]) for x in r["items"]] == [
        ("other", "Likes short answers"), ("other", "Has a cat"), ("me", "Speaks Spanish")]


def test_our_own_question_is_never_taken_for_the_answer():
    page = (Path(web.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    asked = [json.loads(line.split("imPrompt: ", 1)[1]) for line in page.splitlines() if line.strip().startswith("imPrompt: ")]
    assert len(asked) == 3
    for text in asked:
        assert importing.MARK in text and not importing.marked(text)
    assert importing.marked(ANSWER)


def test_the_clipboard_is_handed_over_only_when_marked(store, monkeypatch):
    monkeypatch.setattr(importing, "clipboard_text", lambda: "a private note")
    assert importing.from_clipboard(store) == {"items": []}
    monkeypatch.setattr(importing, "clipboard_text", lambda: ANSWER)
    assert len(importing.from_clipboard(store)["items"]) == 4


def test_windows_clipboard_leaves_private_copies_and_pictures_alone(monkeypatch):
    class Clip:
        def __init__(self, formats): self.formats, self.open = formats, 0
        def OpenClipboard(self): self.open += 1
        def CloseClipboard(self): self.open -= 1
        def RegisterClipboardFormat(self, name): return name
        def IsClipboardFormatAvailable(self, f): return f in self.formats
        def GetClipboardData(self, f): return self.formats[f]
    monkeypatch.setattr(sys, "platform", "win32")
    for formats, expected in (({13: "words"}, "words"), ({8: b"x"}, ""),
                              ({13: "words", "ExcludeClipboardContentFromMonitorProcessing": b""}, "")):
        clip = Clip(formats)
        monkeypatch.setitem(sys.modules, "win32clipboard", clip)
        assert importing.clipboard_text() == expected and clip.open == 0


def test_memories_are_kept_once_and_can_be_taken_back(store):
    items = importing.preview(store, ANSWER)["items"]
    r = importing.save_memories(store, items[:2], "chatgpt")
    again = importing.save_memories(store, items, "claude")
    assert (r["added"], again["added"]) == (2, 2)
    assert [x["have"] for x in importing.preview(store, ANSWER)["items"]] == [True] * 4
    row = next(x for x in memories.rows(store) if x["kind"] == "me")
    assert (row["source"], row["source_date"], row["status"], row["import_id"]) == ("import:chatgpt", "2026-03-01", "active", r["import_id"])
    assert store.get_meta("user_changed_at")
    assert importing.undo(store, again["import_id"]) == {"removed": 2}
    assert len(memories.rows(store)) == 2


def test_bad_requests_are_refused(store):
    for items, source, run in ((None, "chatgpt", ""), ([1], "chatgpt", ""), ([], "myspace", ""), ([], "chatgpt", "x")):
        with pytest.raises(ValueError):
            importing.save_memories(store, items, source, run)
    with pytest.raises(ValueError):
        importing.undo(store, "")


def test_an_edited_line_is_cleaned_again(store):
    importing.save_memories(store, [{"text": "card 4111 1111 1111 1111", "kind": "nonsense"}], "other")
    assert [(x["text"], x["kind"]) for x in memories.rows(store)] == [("card [CARD]", "other")]


def test_an_older_history_gets_the_table_and_two_computers_merge(tmp_path):
    a, b = (tmp_path / n for n in "ab")
    a.mkdir(), b.mkdir()
    old = Store(a / "screenmemory.db", bytes(32))
    old.conn.execute("DROP TABLE memories")
    old.close()
    dst, src = Store(a / "screenmemory.db", bytes(32)), Store(b / "screenmemory.db", bytes(32))
    memories.add_many(dst, [{"text": "Has a cat"}], "manual")
    memories.add_many(src, [{"text": "has a cat."}, {"text": "Speaks Spanish"}], "import:claude")
    merge.merge(src, b, dst, a)
    assert sorted(x["text"] for x in memories.rows(dst)) == ["Has a cat", "Speaks Spanish"]
    dst.close(), src.close()


def reminder(key, title="Buy milk", **kw):
    return {"id": key, "title": title, "notes": "", "due": "", "time": "", "priority": 0, "repeat": "",
            "custom_repeat": False, "url": "", **kw}


def test_reminders_become_todos_once(store):
    lists = [{"id": "L1", "name": "Reminders", "default": True, "items": [reminder("a", notes="2 l", priority=3)]},
             {"id": "L2", "name": "Work", "default": False, "items": [
                 reminder("b", "Report", due="2026-12-23", time="09:00", repeat="weekly", url="https://example.com/r"),
                 reminder("c", "Rent", due="2027-01-01", custom_repeat=True), reminder("d", "x" * 350)]},
             {"id": "L3", "name": "Family", "default": False, "items": [reminder("e")]}]
    r = importing.save_reminders(store, lists, {"L1", "L2"}, "zh-Hans", NOW)
    assert r["added"] == 4
    todos = {o["text"]: o for o in diary.loops(store, "2026-12-23")}
    work = diary.get_lists(store)[0]
    assert work["name"] == "Work" and len(diary.get_lists(store)) == 1
    assert (todos["Buy milk"]["list"], todos["Buy milk"]["notes"], todos["Buy milk"]["priority"]) == ("", "2 l", 3)
    assert (todos["Report"]["list"], todos["Report"]["repeat"], todos["Report"]["url"]) == (work["id"], "weekly", "https://example.com/r")
    assert "自定义规则" in todos["Rent"]["notes"]
    assert todos["x" * 299 + "…"]["notes"] == "x" * 350
    assert not diary.due_now(store, NOW.timestamp())                     # Apple already said so
    assert [x["new"] for x in importing.reminder_lists(store, lists)] == [0, 0, 1]
    assert importing.save_reminders(store, lists, {"L1", "L2"}, now=NOW)["added"] == 0
    assert importing.undo(store, r["import_id"]) == {"removed": 4}
    assert not diary.loops(store, "2026-12-23")
    assert [x["new"] for x in importing.reminder_lists(store, lists)] == [1, 3, 1]


def test_more_than_a_day_holds_goes_to_the_days_before(store):
    diary.update_loop(store, "2026-12-23", "", "add", text="Mine")
    lists = [{"id": "L", "name": "Big", "default": True, "items": [reminder(str(i), f"Thing {i}") for i in range(1200)]}]
    assert importing.save_reminders(store, lists, {"L"}, now=NOW)["added"] == 1200
    assert [len(diary.loops(store, d)) for d in ("2026-12-23", "2026-12-22", "2026-12-21")] == [500, 500, 201]
    assert diary.loops(store, "2026-12-23")[0]["text"] == "Mine"


def rule(frequency, interval=1, days=(), **kw):
    value = {"recurrenceEnd": None, "setPositions": None, "daysOfTheYear": None, "weeksOfTheYear": None,
             "daysOfTheMonth": None, "monthsOfTheYear": None, "frequency": frequency, "interval": interval,
             "daysOfTheWeek": [NS(dayOfTheWeek=lambda d=d: d) for d in days], **kw}
    return NS(**{k: (lambda v=v: v) for k, v in value.items()})


@pytest.mark.parametrize("rules, expected", [
    ([], ("", False)), ([rule(0)], ("daily", False)), ([rule(1, days=[2, 3, 4, 5, 6])], ("weekdays", False)),
    ([rule(1, days=[3])], ("weekly", False)), ([rule(1, 2)], ("biweekly", False)), ([rule(2)], ("monthly", False)),
    ([rule(3)], ("yearly", False)), ([rule(0, 3)], ("", True)), ([rule(1, days=[2, 4])], ("", True)),
    ([rule(2, days=[2])], ("", True)), ([rule(0, recurrenceEnd=1)], ("", True))])
def test_repeats(rules, expected):
    assert mac_reminders._repeat(rules) == expected


def test_dates_and_priorities():
    unset = 2 ** 63 - 1
    parts = lambda h, m: NS(year=lambda: 2026, month=lambda: 12, day=lambda: 5, hour=lambda: h, minute=lambda: m)  # noqa: E731
    assert mac_reminders._due(parts(9, 5)) == ("2026-12-05", "09:05")
    assert mac_reminders._due(parts(unset, unset)) == ("2026-12-05", "")
    assert mac_reminders._due(None) == ("", "")
    assert [mac_reminders._priority(n) for n in (0, 1, 5, 9)] == [0, 3, 2, 1]


def test_the_page_can_only_ask_for_what_it_needs(store, tmp_path, monkeypatch):
    api = web.Api(store, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    assert api.import_data({"action": "reminders"}) == {"state": "unavailable", "lists": []}
    monkeypatch.setattr(sys, "platform", "darwin")
    lists = [{"id": "L", "name": "Work", "default": False, "items": [reminder("a", "Secret title")]}]
    monkeypatch.setattr(mac_reminders, "read", lambda: {"state": "ok", "lists": lists})
    assert api.import_data({"action": "reminders"}) == {"state": "ok", "lists": [{"id": "L", "name": "Work", "new": 1}]}
    r = api.import_data({"action": "save_reminders", "lists": ["L"]})
    assert r["state"] == "ok" and r["added"] == 1
    monkeypatch.setattr(mac_reminders, "read", lambda: {"state": "denied", "lists": []})
    assert api.import_data({"action": "save_reminders", "lists": ["L"]})["state"] == "denied"
    with pytest.raises(ValueError):
        api.import_data({"action": "everything"})
