from deskmemory.ocr import clean_text
from deskmemory.store import Store, make_snippet

MIN = 60


def add(s, ts, text, title="", path=None, app="chrome.exe"):
    return s.add(ts=ts, image_path=path or f"{ts}.jpg", dhash="0", app=app,
                 window_title=title, size=(100, 100), text=text)


def make_store(tmp_path):
    s = Store(tmp_path / "t.db")
    add(s, 1, "Container CMAU1234567 arrived at LA port", "Inbox - Outlook", "a.jpg", "outlook.exe")
    add(s, 2 * 3600, "海运提单号 OOLU8812345 已放行", "GoFreight", "b.jpg")
    return s


# ---- search basics (same behaviour as v1) -----------------------------------
def test_english_id(tmp_path):
    s = make_store(tmp_path)
    hits = s.search("CMAU1234567")
    assert [h.image_path for h in hits] == ["a.jpg"]
    assert "[CMAU1234567]" in hits[0].snippet


def test_partial_id_and_case(tmp_path):
    assert len(make_store(tmp_path).search("cmau123")) == 1


def test_chinese_substring(tmp_path):
    assert [h.image_path for h in make_store(tmp_path).search("提单号")] == ["b.jpg"]


def test_short_query_falls_back_to_like(tmp_path):
    hits = make_store(tmp_path).search("提单")
    assert [h.image_path for h in hits] == ["b.jpg"]
    assert "[提单]" in hits[0].snippet


def test_short_query_with_percent_is_literal(tmp_path):
    s = Store(tmp_path / "p.db")
    add(s, 1, "占5%")
    add(s, 2 * 3600, "占59")
    assert len(s.search("5%")) == 1  # % is a LIKE wildcard; must be escaped


def test_window_title_searchable(tmp_path):
    assert [h.image_path for h in make_store(tmp_path).search("GoFreight")] == ["b.jpg"]


def test_quotes_do_not_break_query(tmp_path):
    assert make_store(tmp_path).search('say "hi"') == []


def test_make_snippet():
    assert make_snippet("abc hello xyz", "hello", width=3) == "…bc [hello] xy…"


def test_query_is_normalized_like_stored_text(tmp_path):
    s = Store(tmp_path / "n.db")
    add(s, 1, clean_text("材质：铁 + 玻璃"))
    assert len(s.search("铁+玻璃")) == 1
    assert len(s.search("铁 + 玻璃")) == 1
    assert len(s.search("材质：铁")) == 1


# ---- v2: Traditional / Simplified --------------------------------------------
def test_traditional_and_simplified_find_each_other(tmp_path):
    s = Store(tmp_path / "z.db")
    add(s, 1, "Grace Lin-ORCHID國際物流公司")
    add(s, 2 * 3600, "确认几件事")
    assert len(s.search("国际物流")) == 1   # simplified query, traditional screen
    assert len(s.search("國際物流")) == 1   # traditional query
    assert len(s.search("確認幾件事")) == 1  # traditional query, simplified screen


# ---- v2: de-duplication --------------------------------------------------------
def test_repeated_lines_are_stored_once(tmp_path):
    s = Store(tmp_path / "d.db")
    inbox = "Inbox 5\nStarred\nSnoozed\nSent"
    for i in range(10):
        add(s, i * 5, f"{inbox}\nemail number {i}")
    st = s.stats()
    assert st["captures"] == 10
    # 4 inbox lines stored ONCE + 10 different email lines (empty title = no line)
    assert st["unique_lines"] == 4 + 10
    assert s.links.count() == 10 * 5  # but every screenshot still links to its 5 lines


def test_capture_text_round_trip(tmp_path):
    s = Store(tmp_path / "r.db")
    cid = add(s, 1, "line A\nline B\nline A")
    assert s.capture_text(cid).splitlines() == ["line A", "line B"]


# ---- v2: sightings ---------------------------------------------------------------
def test_close_screenshots_merge_into_one_sighting(tmp_path):
    s = Store(tmp_path / "e.db")
    for i in range(6):  # same email visible for 30 seconds
        add(s, 1000 + i * 5, "PORT LFD NOTICE HLCUSHA2608GMAN5")
    add(s, 1000 + 3 * 3600, "reply about HLCUSHA2608GMAN5")  # 3 hours later
    hits = s.search("HLCUSHA2608GMAN5")
    assert len(hits) == 2
    newest, first = hits
    assert newest.frames == 1
    assert first.frames == 6 and first.last_ts - first.ts == 25


def test_long_gap_starts_new_sighting(tmp_path):
    s = Store(tmp_path / "g.db")
    add(s, 0, "CMAU1234567")
    add(s, 11 * MIN, "CMAU1234567")
    assert len(s.search("CMAU1234567")) == 2


# ---- v2: migration from v1 -----------------------------------------------------
def test_migrate_legacy_table(tmp_path):
    s = Store(tmp_path / "m.db")
    s.conn.execute("INSERT INTO captures (id, ts, image_path, dhash) VALUES (7, 1, 'x.jpg', '0')")
    s.conn.execute("CREATE VIRTUAL TABLE captures_fts USING fts5(text, window_title, tokenize='trigram')")
    s.conn.execute("INSERT INTO captures_fts (rowid, text, window_title)"
                   " VALUES (7, '中文品名:木床\n國際物流', 'Inbox (6)')")
    s.conn.commit()
    assert s.has_legacy_table()
    assert s.migrate_legacy() == 1
    assert not s.has_legacy_table()
    assert [h.id for h in s.search("国际物流")] == [7]
    assert [h.id for h in s.search("Inbox(6)")] == [7]


def test_rebuild_text_merges_lines_that_became_equal(tmp_path):
    s = Store(tmp_path / "b.db")
    add(s, 1, "x")
    # Simulate a line stored under OLD rules (traditional, spaced).
    s.conn.execute("INSERT INTO lines (id, h, text) VALUES (99, 0, '國際 物流')")
    s.conn.execute("INSERT INTO lines_fts (rowid, text) VALUES (99, '國際 物流')")
    s.conn.execute("INSERT INTO links (line_id, capture_id) VALUES (99, 1)")
    s.conn.commit()
    s.rebuild_text()
    assert [h.id for h in s.search("国际物流")] == [1]


def test_store_redacts_only_when_enabled(tmp_path):
    s = Store(tmp_path / "t.db")
    s.redact_enabled = False                              # normal mode
    a = add(s, 1, "Card 4111 1111 1111 1111")
    s.redact_enabled = True                               # safe mode
    b = add(s, 2, "Card 4111 1111 1111 1111 again")
    assert "4111 1111 1111 1111" in s.capture_text(a)
    assert "[CARD]" in s.capture_text(b) and "4111" not in s.capture_text(b)


def test_old_runs_table_gets_new_counters_and_unknown_ones_are_ignored(tmp_path):
    # 12-04: the recorder counted skipped_self, the table had no such column, and the
    # whole recorder stopped at its first per-minute stats save
    key = bytes(range(32))
    db = tmp_path / "old.db"
    s = Store(db, key)
    s.conn.execute("DROP TABLE runs")
    s.conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, started REAL NOT NULL,"
                   " updated REAL NOT NULL, seen INTEGER DEFAULT 0)")   # as in Nov
    s.conn.commit()
    s.close()
    s = Store(db, key)                               # opening adds the missing columns
    rid = s.start_run(1.0)
    s.update_run(rid, seen=5, skipped_self=2, some_future_counter=9)
    row = s.conn.execute("SELECT seen, skipped_self FROM runs WHERE id = ?", (rid,)).fetchone()
    assert tuple(row) == (5, 2)


def test_search_leaves_no_transaction_open(tmp_path):
    # 12-10: the day summary searched, waited for the AI while the recorder saved a
    # screenshot, then failed to save its result: "database is locked"
    key = bytes(range(32))
    page = Store(tmp_path / "s.db", key, threads=True)
    add(page, 1, "I will send the invoice tomorrow")
    page.search("invoice")
    page.search("in")                                # short query: the LIKE path
    assert not page.conn.in_transaction
    recorder = Store(tmp_path / "s.db", key)
    add(recorder, 2, "a new screenshot")
    page.set_meta("diary:2026-12-10", "{}")
    assert page.get_meta("diary:2026-12-10") == "{}"


def test_search_inside_a_transaction_does_not_commit_it(tmp_path):
    s = make_store(tmp_path)
    s.conn.execute("INSERT INTO meta (key, value) VALUES ('x', '1')")
    s.search("CMAU1234567")
    assert s.conn.in_transaction
    s.conn.rollback()
    assert s.get_meta("x") is None
