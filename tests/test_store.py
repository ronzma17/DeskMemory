from screenmemory.store import Store, make_snippet


def make_store(tmp_path):
    s = Store(tmp_path / "t.db")
    s.add(ts=1, image_path="a.jpg", dhash="0", app="outlook.exe",
          window_title="Inbox - Outlook", size=(100, 100),
          text="Container CMAU1234567 arrived at LA port")
    s.add(ts=2, image_path="b.jpg", dhash="1", app="chrome.exe",
          window_title="GoFreight", size=(100, 100),
          text="海运提单号 OOLU8812345 已放行")
    return s


def test_english_id(tmp_path):
    s = make_store(tmp_path)
    hits = s.search("CMAU1234567")
    assert [h.image_path for h in hits] == ["a.jpg"]
    assert "[CMAU1234567]" in hits[0].snippet


def test_partial_id_and_case(tmp_path):
    s = make_store(tmp_path)
    assert len(s.search("cmau123")) == 1  # trigram is case-insensitive


def test_chinese_substring(tmp_path):
    s = make_store(tmp_path)
    assert [h.image_path for h in s.search("提单号")] == ["b.jpg"]


def test_short_query_falls_back_to_like(tmp_path):
    s = make_store(tmp_path)
    hits = s.search("提单")  # only 2 characters
    assert [h.image_path for h in hits] == ["b.jpg"]
    assert "[提单]" in hits[0].snippet


def test_window_title_searchable(tmp_path):
    s = make_store(tmp_path)
    assert [h.image_path for h in s.search("GoFreight")] == ["b.jpg"]


def test_quotes_do_not_break_query(tmp_path):
    s = make_store(tmp_path)
    assert s.search('say "hi"') == []


def test_make_snippet():
    assert make_snippet("abc hello xyz", "hello", width=3) == "…bc [hello] xy…"


def test_query_is_normalized_like_stored_text(tmp_path):
    from screenmemory.ocr import clean_text
    s = Store(tmp_path / "n.db")
    s.add(ts=1, image_path="c.jpg", dhash="0", app="", window_title="", size=(1, 1),
          text=clean_text("材质：铁 + 玻璃"))
    assert len(s.search("铁+玻璃")) == 1
    assert len(s.search("铁 + 玻璃")) == 1
    assert len(s.search("材质：铁")) == 1  # full-width colon in the query
