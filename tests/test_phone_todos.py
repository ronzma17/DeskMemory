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
