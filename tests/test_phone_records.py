"""Synthetic databases only. No desktop keychain, pasteboard, camera or network."""
import io
import json
from datetime import datetime

import pytest
import sqlcipher3
from PIL import Image

from deskmemory import clipboard, crypto, diary, favs, notes, phone_records, phone_sync, privacy, uploads
from deskmemory.browser import Visit, Download
from deskmemory.files import FileEvent
from deskmemory.phone_records import PAGE_SIZE, PhoneRecords
from deskmemory.store import Store

DAY = "2026-12-19"
TS = datetime(2026, 12, 19, 10, 30).timestamp()


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    key = bytes(range(32))
    (tmp_path / crypto.KEY_FILE).write_bytes(key)
    monkeypatch.setattr(crypto, "_unprotect", lambda blob: blob)
    store = Store(tmp_path / "screenmemory.db", key)
    try:
        yield store
    finally:
        store.close()


def _image(fmt="JPEG"):
    out = io.BytesIO()
    Image.new("RGB", (640, 480), "navy").save(out, fmt)
    return out.getvalue()


def _capture(store, ts=TS, text="國際物流 100% A_B", path="shots/day/a.jpg.enc"):
    return store.add(ts=ts, image_path=path, dhash="1", app="Mail", window_title="Shipment",
                     size=(640, 480), text=text)


def test_no_first_run_no_restore_no_migrations(tmp_path):
    with pytest.raises(FileNotFoundError):
        PhoneRecords(tmp_path)
    assert not list(tmp_path.iterdir())


def test_ask_picker_rejects_unknown_ids_and_ignores_private_preferences(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    assert records.ask_model() == "auto"
    for value in ("{", "[]", "[" * 1400, '{"askModel":["claude-haiku-5-5"]}',
                  '{"askModel":"custom-provider.example"}',
                  '{"previewModel":"claude-sonnet-5-5","keyModel":"gemini-3.8-flash"}'):
        desktop.set_meta("ui:prefs", value)
        assert records.ask_model() == "auto"
    for model in ("claude-haiku-5-5", "gemini-3.5-flash-lite", "gemini-3.8-flash",
                  "claude-sonnet-5-5", "gemini-4-carbon", "claude-opus-5-5", "auto"):
        desktop.set_meta("ui:prefs", json.dumps({"askModel": model}))
        assert records.ask_model() == model


def test_ro_connection_and_wal(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    with records.reader() as reader:
        assert reader.conn.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlcipher3.OperationalError, match="readonly"):
            reader.set_meta("forbidden", "1")
        reader.conn.execute("PRAGMA query_only=OFF")
        with pytest.raises(sqlcipher3.OperationalError, match="readonly"):
            reader.conn.execute("DELETE FROM meta")
    assert not records.list("all")["items"]
    assert not (tmp_path / "settings.json").exists()
    assert not (tmp_path / "clipboard.db").exists()
    assert not desktop.conn.execute("SELECT 1 FROM sqlite_master WHERE name='uploads'").fetchall()
    first = _capture(desktop)
    desktop.conn.execute("BEGIN IMMEDIATE")
    desktop.conn.execute("DELETE FROM captures")
    try:
        assert records.list("timeline")["items"][0]["id"] == str(first)
    finally:
        desktop.conn.rollback()
    _capture(desktop, TS+1)
    assert len(records.list("timeline")["items"]) == 2
    with pytest.raises(TimeoutError):
        with records.reader(seconds=0) as reader:
            reader.conn.execute("WITH RECURSIVE t(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM t "
                                "WHERE x<100000) SELECT sum(x) FROM t").fetchone()
    (tmp_path / crypto.KEY_FILE).write_bytes(b"replaced")
    with pytest.raises(PermissionError):
        records.list("all")


def test_read_screens_timeline_day_and_literal_search(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    first = _capture(desktop)
    _capture(desktop, TS+1, "Different", "")
    _capture(desktop, TS-86400, "Other day")
    assert len(records.list("timeline", day=DAY)["items"]) == 2
    assert len(records.list("screen", day=DAY)["items"]) == 1
    assert records.list("all", "Different")["items"][0]["image"] is False
    for q in ["物 流", "國際物", "国际物流", "%", "_", "A_B"]:
        page = records.list("screen", q, DAY)
        assert len(page["items"]) == 1
        assert page["items"][0]["text"]
        assert page["items"][0]["id"] == str(first)
    assert "国际物流" in records.detail("screen", str(first))["text"]
    assert not records.list("all", '" or * NOT "fa"')["items"]


def test_two_characters_are_looked_up_without_reading_every_line(tmp_path, desktop):
    _capture(desktop, text="电子发票\n发票已开")
    records = PhoneRecords(tmp_path)
    with records.reader() as reader:
        assert reader._containing("发票", "lines")[2] and reader._containing("鑫鑫", "lines")[2]
    assert "[发票]" in records.list("screen", "發票")["items"][0]["text"] and not records.list("screen", "鑫鑫")["items"]


def test_mixed_cursor_timestamp_ties_and_changes(tmp_path, desktop):
    n = PAGE_SIZE + 7
    for i in range(n):
        _capture(desktop, text=f"flight {i}")
    desktop.add_file_events(FileEvent(TS, "created", f"/fake/flight_{i}.pdf") for i in range(n))
    desktop.add_web_visits(Visit(TS, "Chrome", f"https://example.org/flight/{i}",
                                 "Flight", "example.org", 1) for i in range(n))
    with desktop.conn:
        desktop.conn.executemany("INSERT INTO chats VALUES (?,'Flight',?,?,'[]')",
                                 ((str(i), TS, TS) for i in range(n)))
    diary.set_loops(desktop, DAY, [{"text": f"flight {i}", "added": TS} for i in range(n)])
    records = PhoneRecords(tmp_path)
    seen, cursor = set(), ""
    for _ in range(10):
        page = records.list("all", "flight", DAY, cursor)
        assert 0 < len(page["items"]) <= PAGE_SIZE
        for item in page["items"]:
            ref = item["kind"], item["id"]
            assert ref not in seen
            assert item["ts"] == TS
            seen.add(ref)
        _capture(desktop, TS+2, "flight during paging")
        cursor = page["next"]
        if not cursor:
            break
    assert len(seen) == 5*n and not cursor


def test_chat_messages_and_confirmed_todos_only(tmp_path, desktop):
    turns = [{"q": "First?", "answer": "Yes", "ts": TS, "sent": "private-context"},
             {"q": "What happens?", "answer": "Next steps", "ts": TS+1, "files": ["secret-path"]}]
    with desktop.conn:
        desktop.conn.execute("INSERT INTO chats VALUES ('c','A chat',?,?,?)", (TS, TS+1, json.dumps(turns)))
    diary.set_loops(desktop, DAY, [
        {"text": "Visit office", "notes": "bring passport", "added": TS, "due": DAY, "time": "09:15",
         "subtasks": [{"text": "keys", "done": True}]},
        {"text": "Done", "status": "done", "added": TS, "done_at": TS+5},
        {"text": "Suggestion", "by": "ai", "pending": True, "added": TS}])
    records = PhoneRecords(tmp_path)
    assert records.list("chat", "Next step")["items"][0]["id"] == "c"
    assert not records.list("all", "private-context")["items"]
    chat = records.detail("chat", "c")
    assert [t["q"] for t in chat["turns"]] == ["First?", "What happens?"]
    assert "private-context" not in str(chat) and "secret-path" not in str(chat)
    assert [r["done"] for r in records.list("todo")["items"]] == [True, False]
    row = records.list("todo", "passport")["items"][0]
    assert "09:15" in row["text"] and "✓ keys" in row["text"]
    assert records.detail("todo", row["id"]) == row
    with pytest.raises(KeyError):
        records.detail("chat", "' or 1=1")


def test_files_metadata_and_optional_upload_tables(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    desktop.add_file_events([FileEvent(TS, "created", "/sample/Flight.xlsx"),
                             FileEvent(TS, "created", "/sample/Flight", is_dir=True)])
    desktop.add_web_downloads([Download(TS, "Chrome", "/sample/Flight.zip",
                                         "https://example.org", "", 20)])
    assert len(records.list("file", "Flight")["items"]) == 2
    uploads.add_file(desktop, tmp_path, b"flight notes", "my notes.txt", TS)
    files = records.list("file", "flight")["items"]
    assert {r["title"] for r in files} == {"Flight.xlsx", "my notes.txt", "Flight.zip"}
    assert len({r["id"] for r in files}) == 3
    for item in files:
        assert records.detail("file", item["id"]) == item
    with pytest.raises(ValueError):
        records.detail("file", "../settings.json")
    with pytest.raises(ValueError):
        records.image("file", "1", False)
    privacy.save_settings(tmp_path, privacy.Settings(exclude_folders=["/sample"]))
    assert [r["title"] for r in records.list("file")["items"]] == ["my notes.txt"]


def test_encrypted_shots_and_forget_while_decoding(tmp_path, desktop, monkeypatch):
    records = PhoneRecords(tmp_path)
    key = str(_capture(desktop))
    raw = _image()
    crypto.write_encrypted(desktop.key, tmp_path / "shots/day/a.jpg.enc", raw)
    assert records.image("screen", key, False) == ("image/jpeg", raw)
    mime, thumb = records.image("screen", key, True)
    assert mime == "image/jpeg" and Image.open(io.BytesIO(thumb)).size == (320, 240)
    original = phone_records._thumb
    def forget(*args):
        with desktop.conn:
            desktop.conn.execute("DELETE FROM captures")
        return original(*args)
    monkeypatch.setattr(phone_records, "_thumb", forget)
    with pytest.raises(KeyError):
        records.image("screen", key, True)


@pytest.mark.parametrize("rel", ["shots/../fake.enc", "uploads/1.enc", "/outside.jpg", "shots/plain.jpg"])
def test_images_never_read_unmanaged_paths(tmp_path, desktop, rel):
    key = str(_capture(desktop, path=rel))
    crypto.write_encrypted(desktop.key, tmp_path / "fake.enc", _image())
    with pytest.raises((KeyError, ValueError)):
        PhoneRecords(tmp_path).image("screen", key, False)


def test_clip_opt_in_pause_and_exclusions(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    clips = clipboard.History(tmp_path / "clipboard.db", desktop.key)
    try:
        text = "Airport " + "abc" * 200
        clips.add("Mail", "text", text, ts=TS)
        raw = _image("PNG")
        clips.add("Safari", "image", "640 × 480", raw, ts=TS+1)
        clips.add("Safari", "url", "https://private.invalid", ts=TS+2)
        privacy.save_settings(tmp_path, privacy.Settings(exclude_domains=["private.invalid"]))
        assert not records.list("clip")["items"]
        clips.set_history(True, False)
        image, item = records.list("clip")["items"]
        assert records.image("clip", image["id"], False) == ("image/png", raw)
        assert len(item["text"]) <= 300
        assert records.detail("clip", item["id"])["text"] == text
        assert records.list("all", q="airport")["items"] == [item]
        clips.setting("paused", "1")
        assert not records.list("all")["items"]
        with pytest.raises(KeyError):
            records.image("clip", image["id"], True)
        clips.set_history(False, False)
        with pytest.raises(KeyError):
            records.detail("clip", item["id"])
    finally:
        clips.db.close()


@pytest.mark.parametrize("kwargs", [dict(day="2026-02-29"), dict(cursor="hidden"),
                                     dict(cursor="x"*900), dict(q="x"*500), dict(q=None)])
def test_bad_page(tmp_path, desktop, kwargs):
    with pytest.raises(ValueError):
        PhoneRecords(tmp_path).list("all", **kwargs)


def test_recent_is_bounded_paged_and_includes_ocr_and_chat(tmp_path, desktop):
    records = PhoneRecords(tmp_path)
    for i in range(2*PAGE_SIZE+1):
        _capture(desktop, TS+i, text="archive " + "abc" * 1000, path="")
    turns = [{"q": "What?", "answer": "A", "ts": TS, "sent": "do not export"}]
    with desktop.conn:
        desktop.conn.execute("INSERT INTO chats VALUES ('c','Sample',?,?,?)", (TS, TS+1, json.dumps(turns)))
    sample = records.recent("screen", PAGE_SIZE+3)
    assert len(sample) == PAGE_SIZE+3
    assert all(len(r["text"]) == 2400 and "archive" in r["text"] for r in sample)
    assert len(set(r["id"] for r in sample)) == len(sample)
    assert not records.list("screen")["items"]
    assert records.recent("chat", 100)[0]["turns"] == [{"q": "What?", "answer": "A", "ts": TS}]
    assert records.recent("clip", 100) == []
    assert records.recent("web", 0) == []
    with pytest.raises(ValueError):
        records.recent("settings", 100)


def test_snapshot_favorites_keep_order_old_covers_and_notes_without_writes(tmp_path, desktop):
    first = _capture(desktop, TS, "first")
    second = _capture(desktop, TS + 5, "second")
    for n in range(50):
        _capture(desktop, TS + 10 + n, f"newest {n}", path="")
    crypto.write_encrypted(desktop.key, tmp_path / "shots/day/a.jpg.enc", _image())
    favs.set_fav(desktop, first, True, "original")
    stretch = favs.set_item(desktop, "sess", {"start": TS + 4, "end": TS + 6}, True, "session")
    event = {"path": "/work/report.pdf"}
    desktop.add_file_events([FileEvent(TS, "created", event["path"])])
    path = favs.set_item(desktop, "file", event, True)
    favs.save_order(desktop, [path], [stretch, f"shot:{first}"])
    notes.save(desktop, {f"shot:{first}": {"kind": "shot", "text": "my note"}})
    before = desktop.conn.execute("SELECT * FROM meta ORDER BY key").fetchall()
    records = PhoneRecords(tmp_path)
    assert [r["id"] for r in records.recent("screen", 2)] == [str(second), str(first)]
    payload = phone_sync.collect(records, lambda: True)
    assert desktop.conn.execute("SELECT * FROM meta ORDER BY key").fetchall() == before
    items = payload["items"]
    assert len(items) == 53
    assert len({(row["kind"], row["id"]) for row in items}) == len(items)
    marked = sorted((r for r in items if r.get("favorite")), key=lambda r: r["sectionOrder"])
    assert [r["kind"] for r in marked] == ["file", "screen", "screen"]
    assert marked[0]["text"] == event["path"]
    assert [r["favoriteNote"] for r in marked[1:]] == ["session", "my note"]
    assert set(payload["images"]) == {f"screen/{first}", f"screen/{second}"}
    favs.set_fav(desktop, first, False)
    with desktop.conn:
        desktop.conn.execute("DELETE FROM captures WHERE id=?", (second,))
    assert not any(r.get("favorite") for r in records.recent("screen", 100))


def test_favorites_respect_window_and_file_exclusions_and_missing_paths(tmp_path, desktop):
    first = _capture(desktop)
    favs.set_fav(desktop, first, True, "excluded note")
    favs.set_item(desktop, "sess", {"start": TS - 1, "end": TS + 1}, True)
    favs.set_item(desktop, "file", {"path": "/hidden/file.pdf"}, True)
    favs.set_item(desktop, "file", {"path": "/docs/private.jpg"}, True)
    favs.set_item(desktop, "file", {"path": "/docs/manual.xlsx"}, True)
    privacy.save_settings(tmp_path, privacy.Settings(
        exclude_apps=["Mail"], exclude_folders=["/hidden"], exclude_file_words=["private"]))
    records = PhoneRecords(tmp_path)
    payload = phone_sync.collect(records, lambda: True)
    assert not payload["images"]
    item, = payload["items"]
    assert item["favorite"] and item["title"] == "manual.xlsx"
    assert records.recent("file", 3) == [item]
    assert "excluded note" not in json.dumps(payload)


def test_snapshot_caps_chat_turns_and_preserves_pin_order(tmp_path, desktop):
    turns = [{"q": str(i), "answer": "OK", "ts": TS + i} for i in range(65)]
    with desktop.conn:
        desktop.conn.executemany("INSERT INTO chats VALUES (?,?,?,?,?)",
                                 [("one", "first", TS, TS, json.dumps(turns[:64])),
                                  ("two", "second", TS, TS + 1, json.dumps(turns)),
                                  ("long", "long", TS, TS + 2, json.dumps([{"q": "q", "answer": "x" * 17000}]))])
    desktop.set_meta("pinned_chats", json.dumps(["two", "one"]))
    long, second, first = PhoneRecords(tmp_path).recent("chat", 300)
    assert "sectionOrder" not in long and long["chatTruncated"]
    assert first["sectionOrder"] == 0 and "chatTruncated" not in first
    assert second["sectionOrder"] == 1 and second["chatTruncated"]
    assert [t["q"] for t in second["turns"]] == [str(i) for i in range(1, 65)]


def test_full_chat_list_shares_record_budget_without_crowding_out_timeline(tmp_path, desktop):
    turns = json.dumps([{"q": "会议", "answer": "全文" * 7000, "ts": TS}], ensure_ascii=False)
    with desktop.conn:
        desktop.conn.executemany("INSERT INTO chats VALUES (?,?,?,?,?)",
                                 ((str(i), str(i), TS, TS + i, turns) for i in range(300)))
    reader = PhoneRecords(tmp_path)

    class Full:
        def ask_model(self):
            return "auto"

        def recent(self, kind, limit):
            if kind == "chat":
                return reader.recent(kind, limit)
            return [dict(kind=kind, id=str(i), text="test", ts=i, image=False) for i in range(limit)]

    payload = phone_sync.collect(Full(), lambda: True)
    items = payload["items"]
    assert len(items) == 3000
    chats = [r for r in items if r["kind"] == "chat"]
    assert len(chats) == 300
    assert all(r["turns"][0]["answer"].startswith("全文") for r in chats)
    assert len(chats[0]["turns"][0]["answer"]) == 14000
    assert chats[-1]["chatTruncated"]
    assert len(phone_sync._json(chats)) <= 2 * phone_sync.MIB + 1
    assert sum(r["kind"] == "screen" for r in items) == 1800
    assert sum(r["kind"] == "clip" for r in items) == 100


def test_dense_term_pagination_and_new_exclusions(tmp_path, desktop):
    # Exercise the streaming FTS branch (> 768 linked sightings) and continue
    # through a full page of excluded rows without revealing any of them.
    _capture(desktop, text="Dock")
    with desktop.conn:
        desktop.conn.executemany(
            "INSERT INTO captures(id,ts,app,window_title,image_path,dhash) VALUES (?, ?, ?, 'Dock','','0')",
            ((i, TS+i, "Secret" if i > 770 else "Mail") for i in range(2, 820)))
        desktop.conn.execute("INSERT INTO links(line_id,capture_id) "
                             "SELECT l.id,c.id FROM lines l CROSS JOIN captures c WHERE l.text='Dock' AND c.id>1")
    records = PhoneRecords(tmp_path)
    assert records.list("all", "Dock")["items"][0]["id"] == "819"
    privacy.save_settings(tmp_path, privacy.Settings(exclude_apps=["Secret"]))
    first = records.list("all", "Dock")
    assert first["items"][0]["id"] == "770"
    second = records.list("all", "Dock", cursor=first["next"])
    assert second["items"][0]["id"] == str(770-PAGE_SIZE)
    with pytest.raises(KeyError):
        records.detail("screen", "819")


def test_clip_disable_between_offline_batches(tmp_path, desktop, monkeypatch):
    records = PhoneRecords(tmp_path)
    clips = clipboard.History(tmp_path / "clipboard.db", desktop.key)
    try:
        clips.set_history(True, False)
        for i in range(PAGE_SIZE + 1):
            clips.add("Mail", "text", f"Message {i}", ts=TS+i)
        monkeypatch.setattr(phone_records.time, "sleep", lambda _: clips.set_history(False, False))
        assert records.recent("clip", 100) == []
    finally:
        clips.db.close()


def test_snapshot_bounds_missing_media_attempts():
    from collections import Counter
    from deskmemory import phone_sync

    attempts = Counter()

    class PartialRestore:
        def ask_model(self):
            return "auto"

        def recent(self, kind, limit):
            if kind not in ("screen", "clip"):
                return []
            return [dict(kind=kind, id=str(i), text="pending media", ts=i, image=True) for i in range(limit)]

        def image(self, kind, key, thumb):
            attempts[kind] += 1
            raise KeyError(key)

    payload = phone_sync.collect(PartialRestore(), lambda: True)
    assert not payload["images"]
    assert all(not item["image"] for item in payload["items"])
    assert attempts == {"screen": 60, "clip": 12}


def test_snapshot_streaming_round_trip():
    import hashlib
    import zlib
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from deskmemory import phone_sync

    sample = dict(items=[dict(text="海运物流 🚢 \n" * 300, ts=i) for i in range(96)], images={})
    expected = phone_sync._json(sample)
    assert phone_sync._digest(sample) == hashlib.sha256(expected).digest()
    key = bytes(range(32))
    frame = phone_sync.seal(sample, key)
    header = frame[:12]
    assert header == phone_sync.MAGIC + len(expected).to_bytes(4, "big")
    compressed = AESGCM(key).decrypt(frame[12:24], frame[24:], header)
    assert zlib.decompress(compressed, -15) == expected
    with pytest.raises(ValueError):
        phone_sync.seal({"items": ["x" * 10000] * 1700}, key)
