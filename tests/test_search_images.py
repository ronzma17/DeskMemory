"""Sighting identity, matching screenshots and uncertain OCR code suggestions."""
import pytest
from test_smart_storage import OLD, api  # noqa: F401

from deskmemory import code_search
from deskmemory.web import hit_json, with_near


T = OLD.timestamp()


def shot(api, offset, image="", title="Invoice", text="Total 123", app="Calc"):
    return api.store.add(ts=T + offset, image_path=image, window_title=title,
                         text=text, app=app, dhash="0", size=(10, 10))


@pytest.mark.parametrize("latest", ["", "new.preview.jpg.enc", "new.detail.preview.dmr.enc"])
def test_latest_text_and_matching_key_image_beat_unrelated_nearest_picture(api, latest):
    old = shot(api, 0, "first.thumb.jpg.enc", text="Total draft")
    shot(api, 10, "different.jpg.enc", title="Unrelated window", text="Total 500")
    shot(api, 19, "unrelated.jpg.enc", text="No matching text")
    new = shot(api, 20, latest, text="Total sent")
    result, = api.search("Total")["hits"]
    assert (result["id"], result["ts"], result["last_ts"], result["frames"]) == (new, T, T + 20, 3)
    assert result["snippet"] == "[Total] sent" and result["title"] == "Invoice"
    assert result["image"] == ("preview" if latest else "")
    assert {"id": old, "ts": T, "matched": True, "image": "key", "title": "Invoice"}.items() <= result["near"].items()


def test_only_matching_screens_in_group_can_be_alternates(api):
    shot(api, -620, "old.jpg.enc")
    first = shot(api, 0, "first.detail.preview.dmr.enc", title="Original")
    shot(api, 10, "middle.preview.jpg.enc")
    shot(api, 15, "unrelated.jpg.enc", text="Different")
    new = shot(api, 20, "latest.preview.jpg.enc")
    hit, = api.search("Total")["hits"][:1]
    assert hit["id"] == new and hit["near"]["id"] == first
    assert hit["near"]["title"] == "Original" and hit["near"]["image"] == "preview"
    bounded, = api.store.search("Total", since=T + 1)
    assert bounded.id == new and bounded.match_image is None  # latest wins a tie
    shot(api, 21, "other.jpg.enc", app="Mail")
    last = shot(api, 22)
    result = api.search("Total")["hits"][0]
    assert result["id"] == last and not result["near"].get("matched")  # prior group


def test_kept_native_still_wins_and_near_fallback_stays_distinct(api):
    first = shot(api, 0, "first.jpg.enc")
    latest = shot(api, 1, "new.jpg.enc")
    hit, = api.search("Total")["hits"]
    assert hit["id"] == latest and "near" not in hit
    with api.store.conn:
        api.store.conn.execute("UPDATE captures SET image_path='' WHERE id IN (?,?)", (first, latest))
    preview = shot(api, 2, "different.preview.jpg.enc", text="Not a match")
    hit, = api.search("Total")["hits"]
    assert hit["near"] == {"id": preview, "ts": T + 2}
    matching = shot(api, .5, "real.preview.jpg.enc")
    hit, = api.search("Total")["hits"]
    assert hit["near"]["matched"] and hit["near"]["id"] == matching


def test_dense_multiline_hits_batch_both_snippets_and_nearby_fallbacks(api):
    store = api.store
    for i in range(100):
        image = "retained.jpg.enc" if i % 2 else ""
        title = f"Office {i}"
        for j in range(4):
            shot(api, i * 20 + j, image if j == 0 else "", title=title,
                 text=f"Item {i}\nItem {j} amount\nItem code", app="Calc" if i % 2 else "Mail")
        shot(api, i * 20 + 4, "other.jpg.enc", title=title, text="different",
             app="Calc" if i % 2 else "Mail")
    queries = []
    store.conn.set_trace_callback(queries.append)
    try:
        hits = store.search("Item", limit=100)
        with_near(store.conn, [hit_json(hit) for hit in hits])
    finally:
        store.conn.set_trace_callback(None)
    assert len(hits) == 100 and all(hit.frames == 4 and "[Item]" in hit.snippet for hit in hits)
    assert sum(hit.match_image is not None for hit in hits) == 50
    assert len([s for s in queries if s.startswith(("SELECT ", "WITH "))]) <= 10      # one pack and the newest rows


def test_fallback_matches_separate_from_exact_records_and_timelines(api, monkeypatch):
    q = "CMAU1234567"
    actual = "CMAU I234567"
    first = shot(api, 0, "first.jpg.enc", text=actual)
    last = shot(api, 10, text=actual)
    shot(api, 20, "wrong.jpg.enc", text=actual + "99")
    results = api.search(q)
    assert results["hits"] == []
    candidate, = results["suggestions"]
    assert candidate["suggestion"] == actual and candidate["snippet"] == f"[{actual}]"
    assert candidate["id"] == last and candidate["near"]["id"] == first
    assert api.store.search(q) == []  # no uncertain evidence in ordinary searches
    assert api.day_find(OLD.date().isoformat(), q)["hits"] == []
    monkeypatch.setattr(code_search, "suggest", lambda *a, **k: pytest.fail("unnecessary fallback"))
    exact = shot(api, 30, text=q)
    results = api.search(q)
    assert results["suggestions"] == [] and [h["id"] for h in results["hits"]] == [exact]
