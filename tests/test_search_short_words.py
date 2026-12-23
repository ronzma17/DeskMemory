"""One- and two-character searches: same results as reading every line, without doing so."""
import itertools
import random

import pytest

from deskmemory import store as store_module
from deskmemory.store import Store

NOON = 1_770_897_600.0
KEY = bytes(range(32))
FULL_SCAN = "SELECT id AS lid FROM lines WHERE text LIKE"


@pytest.fixture
def history(tmp_path):
    store = Store(tmp_path / "history.db", key=KEY)
    try:
        yield store
    finally:
        store.close()


def shot(store, second, *lines, app="Mail"):
    return store.add(ts=NOON + second, app=app, window_title="w", image_path="", text="\n".join(lines), dhash="0", size=(9, 9))


def statements(store, query, **kw):
    seen = []
    store.conn.set_trace_callback(seen.append)
    try:
        hits = store.search(query, **kw)
    finally:
        store.conn.set_trace_callback(None)
    return hits, seen


def view(hits):
    return [(h.id, h.ts, h.last_ts, h.frames, h.app, h.snippet) for h in hits]


@pytest.mark.parametrize("line, query", [
    ("发票", "发票"), ("电子发票", "发票"), ("发票已开", "发票"), ("请核对发票金额", "发票"), ("A票", "a票"), ("B2C 第3", "第3"),
    ("第3批", "第3"), ("Q3月", "3月"), ("12月", "2月"), ("金额:100元", "0元"), ("ハガキ", "ガキ"), ("서울", "서울"), ("發票", "发票"), ("王芳", "王芳")])
def test_word_is_found_wherever_it_stands_on_a_line(history, line, query):
    cid = shot(history, 0, line)
    shot(history, 900, "nothing here", "别的内容")
    hits, seen = statements(history, query)
    assert [h.id for h in hits] == [cid] and "[" in hits[0].snippet
    assert not any(FULL_SCAN in s for s in seen)


def test_older_history_gives_the_same_answers_before_and_after_its_index(tmp_path):
    store = Store(tmp_path / "old.db", key=KEY)
    r = random.Random(5)
    alphabet = "发票订单AB1 2元"
    for i in range(260):
        shot(store, i * 7, *("".join(r.choices(alphabet, k=r.randint(1, 6))) for _ in range(6)), app=r.choice(["Mail", "Calc"]))
    queries = ["".join(q) for n in (1, 2) for q in itertools.product("发票订A1元", repeat=n)]
    queries += [q.swapcase() for q in queries if "A" in q]
    indexed = {q: view(store.search(q, limit=500)) for q in queries}
    for table in store_module._SEARCHED:
        store.conn.execute(f"DROP INDEX idx_{table}_tail")
    store.close()

    older = Store(tmp_path / "old.db", key=KEY)   # a history from before this index: opening it changes nothing
    try:
        assert not older.has_word_ends()
        assert {q: view(older.search(q, limit=500)) for q in queries} == indexed
        assert older.index_word_ends() is True and older.index_word_ends() is False
        assert {q: view(older.search(q, limit=500)) for q in queries} == indexed
        everything = {i: t for i, t in older.conn.execute("SELECT id, text FROM lines")}
        for q in queries:      # and both are what reading every line finds
            frames = {c for c, l in older.conn.execute("SELECT capture_id, line_id FROM capture_lines") if q.lower() in everything[l].lower()}
            assert sum(h[3] for h in indexed[q]) == len(frames), q
    finally:
        older.close()


def test_forgotten_words_leave_the_index(history):
    gone = shot(history, 0, "合同 王芳", "王芳")
    kept = shot(history, 5, "合同")
    history.delete_captures([gone])
    assert history.search("王芳") == [] and [h.id for h in history.search("合同")] == [kept]
    ends = [t for t, in history.conn.execute(
        f"SELECT substr(text, -2) FROM lines INDEXED BY idx_lines_tail WHERE {store_module._ends_in_cjk('text')}")]
    assert ends == ["合同"]


def test_frequent_words_stop_at_the_newest_screens(history, monkeypatch):
    monkeypatch.setattr(store_module, "_MANY_LINES", 40)
    monkeypatch.setattr(store_module, "_FEW_LINKS", 20)
    monkeypatch.setattr(store_module, "_RECENT_FRAMES", 50)
    for i in range(900):
        shot(history, i * 20, f"发票 {i}", f"po {i}", app="Mail" if i // 3 % 2 else "Calc")
    for query in ("发票", "po", "票", "p", "发票 8"):
        expected = [h for h in history.search(query, limit=500)]
        hits, seen = statements(history, query, limit=5)
        assert view(hits) == view(expected[:5]) and all(h.frames for h in hits)
        if query in ("发票", "po"):
            gathering = [s for s in seen if "json_each" in s or "count(*)" in s]
            assert not gathering, "older history was read for a page of recent results"


@pytest.mark.parametrize("query", ["发票", "po", "invoice 7", "票"])
def test_words_only_seen_long_ago_are_reached_through_their_links(history, monkeypatch, query):
    monkeypatch.setattr(store_module, "_FEW_LINKS", 10)
    monkeypatch.setattr(store_module, "_RECENT_FRAMES", 30)
    ids = [shot(history, i * 30, f"发票 {i}", f"PO {i}", "Invoice 7") for i in range(800)]
    for i in range(400):
        shot(history, 100_000 + i, f"later {i}")
    hits = history.search(query, limit=500)
    assert hits[0].id == ids[-1] and sum(h.frames for h in hits) == 800
    walked = history.search(query, limit=500, since=NOON - 1, until=NOON + 90_000)
    assert view(walked) == view(hits)


def test_a_word_that_is_on_every_line_twice_is_still_found_everywhere(history, monkeypatch):
    monkeypatch.setattr(store_module, "_MANY_LINES", 300)
    ids = [shot(history, i * 1200, f"发票号{i}，对应发票号{i + 1}") for i in range(900)]
    hits = history.search("发票", limit=1000)
    assert [h.id for h in hits] == ids[::-1]


@pytest.mark.parametrize("query", ["发票", "po", "票", "invoice"])
def test_one_day_is_answered_from_that_day(history, query):
    for day in range(4):
        for i in range(300):
            shot(history, day * 86400 + i, f"发票 {day} {i}", f"PO {day}.{i} invoice")
    since = NOON + 2 * 86400
    hits, seen = statements(history, query, since=since, until=since + 86400, limit=500)
    assert sum(h.frames for h in hits) == 300 and all(since <= h.ts <= h.last_ts < since + 86400 for h in hits)
    if len(query) == 1 or query == "po":
        assert not any(FULL_SCAN in s for s in seen)


def test_search_never_leaves_a_transaction_or_a_lock(history):
    shot(history, 0, "发票")
    writer = Store(history.db_path, key=KEY)
    try:
        for query in ("发票", "po", "票"):
            history.search(query)
            assert not history.conn.in_transaction
            shot(writer, 5, "发票 po")
        history.conn.execute("BEGIN")
        assert history.search("发票")[0].frames == 4
        assert history.conn.in_transaction   # the caller's own
        history.conn.rollback()
        assert history.search("发票")[0].frames == 4
    finally:
        writer.close()


def test_missing_word_list_falls_back_to_reading_lines(history, monkeypatch):
    cid = shot(history, 0, "电子发票")
    history.conn.execute("DROP INDEX idx_lines_tail")
    hits, _ = statements(history, "发票")
    assert [h.id for h in hits] == [cid]


def test_an_updated_profile_gets_its_index_in_the_background(tmp_path, monkeypatch):
    import threading
    from deskmemory import busy, recorder
    from test_capture_timing import run
    old = Store(tmp_path / "screenmemory.db")
    shot(old, 0, "电子发票", "合同已签")
    for table in store_module._SEARCHED:
        old.conn.execute(f"DROP INDEX idx_{table}_tail")
    old.close()
    monkeypatch.setattr(recorder, "CLEANUP_FIRST_SEC", 0)
    monkeypatch.setattr(busy, "busy", lambda: "")
    builders = []
    build = Store.index_word_ends
    monkeypatch.setattr(Store, "index_word_ends", lambda self: builders.append(threading.current_thread().name) or build(self))
    screen = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    run(tmp_path, monkeypatch, 5, screen, 20, sensors=lambda t: (0.0, (30, False), False))
    assert builders == []                                                # low battery: later
    run(tmp_path, monkeypatch, 5, screen, 20)
    for thread in threading.enumerate():
        if thread.name == "upkeep":
            thread.join(10)
    assert builders == ["upkeep"]                                        # never on the recording thread
    run(tmp_path, monkeypatch, 5, screen, 20)
    assert builders == ["upkeep"]                                        # and only once
    store = Store(tmp_path / "screenmemory.db")
    try:
        assert store.has_word_ends()
        hits, seen = statements(store, "合同")
        assert len(hits) == 1 and not any(FULL_SCAN in s for s in seen)
    finally:
        store.close()


def test_files_and_pages_are_found_by_two_characters(history):
    from deskmemory.browser import Visit
    from deskmemory.files import FileEvent
    names = ["电子发票.pdf", "发票汇总.xlsx", "report.docx", "A发票/notes.txt", "misc/发票"]
    history.add_file_events(FileEvent(ts=NOON + i, kind="created", path=f"C:/work/{n}") for i, n in enumerate(names))
    history.add_web_visits(Visit(ts=NOON + i, browser="chrome", url=f"https://a{i}.com/x", title=t, domain=f"a{i}.com", duration=1)
                           for i, t in enumerate(["开发票流程", "Invoice help", "怎么开发票"]))
    seen = []
    history.conn.set_trace_callback(seen.append)
    files, pages = history.find_files("发票"), history.search_web("发票")
    history.conn.set_trace_callback(None)
    assert {f.name for f in files} == {"电子发票.pdf", "发票汇总.xlsx", "notes.txt", "发票"}
    assert [p.title for p in pages] == ["怎么开发票", "开发票流程"]
    assert not any("LIKE" in s for s in seen)


def test_a_letter_that_matches_a_whole_disk_still_answers(history):
    from deskmemory.files import FileEvent
    history.add_file_events(FileEvent(ts=NOON, kind="snapshot", path=f"C:/work/e{i}.txt") for i in range(3000))
    history.add_file_events([FileEvent(ts=NOON + 9, kind="modified", path="C:/work/e77.txt")])
    first, second = history.find_files("e", limit=2)
    assert first.name == "e77.txt" and second.name == "e0.txt"
