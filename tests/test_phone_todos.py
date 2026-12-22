"""Two writers, one durable desktop commit cursor. Only synthetic data."""
import json
from datetime import date

import pytest

from deskmemory import diary, phone_todos, privacy
from deskmemory.phone_todos import TodoSync
from deskmemory.store import Store

CLIENT = "a" * 32
DAY = date.today().isoformat()
KEY = DAY + ".1234567890abcdef"


class Box:
    channel = "b" * 32
    phone_online = True

    def __init__(self):
        self.box = self
        self.sent = []
        self.version = 0
        self.granted = True

    def _active(self):
        return self.granted

    def put(self, *ops, client=CLIENT):
        self.version += 1
        self.journal = json.dumps({"v": 1, "client": client, "ops": ops}).encode()

    def read_todos(self, previous, active):
        assert active()
        if previous != self.version:
            return self.journal, self.version

    def write_todos(self, data, active):
        assert active()
        self.sent.append(json.loads(data))


@pytest.fixture
def pair(tmp_path):
    db = Store(tmp_path / "screenmemory.db", bytes(range(32)))
    try:
        yield db, TodoSync(db, Box(), privacy.Settings)
    finally:
        db.close()


def op(seq, action, **patch):
    return dict(seq=seq, id=KEY, action=action, **patch)


def new():
    return op(1, "add", ts=1800000000.25, title="预算 💡", notes="v1", done=False)


def test_offline_add_edit_and_tick_with_partial_ack_and_delete(pair):
    store, sync = pair
    box = sync.box
    box.put(new())
    assert sync._receive()
    assert not sync._receive()
    sync._publish()
    v1 = box.sent[-1]
    assert v1["acks"][CLIENT] == 1
    assert v1["items"][0]["notes"] == "v1" and "v1" not in v1["items"][0]["text"]
    # Different fields edited on the two devices while the phone was offline.
    diary.update_loop(store, DAY, KEY[11:], "set", item=dict(
        text="Desktop title", due="2030-04-05", time="09:00", tags=["work"], priority=3,
        url="https://example.com/", subtasks=[dict(text="Call")]))
    box.put(new(), op(2, "edit", notes="From iPhone"), op(3, "done", done=True))
    assert sync._receive()
    sync._publish()
    copy, = diary.loops(store, DAY)
    assert copy["text"] == "Desktop title" and copy["notes"] == "From iPhone"
    assert copy["tags"] == ["work"] and copy["priority"] == 3
    assert copy["subtasks"][0]["text"] == "Call" and copy["status"] == "done"
    row, = box.sent[-1]["items"]
    assert row["done"] and "09:00" in row["text"] and "https://example.com/" in row["text"]
    assert row["notes"] == "From iPhone" and box.sent[-1]["rev"] > v1["rev"]
    box.put(op(4, "done", done=False), op(5, "edit", notes="", title="Back"))
    sync._receive()
    row, = diary.loops(store, DAY)
    assert row["status"] == "open" and row["notes"] == "" and row["text"] == "Back"
    box.put(op(6, "delete"), op(7, "edit", title="Stale"), op(8, "done", done=False))
    sync._receive()
    sync._publish()
    assert diary.loops(store, DAY) == [] and box.sent[-1]["items"] == []
    assert box.sent[-1]["acks"] == {CLIENT: 8}
    box.put()  # iOS clears the remote journal only after receiving the ack.
    assert not sync._receive()
    sync._publish()
    assert len(box.sent) == 3


def test_repeating_desktop_item_gets_exactly_one_successor_on_retry(pair):
    store, sync = pair
    diary.set_loops(store, DAY, [dict(id=KEY[11:], text="Repeat", due="2030-01-10", repeat="weekly")])
    for _ in range(2):
        sync.box.put(op(1, "done", done=True))
        sync._receive()
    assert [(o["status"], o["due"]) for o in diary.loops(store, DAY)] == [
        ("done", "2030-01-10"), ("open", "2030-01-17")]
    sync.box.put(op(2, "done", done=False))
    sync._receive()
    item, = diary.loops(store, DAY)
    assert item["status"] == "open" and item["due"] == "2030-01-10"


def test_no_ack_or_partial_mutation_on_local_failure(pair, monkeypatch):
    store, sync = pair
    sync.box.put(new(), op(2, "edit", title="After"))
    apply = phone_todos._apply

    def abort(db, change, settings):
        apply(db, change, settings)
        if change["seq"] == 2:
            raise OSError("interrupted")

    monkeypatch.setattr(phone_todos, "_apply", abort)
    with pytest.raises(OSError):
        sync._receive()
    assert diary.loops(store, DAY) == [] and store.get_meta(sync.key) is None
    assert sync.previous is None and sync.revision == 0
    monkeypatch.setattr(phone_todos, "_apply", apply)
    sync._receive()
    row, = diary.loops(store, DAY)
    assert row["text"] == "After" and json.loads(store.get_meta(sync.key)) == {CLIENT: 2}


def test_desktop_changes_without_a_wakeup_and_no_extra_uploads(pair, monkeypatch):
    store, sync = pair
    sync._publish()
    first = sync.box.sent[-1]["rev"]
    monkeypatch.setattr(phone_todos.time, "time_ns", lambda: 1)
    other = Store(store.db_path, store.key)
    try:
        diary.set_loops(other, DAY, [{"text": "Change", "id": "abc"}])
        assert not sync.wake.is_set()
        sync._publish()
        assert sync.box.sent[-1]["items"][0]["title"] == "Change"
        assert sync.box.sent[-1]["rev"] > first
        diary.set_loops(other, DAY, diary.loops(other, DAY))
        sync._publish()
        assert len(sync.box.sent) == 2
    finally:
        other.close()


@pytest.mark.parametrize("bad", [
    {"id": "2026-02-30.1234567890abcdef"}, {"seq": True}, {"seq": 2}, {"title": " "},
    {"title": "x"*301}, {"notes": "x"*2001}, {"ts": float("nan")}, {"ts": 253_402_300_800},
    {"id": "2026-12-01../escape"}, {"action": "archive"}, {"done": 1}, {"by": "ai"},
    {"attachments": [{"kind": "file"}]}, {"title": "x\0y"}, {"notes": "\ud800"}
])
def test_reject_unwritable_or_invalid_journal_without_advancing_cursor(pair, bad):
    store, sync = pair
    sync.box.put({**new(), **bad})
    with pytest.raises(ValueError):
        sync._receive()
    assert store.get_meta(sync.key) is None and sync.previous is None and not diary.loops(store, DAY)


def test_latest_100_same_visibility_rules_no_attachment_or_evidence_leaks(pair):
    store, sync = pair
    rows = [dict(text=f"Row{i}", id=str(i), added=i+10) for i in range(110)]
    rows.append(dict(text="not accepted", by="ai", pending=True, added=121))
    rows[-2].update(quote="private quote", evidence={"what": "unshared"})
    diary.set_loops(store, DAY, rows)
    sync._publish()
    feed = sync.box.sent[-1]
    assert len(feed["items"]) == 100
    assert feed["items"][0]["title"] == "Row109" and feed["items"][-1]["title"] == "Row10"
    assert all(k not in json.dumps(feed) for k in ["not accepted", "private quote", "unshared"])


def test_metadata_roundtrip_offline_step_edits_merge_without_overwriting_desktop(pair):
    store, sync = pair
    work = diary.edit_lists(store, "add", {"name": "Office"})[0]["id"]
    start = dict(new(), metadata={
        "due": "2028-02-29", "time": "07:30", "list": work, "flag": True,
        "steps": [{"id": "a", "action": "add", "text": "Call", "done": False},
                  {"id": "b", "action": "add", "text": "Order", "done": True},
                  {"id": "c", "action": "add", "text": "Old", "done": False}]})
    sync.box.put(start)
    sync._receive()
    sync._publish()
    first = sync.box.sent[-1]
    assert first["lists"] == [{"id": work, "name": "Office"}] and not first["more"]
    row, = first["items"]
    assert row["app"] == "Office" and "✓ Order" in row["text"]  # older phones
    assert row["todo"] == {
        "due": "2028-02-29", "time": "07:30", "list": work, "flag": True, "details": "",
        "subtasks": [{"id": "a", "text": "Call", "done": False},
                     {"id": "b", "text": "Order", "done": True},
                     {"id": "c", "text": "Old", "done": False}]}
    diary.edit_lists(store, "edit", {"id": work, "name": "Lab"})
    sync._publish()
    assert sync.box.sent[-1]["lists"] == [{"id": work, "name": "Lab"}]
    # While offline the computer deletes c, renames a and adds d.
    diary.update_loop(store, DAY, KEY[11:], "set", item={
        "due": "2030-01-01", "repeat": "weekly", "early": 15, "priority": 2,
        "attachments": [{"kind": "file", "name": "Local only", "id": 1, "ts": 1}],
        "tags": ["team"], "subtasks": [
            dict(id="a", text="Call back"), dict(id="b", text="Order", done=True), dict(id="d", text="Print")]})
    changes = op(2, "edit", metadata={
        "flag": False, "steps": [
            dict(id="a", action="edit", done=True), dict(id="b", action="delete"),
            dict(id="c", action="edit", text="Stale"), dict(id="e", action="add", text="Mail", done=False)]})
    for _ in range(2):
        sync.box.put(start, changes)  # replay before ack
        sync._receive()
    sync._publish()
    row, = sync.box.sent[-1]["items"]
    assert row["app"] == "Lab" and row["todo"]["details"] == "#team"
    assert row["todo"]["subtasks"] == [
        dict(id="a", text="Call back", done=True), dict(id="d", text="Print", done=False),
        dict(id="e", text="Mail", done=False)]
    assert row["todo"]["due"] == "2030-01-01" and not row["todo"]["flag"]
    assert "Local only" not in json.dumps(row)
    item, = diary.loops(store, DAY)
    assert item["attachments"] and item["priority"] == 2 and item["repeat"] == "weekly"
    sync.box.put(op(3, "edit", metadata={"due": "", "time": "", "list": ""}))
    sync._receive()
    item, = diary.loops(store, DAY)
    assert not any(item[k] for k in ("due", "time", "repeat", "early", "list"))
    assert item["attachments"] and len(item["subtasks"]) == 3


@pytest.mark.parametrize("patch", [
    None, {}, {"due": "2027-02-29", "time": ""}, {"time": "08:00"}, {"due": "", "time": "08:00"},
    {"due": "2027-07-01", "time": "24:00"}, {"list": None}, {"flag": 1}, {"details": "invalid"},
    {"steps": []}, {"steps": [{"id": "a", "action": "edit", "done": True}]},
    {"steps": [{"id": "a", "action": "add", "text": " ", "done": False}]},
    {"steps": [{"id": "a", "action": "add", "text": "ok", "done": False, "attachments": []}]},
    {"steps": [{"id": "a", "action": "add", "text": "ok", "done": False}]*2},
    {"steps": [{"id": str(i), "action": "add", "text": "ok", "done": False} for i in range(31)]},
])
def test_invalid_metadata_is_not_acknowledged_or_partially_saved(pair, patch):
    store, sync = pair
    sync.box.put(dict(new(), metadata=patch))
    with pytest.raises(ValueError):
        sync._receive()
    assert not diary.loops(store, DAY) and store.get_meta(sync.key) is None and sync.previous is None


def test_live_selection_keeps_old_due_and_recent_completed_tasks(pair):
    store, sync = pair
    rows = [
        dict(id="today", text="Now", added=1, due=DAY),
        dict(id="late", text="Late", added=2, due="2001-02-03"),
        dict(id="flag", text="Flagged", added=3, flag=True),
        *[dict(id=str(i), text=f"Row{i}", added=i+10) for i in range(150)],
        dict(id="done", text="Just done", added=5, status="done", done_at=300)]
    diary.set_loops(store, DAY, rows)
    sync._publish()
    feed = sync.box.sent[-1]
    assert feed["more"] and len(feed["items"]) == 100
    assert {row["title"] for row in feed["items"]} >= {"Now", "Late", "Flagged", "Just done", "Row149"}


def test_long_entries_do_not_break_wire_limit_or_truncate_editable_fields(pair):
    store, sync = pair
    chunks = [dict(id=str(i), text="💡"*200, done=True) for i in range(30)]
    diary.set_loops(store, DAY, [dict(id=str(i), text=str(i), notes="💡"*2000,
                                     subtasks=chunks, added=i+1) for i in range(100)])
    sync._publish()
    feed = sync.box.sent[-1]
    assert len(phone_todos._encode(feed)) <= phone_todos.MAX_TODOS
    assert feed["more"] and 0 < len(feed["items"]) < 100
    assert all(row["todo"]["subtasks"] == chunks and row["notes"] == "💡"*2000 for row in feed["items"])
