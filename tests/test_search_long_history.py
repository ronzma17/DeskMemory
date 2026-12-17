"""Search results over synthetic, overlapping histories. No desktop capture required."""
from datetime import datetime

import pytest

from deskmemory.store import Store


@pytest.fixture
def history(tmp_path):
    store = Store(tmp_path / "history.db", key=bytes(range(32)))
    try:
        yield store
    finally:
        store.close()


NOON = datetime(2026, 2, 12, 12).timestamp()


def shot(store, seconds, label, app="Mail", text="invoice"):
    return store.add(ts=NOON + seconds, app=app, window_title=label,
                     image_path=f"{label}.jpg", text=text, dhash="0", size=(100, 100))


def test_switching_apps_then_returning_keeps_each_visit(history):
    apps = ["Mail", "Browser", "Sheets", "Browser", "Mail"]
    ids = [shot(history, i * 5, str(i), app) for i, app in enumerate(apps)]
    hits = history.search("invoice")
    assert [h.id for h in hits] == ids[::-1]
    assert [h.app for h in hits] == apps[::-1]
    assert all(h.frames == 1 for h in hits)


def test_local_midnight_splits_sightings_even_one_second_apart(history):
    midnight = datetime(2026, 2, 13).timestamp() - NOON
    yesterday = shot(history, midnight - 1, "yesterday")
    today = shot(history, midnight, "today")
    assert [h.id for h in history.search("invoice")] == [today, yesterday]


def test_five_minute_chain_does_not_extend_sighting_past_ten_minutes(history):
    for minute in range(0, 30, 5):
        shot(history, minute * 60, str(minute))
    hits = history.search("invoice")
    assert [(h.ts - NOON, h.last_ts - NOON, h.frames) for h in hits] == [
        (15 * 60, 25 * 60, 3), (0, 10 * 60, 3)]


def test_exact_ten_minute_gap_is_inclusive(history):
    shot(history, 0, "first")
    shot(history, 600, "second")
    shot(history, 1200.25, "third")
    assert [h.frames for h in history.search("invoice")] == [1, 2]


def test_preview_uses_latest_matching_shot_even_after_importing_an_older_one(history):
    newest = shot(history, 60, "new", text="invoice delivered")
    shot(history, 30, "imported", text="invoice in transit")
    shot(history, 90, "unrelated", text="tickets")
    hit, = history.search("invoice")
    assert (hit.ts, hit.last_ts, hit.frames) == (NOON + 30, NOON + 60, 2)
    assert (hit.id, hit.image_path, hit.window_title) == (newest, "new.jpg", "new")
    assert "[invoice]" in hit.snippet and "delivered" in hit.snippet


def test_same_timestamp_multi_line_matches_count_each_capture_once(history):
    text = "invoice draft\ninvoice draft\ninvoice total\ninvoice notes"
    shot(history, 0, "first", text=text)
    last = shot(history, 0, "second", text=text)
    hit, = history.search("invoice")
    assert (hit.id, hit.frames) == (last, 2)


@pytest.mark.parametrize("query", ["订单", "资料编号"])
def test_filter_before_grouping_and_break_ties_by_capture_id(history, query):
    text = "订单资料编号\n订单资料编号副本"
    shot(history, -0.25, "before", text=text)
    first = shot(history, 0, "start", text=text)
    second = shot(history, 0, "next", "Sheets", text)
    third = shot(history, 0, "last", "Browser", text)
    shot(history, 1, "end", "Browser", text)
    hits = history.search(query, since=NOON, until=NOON + 1)
    assert [(h.id, h.frames) for h in hits] == [(third, 1), (second, 1), (first, 1)]
    assert [h.id for h in history.search(query, since=NOON, until=NOON + 1, limit=2)] == [
        third, second]


def test_limit_counts_complete_recent_sightings_not_rows_or_captures(history):
    latest = []
    for i in range(120):
        app = "Mail" if i % 2 else "Browser"
        for frame in range(3):
            label = f"record-{i}-{frame}"
            cid = shot(history, 20 * i + frame, label, app,
                       f"订单资料编号 {label}\n订单资料编号 附件 {label}\n订单资料编号")
        latest.append(cid)
    # Older history imported last must not displace the latest results.
    shot(history, -3600, "old", text="订单资料编号")
    for query in ("订单", "资料编号"):
        hits = history.search(query, limit=50)
        assert [h.id for h in hits] == latest[-50:][::-1]
        assert all(h.frames == 3 and h.last_ts - h.ts == 2 for h in hits)
        assert [h.id for h in history.search(query, limit=1)] == [latest[-1]]
        assert history.search(query, limit=0) == []


def test_rare_query_reaches_older_history_after_many_unrelated_captures(history):
    original = shot(history, 0, "first", text="报价 quote-A")
    latest = shot(history, 1, "revised", text="报价 quote-B")
    for i in range(300):
        shot(history, 2 + i, f"newer-{i}", text="unrelated")
    for query in ("报价", "quote"):
        hit, = history.search(query, limit=1)
        assert (hit.id, hit.frames) == (latest, 2)
        assert [h.id for h in history.search(query, until=NOON + 1)] == [original]
        assert history.search(query, since=NOON + 2) == []


def test_frequent_text_window_counts_distinct_frames_and_keeps_same_second_order(history):
    # Two identical OCR layouts per second. Only two unique lines across all
    # 600 captures, yet 1,000 matching line-to-frame links inside this window.
    text = "订单资料编号 A\n订单资料编号 B\n订单资料编号 B"
    ids = []
    for second in range(300):
        app = "Browser" if second < 150 else "Mail"
        shot(history, second, f"{second}-a", app, text)
        ids.append(shot(history, second, f"{second}-b", app, text))
    for query in ("订单", "资料编号"):
        hits = history.search(query, since=NOON + 25, until=NOON + 275)
        assert [(h.id, h.ts - NOON, h.last_ts - NOON, h.frames) for h in hits] == [
            (ids[274], 150, 274, 250), (ids[149], 25, 149, 250)]
