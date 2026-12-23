"""Repeated OCR lines, old and new SQLCipher profiles and writer isolation."""
from contextlib import closing
from random import Random
import unicodedata

import pytest

from deskmemory import store, textnorm


KEY = bytes(range(32))


def add(s, n, text, *, title="", **opts):
    return s.add(ts=1_800_000_000 + n * 10, image_path="", dhash="0", app="Editor",
                 window_title=title, size=(3840, 2160), text=text, **opts)


def legacy_normalize(text):
    """Same punctuation rules, using one conversion across the entire input."""
    text = textnorm._T2S.convert(unicodedata.normalize("NFKC", text))
    text = textnorm._SPACE_AROUND_PUNCT.sub(r"\1", text)
    text = textnorm._SPACE_NEXT_TO_CJK.sub("", text)
    return textnorm._MULTI_SPACE.sub(" ", text)


def test_mixed_line_fast_path_keeps_previous_search_spelling(monkeypatch):
    rng = Random(17)
    fragments = ["CMAU 123 ＡＢＣ", "國 際 物 流", "提單號", "發票", "海 運",
                 "＄ １２.３４", "left % _", "()", "USD 12.34", "① → ½", "🇭🇰",
                 "  ", "\n", "\r\n", "\t\n", "\v", "\f", "\u2028", "\u00a0", ""]
    for n in range(128):
        sample = "".join(rng.choices(fragments, k=n))
        assert textnorm.normalize(sample) == legacy_normalize(sample)
    ascii_text = "".join(map(chr, range(128)))
    expected = legacy_normalize(ascii_text)
    calls = []
    original = textnorm._T2S.convert

    def track(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(textnorm._T2S, "convert", track)
    assert textnorm.normalize(ascii_text) == expected
    assert textnorm.normalize("USD  1\n國際\n５％") == "USD 1\n国际\n5%"
    assert calls == ["國際"]


def test_duplicate_lines_across_batches_use_two_statements_per_batch(tmp_path, monkeypatch):
    # A deliberate collision forces the exact-text comparison even across
    # batches. Order within repeated captures must still follow line IDs.
    monkeypatch.setattr(store, "line_hash", lambda text: 7)
    with closing(store.Store(tmp_path / "store.db", KEY)) as s:
        lines = [f"item {i:05d}" for i in range(2 * store._LINE_BATCH + 9)]
        text = "\n".join(lines)
        first = add(s, 1, text)
        log = []
        s.conn.set_trace_callback(log.append)
        try:
            second = add(s, 2, "\n".join(reversed(lines + lines)))
        finally:
            s.conn.set_trace_callback(None)
        assert s.capture_text(first) == s.capture_text(second) == text
        assert s.links.count() == 2 * len(lines) and s.stats()["unique_lines"] == len(lines)
        assert sum(" FROM lines WHERE h " in q for q in log) == 3
        assert sum(q.startswith("INSERT OR IGNORE INTO links") for q in log) == 3
        assert not any(q.startswith("INSERT INTO lines ") for q in log)
        assert s.search("item 00010")[0].frames == 2


def test_new_index_omits_unused_token_counts_and_preserves_phrases(tmp_path):
    db = tmp_path / "store.db"
    with closing(store.Store(db, KEY)) as s:
        assert not s.conn.execute("SELECT 1 FROM sqlite_master WHERE name='lines_fts_docsize'").fetchone()
        if int(s.conn.execute("PRAGMA page_size").fetchone()[0]) == 4096:
            assert s.conn.execute("SELECT v FROM lines_fts_config WHERE k='pgsz'").fetchone() == (3968,)
        first = add(s, 1, "提單號 CMAU1234567\n5%\nInvoice approved")
        second = add(s, 2, "提单号 CMAU1234567\nInvoice rejected")
        assert s.search("提单号 CMAU1234567")[0].frames == 2
        assert [r.id for r in s.search("5%")] == [first]
        s.delete_captures([first])
        assert not s.search("approved")
        assert s.rebuild_text() == 1
    with closing(store.Store(db, KEY)) as s:
        assert [r.id for r in s.search("國際")] == []
        assert [r.id for r in s.search("提單號CMAU1234567")] == [second]
        assert not s.search("123456X")  # preserve phrase positions
        with s.conn:
            s.conn.execute("INSERT INTO lines_fts(lines_fts, rank) VALUES('integrity-check', 1)")


def test_existing_index_configuration_and_history_are_untouched(tmp_path):
    db = tmp_path / "store.db"
    with closing(store.sqlcipher3.connect(str(db))) as conn:
        conn.execute(store.db_key_pragma(KEY))
        conn.executescript(store.SCHEMA + store.OLDER.replace(", columnsize = 0", ""))
        with conn:
            conn.execute("INSERT INTO lines_fts(lines_fts, rank) VALUES('pgsz', 3910)")
            conn.execute("INSERT INTO captures(id,ts,image_path,dhash) VALUES (1,1000,'','0')")
            conn.execute("INSERT INTO lines(id,h,text) VALUES (1,?,'Legacy entry')",
                         (store.line_hash("Legacy entry"),))
            conn.execute("INSERT INTO lines_fts(rowid,text) VALUES (1,'Legacy entry')")
            conn.execute("INSERT INTO capture_lines VALUES(1,1)")
    with closing(store.Store(db, KEY)) as s:
        assert s.capture_text(1) == "Legacy entry"
        assert s.conn.execute("SELECT v FROM lines_fts_config WHERE k='pgsz'").fetchone() == (3910,)
        add(s, 2, "Legacy entry\nOne more")
        assert s.conn.execute("SELECT count(*) FROM lines_fts_docsize").fetchone() == (2,)
        assert len(s.search("legacy")) == 2
        assert s.stats()["unique_lines"] == 2


def test_no_stale_ids_after_delete_on_another_connection_or_rollback(tmp_path):
    db = tmp_path / "store.db"
    with closing(store.Store(db, KEY)) as writer, closing(store.Store(db, KEY)) as other:
        text = "Invoice Alpha\nInvoice Beta"
        old = add(writer, 1, text)
        other.delete_captures([old])
        add(other, 2, "Unrelated value")

        def cancel():
            raise RuntimeError("paused")

        with pytest.raises(RuntimeError, match="paused"):
            add(writer, 3, text, before_commit=cancel)
        assert not other.search("Invoice") and other.stats()["unique_lines"] == 1
        latest = add(writer, 4, text)
        assert other.capture_text(latest) == text
        assert [r.id for r in other.search("Invoice Beta")] == [latest]


def test_merge_uses_outer_transaction_and_links_only_once(tmp_path):
    db = tmp_path / "store.db"
    with closing(store.Store(db, KEY)) as s, closing(store.Store(db, KEY)) as observer:
        lines = [f"row {i}" for i in range(280)]
        cid = s.add_copied(ts=1, image_path="", dhash="0", app="Calc", window_title="",
                           size=(3840, 2160), lines=lines + lines + [""])
        assert not observer.search("row 271")
        assert s.capture_text(cid) == "\n".join(lines)
        s.conn.commit()
        assert [r.id for r in observer.search("row 271")] == [cid]
        assert observer.links.count() == len(lines)
