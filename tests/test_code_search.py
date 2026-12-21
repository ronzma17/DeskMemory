"""Synthetic SQLCipher histories. A suggested spelling must come from the index."""
from pathlib import Path

import pytest

from deskmemory.code_search import iso6346_valid, suggest
from deskmemory.store import Store


@pytest.fixture
def history(tmp_path: Path):
    store = Store(tmp_path / "codes.db", key=bytes(range(32)))
    try:
        yield store
    finally:
        store.close()


def add(history, text, ts=1700000000, image="shot.webp.enc"):
    return history.add(ts=ts, image_path=image, dhash="0", app="Mail",
                       window_title="Inbox", size=(200, 100), text=text)


@pytest.mark.parametrize("token", ["CSQU3054383", "mscu 663987-0", "CMAU1234564"])
def test_container_check_including_zero(token):
    assert iso6346_valid(token)


@pytest.mark.parametrize("token", ["", "CSQU3054384", "CSQA3054383", "MSCU663987", "CSQU3O54383"])
def test_malformed_and_invalid_checks(token):
    assert not iso6346_valid(token)


@pytest.mark.parametrize(("typed", "recorded"), [
    ("CMAU1234567", "CMAU I234567"),
    ("CMAU I234567", "CMAU1234567"),
    ("CSQU3054383", "CSQU 3O5438-3"),
    ("CSQU3O54383", "CSQU3054383"),
    ("ＲＥＦ１２３４５６７", "REF-l234567"),
    ("CMAU1234567", "CMAU-123456-7"),
    ("CMAU-1234567", "CMAU1234567"),
    ("INV1234567", "inv_1234567"),
    ("12345670", "1234567O"),
    ("CSQU3054383", "CSQU3094383"),  # unique serial typo with check
    ("CMAU1234567", "C M A U 1 2 3 4 5 6 7"),
])
def test_recorded_token_not_synthesized(history, typed, recorded):
    cid = add(history, f"SHIPPED order {recorded} 货物")
    assert not history.search(typed)
    before = history.conn.total_changes
    (actual, hit), = suggest(history, typed)
    assert actual == recorded
    assert f"[{recorded}]" in hit.snippet and hit.id == cid
    assert recorded in history.capture_text(cid)
    assert history.conn.total_changes == before and not history.conn.in_transaction


def test_no_probe_for_free_text_invalid_input_or_empty_date_range():
    for q in ("", "0", "hello123?_", "CMAU12", "NOTATRACKINGID", "123456",
              "12.345678", "OK 123\n456", "ABC' OR 1=1", "A123" * 1000):
        assert suggest(None, q) == []
    assert suggest(None, "CSQU3054383", since=1000, until=1000) == []
    assert suggest(None, "CSQU3054383", limit=0) == []


def test_no_number_neighbor_or_multiple_substitutions(history):
    assert not suggest(history, "ABC1234567")
    for value in ("ABC1234568", "ABCIZ34567", "ABC12345", "ABCX234567", "ABC-12345678"):
        add(history, value)
    assert not suggest(history, "ABC1234567")
    assert not suggest(history, "1234560")


def test_do_not_replace_a_mistyped_serial_with_a_real_neighbor(history):
    add(history, "CMAU-0080000")
    assert iso6346_valid("CMAU-0080000")
    assert not suggest(history, "CMAU0000000")


def test_reject_ambiguous_checksum_only_suggestions(history):
    add(history, "CSQU3094383")
    add(history, "CSQU3054389")  # altered check digit cannot establish a match
    add(history, "CSQU3074383")
    assert not suggest(history, "CSQU3054383")
    add(history, "CSQU3O54383")
    assert [token for token, hit in suggest(history, "CSQU3054383")] == ["CSQU3O54383"]


def test_candidates_use_checked_lines_only_and_respect_dates(history):
    valid = add(history, "CSQU3054383", 1700000000)
    recent = add(history, "CSQU3054383", 1700000050, image="")
    add(history, "XCSQU3054383", 1700000060)
    add(history, "CSQU30543839", 1700000070)
    other = add(history, "CSQU3054383", 1700000800)
    q = "CSQU3O54383"
    results = suggest(history, q)
    assert [(h.id, h.frames) for _, h in results] == [(other, 1), (recent, 2)]
    assert results[1][1].match_image.id == valid
    assert suggest(history, q, limit=1) == results[:1]
    assert suggest(history, q, since=1700000000, until=1700000800) == results[1:]
    assert not suggest(history, q, since=1700000051, until=1700000800)


def test_rank_and_collapse_multiple_spellings_on_a_frame(history):
    first = add(history, "CSQU3054383", 1700000000)
    second = add(history, "CSQU3O543B3", 1700000800)
    third = add(history, "CSQU-3O54383\nCSQU3O543B3", 1700001600)
    candidates = suggest(history, "CSQU3O54383")
    assert [(actual, hit.id) for actual, hit in candidates] == [
        ("CSQU-3O54383", third), ("CSQU3054383", first), ("CSQU3O543B3", second)]


def test_shared_prefix_and_suffix_do_not_bury_older_id(history):
    oldest = add(history, "CMAU-0000000")
    for n in range(1, 211):
        add(history, f"CMAU-{n:04}000")
    (actual, hit), = suggest(history, "CMAU0000000")
    assert actual == "CMAU-0000000" and hit.id == oldest
