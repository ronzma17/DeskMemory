"""What the AI remembers: adding, changing, deleting, undoing, two computers. Made-up content only."""
import itertools

import pytest

from deskmemory import memories
from deskmemory.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "a.db")
    yield s
    s.close()


def texts(store, status="active"):
    return [r["text"] for r in memories.rows(store, status)]


def words(store):
    return set(texts(store))


def test_the_same_sentence_is_kept_once(store):
    row, new = memories.add(store, "妈妈不吃辣", "person", "chat", source_ref="c1", cues=["做饭", "餐厅", "做饭"])
    again, second = memories.add(store, "妈妈不吃辣。", "person", "manual")
    assert new and not second and again["id"] == row["id"] and row["cues"] == "做饭, 餐厅"
    assert memories.add(store, "   ") == (None, False)
    with pytest.raises(ValueError):
        memories.add(store, "x", source="web")


def test_secrets_never_get_in(store):
    row, _ = memories.add(store, "My card is 4111 1111 1111 1111")
    assert "4111" not in row["text"]
    assert memories.clean_cues("4111 1111 1111 1111") == ""


def test_a_change_keeps_the_place_and_drops_the_old_cues(store):
    row, _ = memories.add(store, "每周五去游泳", "me", "chat", cues="运动, 周五")
    new = memories.change(store, row["id"], text="每周六去游泳")
    assert (new["id"], new["text"], new["cues"]) == (row["id"], "每周六去游泳", "") and texts(store) == ["每周六去游泳"]
    assert memories.change(store, row["id"], text="  ") is None and texts(store) == ["每周六去游泳"]
    assert memories.change(store, "nope", text="x") is None


def test_changing_one_into_another_leaves_one(store):
    a, _ = memories.add(store, "Lives in Leeds")
    b, _ = memories.add(store, "Lives in York")
    assert memories.change(store, b["id"], text="lives in leeds")["id"] == a["id"] and texts(store) == ["Lives in Leeds"]


def test_a_deleted_one_loses_its_words_and_is_not_learned_again(store):
    row, _ = memories.add(store, "Allergic to peanuts", "me", "chat", source_ref="c9", cues="snack")
    assert memories.remove(store, [row["id"]]) == 1 and texts(store) == [] and memories.get(store, row["id"]) is None
    assert store.conn.execute("SELECT text, cues, source_ref FROM memories").fetchall() == [("", "", "")]
    assert memories.add(store, "Allergic to peanuts", source="chat", chosen=False) == (None, False) and texts(store) == []
    assert memories.add(store, "Allergic to peanuts")[1] and texts(store) == ["Allergic to peanuts"]      # asked for again


def test_undo_puts_back_what_was_there(store):
    row, _ = memories.add(store, "每周五去游泳", cues="运动")
    was = memories.get(store, row["id"])
    memories.change(store, row["id"], text="每周六去游泳")
    assert memories.put_back(store, was) and texts(store) == ["每周五去游泳"] and memories.get(store, row["id"])["cues"] == "运动"
    memories.remove(store, [row["id"]])
    assert memories.put_back(store, was) and texts(store) == ["每周五去游泳"]
    memories.remove(store, [row["id"]])
    memories.add(store, "每周五去游泳")
    assert not memories.put_back(store, was) and len(texts(store)) == 1


def test_pinned_first_then_the_latest_change(store):
    ids = [memories.add(store, t)[0]["id"] for t in ("one", "two", "three")]
    memories.change(store, ids[0], pinned=True)
    memories.change(store, ids[1], kind="me")
    assert texts(store) == ["one", "two", "three"]
    memories.change(store, ids[2], cues="a word")              # not a change you would notice
    assert texts(store) == ["one", "two", "three"] and memories.get(store, ids[2])["cues"] == "a word"


def test_waiting_for_a_yes(store):
    row, _ = memories.add(store, "在学西班牙语", "me", "diary", source_ref="2026-12-20", status="pending", chosen=False)
    assert texts(store) == [] and texts(store, "pending") == ["在学西班牙语"] and memories.count(store, "pending") == 1
    memories.change(store, row["id"], status="active")
    assert texts(store) == ["在学西班牙语"]
    waiting, _ = memories.add(store, "常去跑步", status="pending", source="diary", chosen=False)
    assert memories.add(store, "常去跑步")[0]["status"] == "active"                 # said it yourself: no need to ask


def test_clear_and_forget_everything(store):
    memories.add(store, "one")
    memories.add(store, "two", status="pending")
    assert memories.clear(store) == 2 and texts(store) == texts(store, "pending") == []
    memories.add(store, "three")
    store.delete_everything()
    assert store.conn.execute("SELECT COUNT(*) FROM memories").fetchone() == (0,)


def test_the_later_change_wins_between_two_computers(tmp_path, monkeypatch):
    clock = itertools.count(1_800_000_000)
    monkeypatch.setattr(memories.time, "time", lambda: next(clock))        # on Windows two changes in a row have the same time
    a, b = Store(tmp_path / "a.db"), Store(tmp_path / "b.db")
    row, _ = memories.add(a, "Drives a Golf")
    gone, _ = memories.add(a, "Has a cat")
    memories.merge(b, a)
    assert words(b) == {"Drives a Golf", "Has a cat"}
    memories.change(b, row["id"], text="Drives a Polo")
    memories.remove(b, [gone["id"]])
    memories.merge(a, b)
    assert texts(a) == ["Drives a Polo"]
    memories.merge(b, a)                                       # and nothing comes back
    assert texts(b) == ["Drives a Polo"]
    memories.add(a, "Plays chess")
    memories.add(b, "plays chess!")
    memories.merge(a, b)
    assert len(texts(a)) == 2
    memories.remove(b, [r["id"] for r in memories.rows(b) if "chess" in r["text"]])
    memories.set_prefs(b, {"use": False})
    memories.merge(a, b)
    assert texts(a) == ["Drives a Polo"] and not memories.prefs(a)["use"], "turned off stays off"
    a.close(), b.close()


def test_a_database_from_an_earlier_build_gets_the_cues(tmp_path):
    s = Store(tmp_path / "a.db")
    s.conn.executescript("DROP TABLE memories;" + memories.SCHEMA.replace(",\n    cues TEXT NOT NULL DEFAULT ''", ""))
    s.close()
    old = Store(tmp_path / "a.db")
    new = Store(tmp_path / "b.db")
    assert memories.add(old, "Likes tea", cues="drink")[0]["cues"] == "drink"
    old.conn.execute("ALTER TABLE memories DROP COLUMN cues")
    memories.merge(new, old)
    assert texts(new) == ["Likes tea"]
    old.close(), new.close()


def test_the_switches(store):
    assert memories.prefs(store) == {"use": True, "learn": True, "diary": False}
    assert memories.set_prefs(store, {"use": False, "diary": 1, "nonsense": True}) == {"use": False, "learn": False, "diary": False}
    assert memories.prefs(store)["use"] is False
    assert memories.set_prefs(store, {"use": True}) == {"use": True, "learn": True, "diary": True}, "as they were"
