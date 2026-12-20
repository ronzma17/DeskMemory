"""Dense searches must retain the same groups, thumbnails and text as sparse ones."""
from datetime import datetime

import pytest

from deskmemory.store import Store
from deskmemory.textnorm import normalize


MIDNIGHT = datetime(2026, 2, 12).timestamp()


@pytest.fixture
def history(tmp_path):
    store = Store(tmp_path / "history.db", key=bytes(range(32)))
    try:
        yield store
    finally:
        store.close()


def shot(store, ts, text="Total 订单", *, title="Grid", path=""):
    return store.add(ts=ts, image_path=path, app="Sheet", window_title=title,
                     dhash="0", size=(10, 10), text=text)


@pytest.mark.parametrize("query", ["Total", "订单"])
def test_one_repeated_line_keeps_latest_identity_and_exact_day_bounds(history, query):
    before = shot(history, MIDNIGHT - 0.125, path="before.jpg")
    first = shot(history, MIDNIGHT, path="same-title.webp.enc")
    shot(history, MIDNIGHT + 0.1, title="Other", path="other.jpg")
    for i in range(767):
        shot(history, MIDNIGHT + 1 + i / 4)
    latest = shot(history, MIDNIGHT + 600)
    shot(history, MIDNIGHT + 600, text="unrelated", path="wrong.jpg")
    shot(history, MIDNIGHT + 601, path="outside.jpg")

    current, previous = history.search(query, until=MIDNIGHT + 601)
    assert (current.id, current.ts, current.frames) == (latest, MIDNIGHT, 770)
    assert current.match_image.id == first
    assert previous.id == before
    hit, = history.search(query, since=MIDNIGHT + 1, until=MIDNIGHT + 601, limit=1)
    assert hit.frames == 768 and hit.match_image is None
    assert not history.conn.in_transaction


@pytest.mark.parametrize("query", ["Total", "订单"])
def test_repeated_first_line_cannot_hide_a_second_match_beyond_the_probe(history, query):
    for _ in range(775):
        shot(history, MIDNIGHT, path="same.jpg")
    # The initial link probe contains only the recurring first line.
    other = shot(history, MIDNIGHT + 800, text="Total 订单 changed", path="actual.jpg")
    shot(history, MIDNIGHT + 801, text="a different screen", path="wrong.jpg")
    hit, = history.search(query, limit=1)
    assert hit.id == other and hit.frames == 1 and "changed" in hit.snippet

    # Both OCR lines now match one capture. The lowest matching line ID
    # supplies its snippet, independent of text order within that capture.
    latest = shot(history, MIDNIGHT + 802, text="Total 订单 changed\nTotal 订单")
    hit, = history.search(query, limit=1)
    assert hit.id == latest and hit.frames == 2 and "changed" not in hit.snippet
    assert hit.match_image.id == other

    # A verified spelling restricts the candidate lines even on dense histories.
    lid, = history.conn.execute("SELECT id FROM lines WHERE text=?", (normalize("Total 订单"),)).fetchone()
    restricted, = history.search(query, line_ids=(lid,), limit=1)
    assert restricted.id == latest and restricted.frames == 1 and restricted.match_image is None


def test_snippet_and_capture_share_snapshot_during_cleanup(history):
    cid = shot(history, MIDNIGHT)
    writer = Store(history.db_path, key=history.key)
    actions = []

    def concurrent_cleanup(statement):
        if statement.startswith("SELECT id, text FROM lines WHERE id IN") and not actions:
            writer.delete_captures([cid])
            shot(writer, MIDNIGHT, text="New unrelated text")
            actions.append("committed")

    history.conn.set_trace_callback(concurrent_cleanup)
    try:
        hit, = history.search("Total")
        assert actions == ["committed"]
        assert hit.id == cid and "[Total]" in hit.snippet
        assert not history.conn.in_transaction
        assert history.search("Total") == []
        assert len(history.search("unrelated")) == 1
    finally:
        history.conn.set_trace_callback(None)
        writer.close()


def test_failed_search_releases_owned_snapshot_only(history, monkeypatch):
    shot(history, MIDNIGHT)

    def fail(*args):
        raise RuntimeError("snippet failed")

    monkeypatch.setattr("deskmemory.store.make_snippet", fail)
    with pytest.raises(RuntimeError, match="snippet failed"):
        history.search("Total")
    assert not history.conn.in_transaction
    history.conn.execute("BEGIN")
    with pytest.raises(RuntimeError, match="snippet failed"):
        history.search("Total")
    assert history.conn.in_transaction
    history.conn.rollback()
