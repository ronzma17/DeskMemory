"""Which line of text was on which screenshot, packed (links.py): nothing gets lost, whatever is
deleted or added, and a search finds what reading everything finds."""
import math
import random
from bisect import bisect_left
from contextlib import closing
from datetime import date

import pytest
import sqlcipher3

from deskmemory import links, store as store_module
from deskmemory.crypto import db_key_pragma
from deskmemory.store import MatchImage, Store, _image_rank
from deskmemory.textnorm import normalize

KEY = bytes(range(32))
NOON = 1_770_897_600.0
PIECES = ["ab", "AB", "é", "É", "я", "Я", "发票", "订单", "提", "1", "2", " ", "%", "_", '"', "'", "x", "ß", "ς", "Σ"]


@pytest.fixture
def tiny(monkeypatch):
    """Packs of 8, so that a few dozen screenshots make several."""
    monkeypatch.setattr(links, "SIZE", 8)
    monkeypatch.setattr(links, "GROUP", 2)
    monkeypatch.setattr(links, "_OPEN", 2)


@pytest.fixture
def history(tmp_path, tiny):
    with closing(Store(tmp_path / "history.db", key=KEY)) as store:
        yield store


def shot(store, second, *lines, app="Mail", title="", path=""):
    return store.add(ts=NOON + second, app=app, window_title=title, image_path=path, text="\n".join(lines), dhash="0", size=(9, 9))


def used_lines(store):
    """Every line some screenshot shows, and that nothing else is stored."""
    ids = [i for (i,) in store.conn.execute("SELECT id FROM captures")]
    shown = {line for lines in store.links.texts(ids).values() for line in lines}
    assert shown == set(store.conn.execute("SELECT id, text FROM lines"))
    assert sum(map(len, store.links.many(ids).values())) == store.links.count()
    with store.conn:
        store.conn.execute("INSERT INTO lines_fts(lines_fts, rank) VALUES('integrity-check', 1)")
    return {text for _, text in shown}


def test_a_pack_gives_back_what_went_in():
    r = random.Random(1)
    for n, lines in ((0, 5), (1, 1), (300, 40), (20_000, 900), (256 * 30, 30)):
        start = 256 * r.randrange(1000)
        ids = r.sample(range(1, 2**31), lines)
        rows = {(r.choice(ids), start + r.randrange(256)) for _ in range(n)} if n < 256 * 30 or lines > 30 else {
            (i, start + k) for i in ids for k in range(256)}
        pack = links.Pack.load(start, links.Pack.of(start, rows).dump())
        assert set(pack.rows()) == rows and pack.count() == (len(rows), sum(line for line, _ in rows))
        shots = {start + k: sorted(line for line, cid in rows if cid == start + k) for k in range(256)}
        assert all(pack.lines(cid) == expected for cid, expected in shots.items())
        some = sorted(r.sample(pack.ids, len(pack.ids) // 3))
        assert pack.first_of([bisect_left(pack.ids, line) for line in some]) == {
            cid: min(both) for cid, on in shots.items() if (both := set(on) & set(some))}
        gone = set(r.sample(range(start, start + 256), 100))
        left, lost = pack.without(gone)
        assert set(left.rows()) == {(line, cid) for line, cid in rows if cid not in gone}
        assert sorted(left.ids + lost) == pack.ids and set(left.ids) == {line for line, _ in left.rows()}
    with pytest.raises(ValueError):
        links.Pack.load(0, links.zlib.compress(b"x" * 35))


def test_a_long_day_takes_a_few_bytes_each(tmp_path):
    with closing(Store(tmp_path / "history.db", key=KEY)) as store:
        page = [f"line {i} of the document" for i in range(150)]
        for i in range(270):
            page[i % 150] = f"edited {i}"
            shot(store, i * 5, *page)
        assert [number for number, *_ in store.links.contents()] == [0] and store.links.count() == 270 * 150
        assert store.conn.execute("SELECT length(data) FROM link_packs").fetchone()[0] < 256 * 30
        assert store.conn.execute("SELECT count(DISTINCT capture_id) FROM links").fetchone()[0] == 270 - 255
        assert store.capture_text(100) == "\n".join(text for _, text in store.links.texts([100])[100])
        assert sum(h.frames for h in store.search("edited 77")) == 150


def read(store):
    """Everything there is, by the simplest means."""
    texts = store.links.texts([i for (i,) in store.conn.execute("SELECT id FROM captures")])
    return [(cid, ts, app or "", path, title or "", texts[cid]) for cid, ts, app, path, title in store.conn.execute(
        "SELECT id, ts, app, image_path, window_title FROM captures ORDER BY ts DESC, id DESC")]


def plain_search(everything, query, limit, since, until, group):
    """What Store.search promises, from reading it all."""
    fold = store_module._folded if len(query) > 2 else lambda s: "".join(c.lower() if c.isascii() else c for c in s)
    found = []
    for cid, ts, app, path, title, lines in everything:
        line = next((text for _, text in lines if fold(query) in fold(text)), None)
        if line is None or not since <= ts < until:
            continue
        hit = found[-1] if found else None
        if (group and hit and hit["app"] == app and hit["last"] - ts <= store_module.EPISODE_GAP_SEC
                and date.fromtimestamp(ts) == date.fromtimestamp(hit["last"])):
            hit["first"], hit["frames"] = ts, hit["frames"] + 1
            hit["pictures"].append((path, title == hit["title"], MatchImage(cid, ts, path, title)))
        else:
            found.append(dict(id=cid, last=ts, first=ts, app=app, title=title, line=line, frames=1, path=path, pictures=[]))
    out = []
    for hit in found[:limit]:
        best, picture = (_image_rank(hit["path"]), True), None
        for path, same, image in hit["pictures"]:
            if path and (_image_rank(path), same) > best:
                best, picture = (_image_rank(path), same), image
        out.append((hit["id"], hit["first"], hit["last"], hit["frames"], hit["app"], hit["title"],
                    store_module.make_snippet(hit["line"], query), picture))
    return out


@pytest.mark.parametrize("seed", range(8))
def test_searches_find_what_reading_everything_finds(tmp_path, tiny, monkeypatch, seed):
    r = random.Random(seed)
    monkeypatch.setattr(store_module, "_MANY_LINES", r.choice((2, 20, 4000)))
    monkeypatch.setattr(store_module, "_RECENT_PACKS", r.choice((0, 1, 4)))
    monkeypatch.setattr(store_module, "_SOME_LINKS", r.choice((5, 60_000)))
    def text():
        return "".join(r.choices(PIECES, k=r.randint(1, 8)))
    with closing(Store(tmp_path / "history.db", key=KEY)) as store:
        pool, second = [text() for _ in range(30)], 40_000
        for part in range(3):
            for _ in range(60):
                second += r.choice((0, 5, 5, 30, 700))
                pool[r.randrange(30)] = text()
                # Some come in later than they happened: from another computer.
                shot(store, second if r.random() < .9 else second - r.randint(1, 80_000), *r.sample(pool, r.randint(0, 9)), text(),
                     app=r.choice(("Mail", "Calc")), title=r.choice(("a", "b")), path=r.choice(("", "a.webp.enc", "a.preview.webp.enc")))
            store.delete_captures(r.sample([i for (i,) in store.conn.execute("SELECT id FROM captures")], r.choice((1, 9, 40))))
            used_lines(store)
            everything = read(store)
            for _ in range(40):
                line = r.choice([text for row in everything for _, text in row[5]] or ["x"])
                at = r.randrange(len(line))
                query = normalize(line[at:at + r.randint(1, 9)]).strip()
                query = query.swapcase() if r.random() < .3 and len(query.swapcase()) == len(query) else query
                limit, group = r.choice((1, 4, 1000)), r.random() < .8
                since, until = sorted(NOON + r.uniform(-50_000, second) for _ in range(2)) if r.random() < .5 else (-math.inf, math.inf)
                if query:
                    hits = store.search(query, limit, since, until, group_episodes=group)
                    assert [(h.id, h.ts, h.last_ts, h.frames, h.app, h.window_title, h.snippet, h.match_image) for h in hits] \
                        == plain_search(everything, query, limit, since, until, group), (query, limit, since, until, group)
                    assert not store.conn.in_transaction


def test_a_connection_notices_what_another_one_packed_and_deleted(history):
    ids = [shot(history, i, "menu", f"page {i}") for i in range(20)]
    with closing(Store(history.db_path, key=KEY)) as other:
        assert [h.frames for h in other.search("menu")] == [20]
        assert other.capture_text(ids[3]) == "menu\npage 3"
        history.delete_captures([ids[3], ids[19]])
        assert other.capture_text(ids[3]) == "" and [h.frames for h in other.search("menu")] == [18]
        assert not other.search("page 3") and not other.search("page 19") and other.search("page 4")
        for i in range(20, 60):
            shot(history, i, "menu", f"page {i}")
        assert [h.frames for h in other.search("menu")] == [58] and other.capture_text(ids[10]) == "menu\npage 10"


def test_a_deletion_that_fails_changes_nothing(history, monkeypatch):
    ids = [shot(history, i, "menu", f"page {i}") for i in range(30)]
    before = history.links.texts(ids)

    def broken():
        assert history.links.texts([ids[2]]) == {ids[2]: []}      # it reads the unfinished state, and keeps it for a while
        raise RuntimeError("stopped")
    with monkeypatch.context() as patch:
        patch.setattr(history, "prune_references", broken)
        with pytest.raises(RuntimeError):
            history.delete_captures(ids[:12])
    assert history.links.texts(ids) == before
    with closing(Store(history.db_path, key=KEY)) as other:
        other.delete_captures([ids[2]])
    assert history.capture_text(ids[2]) == "" and history.capture_text(ids[3]) == "menu\npage 3"
    assert "page 2" not in used_lines(history)


def test_line_numbers_that_are_given_out_again_find_their_new_screenshots(history):
    ids = [shot(history, i, f"first {i}") for i in range(16)]
    history.delete_captures(ids[8:])                             # the highest lines go, and their numbers come back
    assert history.conn.execute("SELECT max(id) FROM lines").fetchone()[0] == 8
    later = [shot(history, 1000 + i, f"second {i}") for i in range(30)]
    assert [h.id for h in history.search("second 1", limit=99, group_episodes=False)] == [later[i] for i in (*range(19, 9, -1), 1)]
    assert history.search("first 7")[0].id == ids[7] and not history.search("first 8")
    used_lines(history)


def test_everything_deleted_and_started_again(history):
    for i in range(30):
        shot(history, i, "menu", f"old {i}")
    history.delete_everything()
    assert history.links.count() == 0 and not history.search("menu")
    new = [shot(history, 100 + i, "menu", f"new {i}") for i in range(30)]
    assert new[0] == 31 and [h.frames for h in history.search("menu")] == [30]
    assert len(history.links.contents()) >= 3 and history.capture_text(new[0]) == "menu\nnew 0"
    assert used_lines(history) == {"menu"} | {f"new {i}" for i in range(30)}


def test_reading_every_line_again_packs_it_again(history):
    ids = [shot(history, i, "menu", f"page {i}", f"Page {i}") for i in range(30)]
    before = [history.capture_text(i) for i in ids]
    assert history.rebuild_text() == 30
    assert [history.capture_text(i) for i in ids] == before and len(history.links.contents()) == 3
    assert [h.frames for h in history.search("menu")] == [30]


def test_a_link_to_a_line_that_is_gone_breaks_nothing(history, monkeypatch):
    monkeypatch.setattr(store_module, "_MANY_LINES", 2)
    monkeypatch.setattr(store_module, "_RECENT_PACKS", 0)
    for i in range(40):
        if i == 3:
            with history.conn:
                history.conn.execute("INSERT INTO links (line_id, capture_id) VALUES (900, 2)")
        shot(history, i, "menu", f"page {i}")
    assert history.capture_text(2) == "menu\npage 1"
    assert [h.frames for h in history.search("menu", 99)] == [40] and history.search("page", 99)[0].frames == 40
    history.delete_captures([2])
    assert not history.search("page 1", since=NOON + 1, until=NOON + 2) and history.search("menu", 99)[0].frames == 39


def test_a_screenshot_is_saved_even_if_packing_fails(history, monkeypatch):
    with monkeypatch.context() as patch:
        def full(self):
            raise sqlcipher3.OperationalError("database or disk is full")
        patch.setattr(links.Links, "pack_one", full)
        ids = [shot(history, i, "menu", f"page {i}") for i in range(20)]
    assert not history.links.contents() and history.search("menu")[0].frames == 20
    ids.append(shot(history, 20, "menu"))
    assert len(history.links.contents()) == 2 and history.search("menu")[0].frames == 21
    assert history.capture_text(ids[5]) == "menu\npage 5"


def test_an_older_version_stops_before_it_can_misread_a_packed_history(history):
    """Since 11-10 every version creates this index when it opens a history."""
    for i in range(20):
        shot(history, i, "menu")
    old = sqlcipher3.connect(str(history.db_path))
    try:
        old.execute(db_key_pragma(KEY))
        with pytest.raises(sqlcipher3.OperationalError, match="views may not be indexed"):
            old.executescript(store_module.SCHEMA + store_module.OLDER)
        with pytest.raises(sqlcipher3.OperationalError):       # and one that has it open already
            old.execute("SELECT line_id FROM capture_lines WHERE capture_id = 1").fetchall()
    finally:
        old.close()
    assert history.search("menu")[0].frames == 20
