"""Reminders and calendars sent by a paired iPhone. Made-up content only."""
import json
import threading
import zlib
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from deskmemory import diary, outside, phone_drive, phone_import
from deskmemory.store import Store
from phone_drive_fixture import _mock_drive, _until
from test_outside import new_york, store  # noqa: F401
from test_phone_sync import fixture as profile  # noqa: F401

KEY = "0123456789abcdef0123456789abcdef"
# Exactly what the iPhone writes
WIRE = ('{"calendars":[{"color":"#34c759","id":"C1","name":"Home"}],"done":["r9"],"events":[{"cal":0,"end":1798110000,"id":"e1/1798106400",'
        '"place":"Café","start":1798106400,"title":"Coffee ☕️","url":"https://example.com/a?b=1"},{"cal":0,"day":"2026-12-24","id":"e2",'
        '"last":"2026-12-26","title":"Trip"}],"from":1766534400,"id":"' + KEY + '","lists":[{"id":"L1","items":[{"due":"2026-12-24","id":"r1",'
        '"notes":"2 l","priority":1,"repeat":{"days":[2,3,4,5,6],"every":1,"fancy":false,"kind":1},"time":"09:00","title":"Buy milk"},'
        '{"at":1798020000,"id":"r2","title":"Call Lee","url":"https://example.com/lee"}],"main":true,"name":"Reminders"}],"n":1,"to":1829606400,"v":1}')


def pack(data) -> bytes:
    text = data if isinstance(data, bytes) else (data if isinstance(data, str) else json.dumps(data)).encode()
    c = zlib.compressobj(5, zlib.DEFLATED, -15)
    return c.compress(text) + c.flush()


def test_what_an_iphone_sends(new_york):  # noqa: F811
    found = phone_import.read(pack(WIRE))
    assert (found["id"], found["n"], found["off"], found["done"]) == (KEY, 1, False, {"r9"})
    blank = {"notes": "", "due": "", "time": "", "priority": 0, "repeat": "", "custom_repeat": False, "url": ""}
    assert found["lists"] == [{"id": "L1", "name": "Reminders", "default": True, "items": [
        {**blank, "id": "r1", "title": "Buy milk", "notes": "2 l", "due": "2026-12-24", "time": "09:00", "priority": 3, "repeat": "weekdays"},
        {**blank, "id": "r2", "title": "Call Lee", "due": "2026-12-23", "time": "05:00", "url": "https://example.com/lee"}]}]
    coffee, trip = found["events"]
    assert {"item": "e1/1798106400/C1", "source": "iphone", "calendar": "Home", "color": "#34c759", "title": "Coffee ☕️", "place": "Café",
            "all_day": 0, "start": 1798106400, "until": 1798110000}.items() <= coffee.items()
    assert (trip["day"], trip["last_day"], trip["all_day"]) == ("2026-12-24", "2026-12-26", 1)
    assert found["window"] == (datetime.fromtimestamp(1766534400), datetime.fromtimestamp(1829606400))


def test_the_iphone_writes_the_same_line():
    swift = Path(__file__).parents[1] / "ios" / "DeskMemoryTests" / "PhoneImportTests.swift"
    assert WIRE in swift.read_text(encoding="utf-8")


def test_not_allowed_is_not_the_same_as_empty(new_york):  # noqa: F811
    found = phone_import.read(pack({"v": 1, "id": KEY, "n": 2, "events": [], "from": 1766534400, "to": 1829606400}))
    assert (found["lists"], found["events"]) == (None, [])
    assert phone_import.read(pack({"v": 1, "id": KEY, "n": 3, "lists": []}))["events"] is None
    assert phone_import.read(pack({"v": 1, "id": KEY, "n": 4, "off": True}))["off"]


def test_a_damaged_file_brings_nothing(monkeypatch):
    good = json.loads(WIRE)
    item = {"id": "r", "title": "x"}
    for bad in (b"", b"x", pack(WIRE)[:-3], pack("[]"), pack("[" * 100_000), pack(b"\xff"), pack({**good, "v": 2}), pack({**good, "id": "../x"}),
                pack({**good, "n": "1"}), pack({**good, "lists": {"a": 1}}), pack({**good, "lists": [1]}), pack({**good, "done": 5}), pack({**good, "to": 1e300}),
                pack({**good, "events": [{**good["events"][0], "cal": 7}]}), pack({**good, "events": [{**good["events"][0], "start": None}]}),
                pack({**good, "events": [{**good["events"][1], "day": "2026-13-01"}]}), pack({**good, "calendars": None}),
                *(pack({**good, "lists": [{"id": "L", "items": [{**item, **x}]}]}) for x in (
                    {"title": 5}, {"due": "tomorrow"}, {"time": "09:00"}, {"due": "2026-12-24", "time": "9:00"}, {"at": "now"}, {"at": float("nan")},
                    {"due": "2026-12-24", "repeat": {"kind": 9}}, {"due": "2026-12-24", "repeat": [1]}))):
        with pytest.raises(ValueError):
            phone_import.read(bad)
    monkeypatch.setattr(phone_import, "MAX_TEXT", 200)
    with pytest.raises(ValueError):
        phone_import.read(pack(WIRE))


def worker(store, *answers):  # noqa: F811
    """A phone whose file is one after the other of answers."""
    asked = []

    def read_import(previous, active):
        asked.append(previous)
        answer = answers[min(len(asked), len(answers)) - 1]
        return None if answer is None or answer[1] == previous else answer
    box = NS(read_import=read_import, phone_online=True)
    delivery = NS(box=box, stopped=threading.Event(), _active=lambda: not delivery.stopped.is_set())
    todos = NS(revision=5, wake=threading.Event())
    return phone_import.PhoneImport(store, delivery, lambda: NS(ui_lang="zh-Hans"), todos), asked


def test_picked_up_once_and_answered(store):  # noqa: F811
    one, asked = worker(store, None, (pack(WIRE), "f:1"))
    assert one.check() is False and not one.todos.wake.is_set()
    assert one.check() and one.todos.wake.is_set() and one.todos.revision == 6
    assert outside.for_phone(store) == {"id": KEY, "ask": "", "on": True, "n": 1, "again": False}
    assert one.check() is False and asked == [None, None, "f:1"]
    # after a restart the same file is read again: nothing changes
    again, _ = worker(store, (pack(WIRE), "f:1"))
    before = store.get_meta("todo-generation")
    assert again.check() and again.todos.revision == 5 and store.get_meta("todo-generation") == before


def test_a_bad_file_is_downloaded_once_and_a_lost_pairing_saves_nothing(store):  # noqa: F811
    one, asked = worker(store, (b"x", "f:1"), (b"x", "f:1"), (pack(WIRE), "f:2"))
    with pytest.raises(ValueError):
        one.check()
    assert one.check() is False and one.check() and asked == [None, "f:1", "f:1"]
    two, _ = worker(store, (pack({**json.loads(WIRE), "n": 2}), "f:3"))
    two.delivery._active = lambda: False
    with pytest.raises(PermissionError):
        two.check()
    assert two.previous is None and outside.for_phone(store)["n"] == 1


def test_how_often_it_looks(store, monkeypatch):  # noqa: F811
    one, _ = worker(store, None)
    looked, online, fails = [], [False] * 100 + [True] * 3 + [False] * 100 + [True] * 100, range(203, 400)

    class Stopped:
        rounds = -1

        def wait(self, seconds):
            self.rounds += 1
            one.box.phone_online = self.rounds < len(online) and online[self.rounds]
            return self.rounds >= len(online)

    def check():
        looked.append(stopped.rounds)
        if stopped.rounds in fails:
            raise OSError("offline")
    stopped = one.delivery.stopped = Stopped()
    monkeypatch.setattr(one, "check", check)
    one.delivery._active = lambda: True
    one._run()
    # every 5 minutes, at once when it's opened, every 5 seconds from then on, and less and less often without a network
    assert looked == [0, 60, 100, 101, 102, 103, 163, 203, 204, 206, 210, 218, 234, 266]


def test_from_the_phone_to_the_page_and_back(profile, tmp_path, monkeypatch):  # noqa: F811
    from deskmemory import phone_todos

    api, _, _ = profile
    api.store = Store(api.store.db_path, api.store.key, threads=True)                # as the app opens it
    _, fake = _mock_drive(api, tmp_path, monkeypatch)
    for module, names in ((phone_todos, ("POLL", "IDLE", "DEBOUNCE")), (phone_import, ("POLL", "IDLE"))):
        for name in names:
            monkeypatch.setattr(module, name, .05)
    assert "iphone" not in api.outside_status()["offer"]
    with pytest.raises(ValueError):
        api.import_data({"action": "connect", "source": "iphone"})
    assert api.phone().command({"action": "driveStart"}, "")["syncing"]
    box = api.phone().mirror.delivery.box
    now = datetime.now()
    sent = {**json.loads(WIRE), "from": int(now.timestamp()) - 86400 * 365, "to": int(now.timestamp()) + 86400 * 365}

    def told():
        rows = [fid for fid, row in fake.files.copy().items() if row["name"] == box.prefix + "ts" and fid in fake.content]
        return json.loads(phone_drive._open(box.cipher, box.prefix + "ts", fake.content[rows[0]]))["outside"] if rows else {}

    def phone(data):
        for fid in [fid for fid, row in fake.files.copy().items() if row["name"] == box.prefix + "iw"]:
            del fake.files[fid], fake.content[fid]
        label = box.prefix + "iw"
        fid = fake.insert(label, phone_drive._seal(box.cipher, label, pack(data)))
        fake.files[fid]["version"] = str(data["n"])
    try:
        _until(lambda: told().get("on") is False)
        assert "iphone" not in api.outside_status()["offer"]                         # nobody scanned the code yet
        box._remember_pair()
        status = api.import_data({"action": "connect", "source": "iphone"})
        assert status["job"]["running"] and status["offer"][-1] == "iphone"
        _until(lambda: told().get("ask"))                                            # the phone shows its Import page
        phone(sent)
        _until(lambda: told().get("n") == 1)
        assert told() == {"id": KEY, "ask": "", "on": True, "n": 1, "again": False}
        status = api.outside_status()
        assert status["job"] == {**status["job"], "running": False, "state": "ok"} and status["connected"]["iphone"]["todos"] == 2
        assert {o["text"] for o in api.loops()["open"]} == {"Buy milk", "Call Lee"}
        assert [e["title"] for e in api.events("2026-12-24", "2026-12-24")["events"]] == ["Trip", "Coffee ☕️"]
        assert api.import_data({"action": "refresh"}) == {"changed": False}          # this computer can't read a phone itself
        assert api.import_data({"action": "undo", "source": "iphone"})["kept"] == 0
        _until(lambda: told().get("on") is False)                                    # the phone stops
        phone({**sent, "n": 2})
        phone({**sent, "id": "f" * 32})                                              # tapped again there
        _until(lambda: told().get("on"))
        assert len(api.loops()["open"]) == 2
        api.phone().command({"action": "syncStop"}, "")
        assert not outside.connections(api.store) and len(api.loops()["open"]) == 2  # disconnected: what came in stays
    finally:
        api.stop_phone()
        api.store.close()


def test_the_page_stops_waiting_for_the_phone(profile, monkeypatch):  # noqa: F811
    api, _, _ = profile
    monkeypatch.setattr(api, "_phone_paired", lambda: True)
    assert api.import_data({"action": "connect", "source": "iphone"})["job"]["running"]
    api._outside["since"] -= 601
    job = api.outside_status()["job"]
    assert (job["running"], job["state"]) == (False, "") and diary.loops(api.store, "2026-12-24") == []
