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


@pytest.mark.parametrize("query", ["Total", "订单"])
def test_single_line_runs_match_the_regular_scan_at_every_boundary(history, monkeypatch, query):
    # A label on every screen for months has too many links to follow at once.
    monkeypatch.setattr("deskmemory.store._FEW_LINKS", 0)
    # At five-second intervals a ten-minute sighting has 121 frames,
    # including the first and the last. Insert real shared OCR links.
    start = MIDNIGHT - 1800.25
    shot(history, start)
    with history.conn:
        history.conn.executemany(
            "INSERT INTO captures(id,ts,image_path,dhash,app,window_title) VALUES(?,?,?,'0',?,?)",
            ((i+1, start + i * 5, f"{i}.webp.enc" if i % 4 == 0 else "",
              "Sheet", "Grid") for i in range(1, 1000)))
        history.conn.execute("INSERT INTO capture_lines SELECT l.id,c.id FROM lines l "
                             "CROSS JOIN captures c WHERE c.id>1")
        # The latest runs can be summarized. The next contains an app
        # switch with tied timestamps and a preview before a better image.
        history.conn.execute("UPDATE captures SET app='Mail',ts=ts+5 WHERE id=691")
        history.conn.execute("UPDATE captures SET image_path='a.preview.webp.enc' WHERE id=757")
        history.conn.execute("UPDATE captures SET window_title='Other' WHERE id=753")
    shot(history, start + 9000, text="unrelated")
    summaries = []
    aggregate = history._single_runs

    def observe(*args):
        hits, hi = aggregate(*args)
        summaries.append(len(hits))
        return hits, hi

    monkeypatch.setattr(history, "_single_runs", observe)
    actual = history.search(query, 24)
    assert summaries == [2]
    assert actual[0].frames == 121 and actual[0].id == 1000
    assert actual[0].match_image.id == 997
    assert any(hit.app == "Mail" for hit in actual)
    assert history.search(query, 1) == actual[:1]
    bounds = dict(since=start + 910*5, until=start + 990*5)
    limited = history.search(query, **bounds)
    assert len(limited) == 1 and limited[0].frames == 80

    def ordinary(clause, lid, lo, hi, limit):
        return [], hi

    with monkeypatch.context() as check:
        check.setattr(history, "_single_runs", ordinary)
        assert history.search(query, 24) == actual
        assert history.search(query, **bounds) == limited

    with history.conn:
        history.conn.execute("UPDATE captures SET image_path='',app=NULL,window_title=NULL WHERE id>=800")
    text_only = history.search(query, 1)
    assert summaries[-1] == 1
    assert text_only[0].app == "" and text_only[0].match_image is None
    monkeypatch.setattr(history, "_single_runs", ordinary)
    assert history.search(query, 1) == text_only
