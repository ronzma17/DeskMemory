"""Selection only. Protection and filesystem checks belong to the retention planner."""
from __future__ import annotations

import sqlite3

import pytest

from deskmemory import keyframes
from deskmemory.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "screenmemory.db", bytes(range(32)))
    try:
        yield s
    finally:
        s.close()


def frame(store, ts, text="", title="Sheet", cost=100_000, dhash="0" * 64):
    app = "editor"
    cid = store.add(ts=ts, image_path=f"shots/{ts}.webp.enc", dhash=dhash, app=app,
                    window_title=title, size=(3840, 2160), text=text)
    return cid, ts, app, title, dhash, cost


def test_change_at_end_of_dense_table_is_not_lost(store):
    body = "\n".join(f"Row {i}    ${i}.31" for i in range(160))
    frames = [frame(store, i, body + "\nTotal $" + amount)
              for i, amount in enumerate(("532.12", "532.13", "532.12", "532.12"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[1][0]}
    assert keyframes.select(store.conn, frames, 200_000) == {frames[0][0], frames[1][0]}


@pytest.mark.parametrize("alert", ["付款失败", "ERROR 409", "已确认", "Booking AB1234567", "2026/12/19"])
def test_brief_signal_over_idle_content(store, alert):
    frames = [frame(store, i, text) for i, text in enumerate(("Waiting", alert, "Waiting"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[1][0]}


def test_unread_badges_do_not_split_the_window_and_stable_edit_beats_draft(store):
    frames = [frame(store, i, text, title=f"({i}) Inbox") for i, text in enumerate(
        ("Draft", "Draft", "Shipping update ready", "Shipping update ready"))]
    assert keyframes.select(store.conn, frames, 100_000) == {frames[-1][0]}
    assert len(keyframes.select(store.conn, frames, 800_000)) == 2


def test_real_times_and_distinct_windows_keep_their_evidence(store):
    frames = [frame(store, 1, "Meeting 15:00"), frame(store, 2, "Meeting 16:00"),
              frame(store, 3, "Meeting 16:00", title="Other document")]
    assert keyframes.select(store.conn, frames, 300_000) == {r[0] for r in frames}


def test_stable_visual_reserve_and_legacy_hashes(store):
    frames = [frame(store, i, "\n".join(f"Order AB{i}{j:05}" for j in range(20)))
              for i in range(14)]
    slides = [frame(store, 20 + i, title="Slides", dhash=signature) for i, signature in enumerate(
        ("0" * 64, "0" * 63 + "1", "f" * 64, "f" * 63 + "e"))]
    ids = keyframes.select(store.conn, frames + slides, 1_700_000)
    assert len(ids & {x[0] for x in slides[:2]}) == len(ids & {x[0] for x in slides[2:]}) == 1
    assert len(ids) <= 17
    malformed = frame(store, 25, title="Old import", dhash="unknown")
    assert keyframes.select(store.conn, [malformed], 100_000) == {malformed[0]}


def test_one_busy_hour_does_not_crowd_out_a_later_window(store):
    rich = "\n".join(f"Invoice INC{i:06}" for i in range(60))
    frames = [frame(store, 10, rich, cost=120_000), frame(store, 20, "Summary", cost=90_000),
              frame(store, 1900, "Dispatch confirmation", cost=110_000)]
    # The first entry would leave insufficient space for the next half hour.
    assert keyframes.select(store.conn, frames, 200_000) == {frames[1][0], frames[2][0]}


def test_budget_and_read_only_contract(store):
    frames = [frame(store, i, f"CONFIRMED ${i}.01", cost=cost)
              for i, cost in enumerate((0, -20, 10_000, 20_000, 30_000, 100_000))]
    before = store.conn.total_changes
    for budget in (-100, 0, 9_999, 10_000, 39_999, 70_000):
        ids = keyframes.select(store.conn, frames, budget)
        assert ids == keyframes.select(store.conn, frames, budget)
        assert ids <= {x[0] for x in frames[2:]}
        assert sum(x[-1] for x in frames if x[0] in ids) <= max(budget, 0)
        assert bool(ids) == (budget >= 10_000)
    assert store.conn.total_changes == before


def test_large_batch_uses_bounded_queries_and_read_errors_propagate(store):
    frames = [frame(store, i, "Identical page") for i in range(270)]

    class CountQueries:
        queries = 0

        def execute(self, sql, args):
            self.queries += 1
            assert sql.lstrip().upper().startswith("SELECT ")
            assert len(args) <= 999
            return store.conn.execute(sql, args)

    counted = CountQueries()
    assert keyframes.select(counted, frames, 1_000_000) == {frames[0][0]}
    assert 1 <= counted.queries <= 3
    broken = sqlite3.connect(":memory:")
    try:
        with pytest.raises(sqlite3.OperationalError):
            keyframes.select(broken, frames, 1_000_000)
    finally:
        broken.close()
