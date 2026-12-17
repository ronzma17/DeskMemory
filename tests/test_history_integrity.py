"""Synthetic, offline regressions for deletion, old databases and failed imports."""
import io
import json
from types import SimpleNamespace as NS

from PIL import Image
import pytest

from deskmemory import favs, notes, retention, uploads
from deskmemory.files import FileEvent
from deskmemory.privacy import Settings
from deskmemory.store import Store
from deskmemory.web import Api, make_handler


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    store = Store(tmp_path / "screenmemory.db", bytes(range(32)))
    try:
        yield Api(store, tmp_path)
    finally:
        store.close()


def picture(api, ts, name="sample"):
    return uploads.add_image(api.store, api.data_dir, Image.new("RGB", (12, 10)), name, ts)["id"]


def test_delete_all_forgets_copies_and_notes_but_preserves_originals_and_preferences(local):
    s, home = local.store, local.data_dir
    cid = picture(local, 1)
    notes.set_note(s, "shot", {"id": cid}, "secret words")
    notes.set_note(s, "site", {"domain": "test.invalid"}, "secret words")
    favs.set_fav(s, cid, True)
    uploads.keep_shots(s, [cid])
    source = home / "original.txt"
    source.write_bytes(b"original")
    uid = uploads.add_file(s, home, b"secret words", "test.txt", 1, src=str(source))["id"]
    uploads.set_lib_pins(s, "file", [uid])
    other = home / "shots" / "my-file.txt"
    other.write_bytes(b"unrelated")
    s.set_meta("todo_lists", '[{"name":"secret"}]')
    s.set_meta("ui:seen", "0.3.0")
    s.set_meta("acct_owner", "test@example.invalid")
    local.forget({"all": True}, ticket_ok=True)
    assert not notes.search(s, "secret") and not favs.ids(s) and not uploads.kept_shots(s)
    assert not uploads.search(s, "secret") and not uploads.lib_pins(s)["file"]
    assert not (home / f"uploads/{uid}.enc").exists()
    assert source.read_bytes() == b"original" and other.read_bytes() == b"unrelated"
    assert s.get_meta("todo_lists") is None and s.get_meta("ui:seen") == "0.3.0"
    assert s.get_meta("acct_owner") == "test@example.invalid"
    assert picture(local, 3) > cid
    assert uploads.add_file(s, home, b"new", "new.txt", 4)["id"] > uid


def test_partial_deletion_cleans_only_its_own_references(local):
    s = local.store
    a, b = picture(local, 1), picture(local, 2)
    for cid in [a, b]:
        favs.set_fav(s, cid, True)
        notes.set_note(s, "shot", {"id": cid}, f"note {cid}")
        local.daypins_set({"page": "gallery", "day": "2026-12-10", "op": "add",
                           "item": {"id": cid, "key": f"shot:{cid}", "kind": "shot"}})
    context = {"start": 2, "end": 2.1}
    notes.set_note(s, "sess", context, "gone session")
    key = favs.set_item(s, "sess", context, True)
    favs.save_order(s, [f"shot:{b}", key], [f"shot:{a}"])
    uploads.keep_shots(s, [a, b])
    uploads.set_lib_pins(s, "picture", [b, a])
    local.forget({"ids": [b]}, ticket_ok=True)
    assert set(notes.load(s)) == {f"shot:{a}"}
    assert set(favs.load(s)) == uploads.kept_shots(s) == {a}
    assert favs.load_order(s) == {"pinned": [], "rest": [f"shot:{a}"]}
    assert not favs.load_items(s) and uploads.lib_pins(s)["picture"] == [a]
    assert [p["id"] for p in json.loads(s.get_meta("day_pins"))["gallery|2026-12-10"]] == [a]
    assert local.image(a) and not local.image(b)
    assert picture(local, 3) > b


def test_cache_is_not_shared_and_rechecks_after_background_delete(local):
    s = local.store
    cid = picture(local, 1)
    local._ocr = NS(best_words=lambda img: [[("secret", (0, 0, 4, 4))]])
    assert "secret" in str(local.capture_words(cid)) and local.thumb(cid, 10)
    other = Api(s, local.data_dir)
    other._ocr = NS(best_words=lambda img: [])
    assert "secret" not in str(other.capture_words(cid))
    worker = Store(s.db_path, s.key)
    try:
        worker.delete_captures([cid])
    finally:
        worker.close()
    assert local.capture_words(cid) == {"error": "no_picture", "lines": []}
    assert local.thumb(cid, 10) is None


def test_delete_while_ocr_is_running(local):
    cid = picture(local, 1)
    def process(img):
        local.forget({"all": True}, ticket_ok=True)
        return [[("secret", (0, 0, 4, 4))]]
    local._ocr = NS(best_words=process)
    assert local.capture_words(cid)["error"] == "no_picture"
    assert not local._words_cache


def add_history(s, word, ts):
    domain = word + ".invalid"
    s.add_web_visits([NS(ts=ts, url="https://" + domain, browser="test", title=word, duration=1, domain=domain)])
    s.add_file_events([FileEvent(ts, "created", "/private/" + word + ".txt")])


def test_expired_history_cannot_match_new_rows(local):
    s = local.store
    add_history(s, "beforeexpiry", 1)
    assert s.search_web("beforeexpiry") and s.find_files("beforeexpiry")
    assert retention.delete_old_events(s, Settings(keep_text_days=1), now=200000) == 2
    add_history(s, "afterexpiry", 200001)
    assert not s.search_web("beforeexpiry") and not s.find_files("beforeexpiry")
    assert s.search_web("afterexpiry") and s.find_files("afterexpiry")


def test_upgrade_repairs_orphan_bookmarks_and_old_full_text_postings(local):
    s = local.store
    add_history(s, "oldtitle", 1)
    # Simulate an old installation where retention deleted rows but not their external-content postings.
    with s.conn:
        s.conn.execute("DELETE FROM web_visits")
        s.conn.execute("DELETE FROM file_events")
        s.conn.execute("DELETE FROM meta WHERE key='history_repaired_v1'")
    add_history(s, "newtitle", 10)
    s.set_meta("favs", '{"1":{"note":"orphan"}}')
    s.set_meta("kept_shots", '{"1":22}')
    s.set_meta("notes", '{"shot:1":{"kind":"shot","id":1,"text":"orphan"}}')
    upgraded = Store(s.db_path, s.key)
    try:
        assert not notes.search(upgraded, "orphan") and not favs.ids(upgraded)
        assert not uploads.kept_shots(upgraded)
        assert not upgraded.search_web("oldtitle") and not upgraded.find_files("oldtitle")
        assert upgraded.search_web("newtitle") and upgraded.find_files("newtitle")
        for fts in ("web_visits_fts", "file_events_fts"):
            upgraded.conn.execute(f"INSERT INTO {fts} ({fts},rank) VALUES ('integrity-check',1)")
    finally:
        upgraded.close()


def test_failed_import_has_no_search_result_or_partial_copy(local, monkeypatch):
    def fail(key, path, data):
        path.write_bytes(b"partial")
        raise OSError(28, "full")
    monkeypatch.setattr(uploads, "write_encrypted", fail)
    with pytest.raises(OSError):
        local.upload("example.txt", b"privatewords", 1)
    assert not uploads.search(local.store, "privatewords")
    assert not list(local.data_dir.glob(".upload-*"))
    assert not local.store.conn.execute("SELECT id FROM uploads").fetchone()


def test_truncated_upload_rejected_before_import(local):
    # Exercise the HTTP handler with an in-memory stream. Never start a server.
    cls = make_handler(local, "local", 0)
    handler = object.__new__(cls)
    handler.path = "/api/upload?name=incomplete.txt"
    handler.headers = {"Content-Length": "5000"}
    handler._allowed = lambda qs: True
    handler.rfile = io.BytesIO(b"partial")
    handler._json = lambda body, code=200: (code, body)
    assert handler.do_POST() == (400, {"error": "incomplete_upload"})
    assert not uploads.search(local.store, "incomplete")


def test_import_collision_does_not_delete_the_other_picture(local, monkeypatch):
    monkeypatch.setattr(uploads.time, "time", lambda: 900.)
    first, second = picture(local, 10), picture(local, 10)
    local.forget({"ids": [first]}, ticket_ok=True)
    assert local.image(second)


def test_picture_database_failure_does_not_fall_back_to_file_or_leave_a_copy(local, monkeypatch):
    def failed(**kwargs):
        raise OSError(28, "full")
    monkeypatch.setattr(local.store, "add", failed)
    image = io.BytesIO()
    Image.new("RGB", (10, 10)).save(image, "PNG")
    local._ocr = NS(recognize=lambda img: "")
    with pytest.raises(OSError):
        local.upload("photo.png", image.getvalue(), 1)
    assert not list(local.data_dir.rglob("*.enc")) and not uploads.search(local.store, "photo")


def test_deleting_an_upload_unpins_only_that_copy(local):
    uid = local.upload("one.txt", b"first", 1)["id"]
    removed = local.upload("two.txt", b"second", 2)["id"]
    uploads.set_lib_pins(local.store, "file", [removed, uid])
    assert local.upload_delete({"id": removed})["deleted"] == 1
    assert uploads.lib_pins(local.store)["file"] == [uid]
    assert local.upload("three.txt", b"third", 3)["id"] > removed
    assert uploads.read(local.store, local.data_dir, uid)[1] == b"first"
    assert not uploads.search(local.store, "second")


def test_delete_never_follows_linked_media_folders(local):
    source = local.data_dir / "originals"
    source.mkdir()
    original = source / "image.jpg.enc"
    original.write_bytes(b"untouched")
    try:
        (local.data_dir / "shots").symlink_to(source, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    local.store.add(ts=10, image_path="shots/image.jpg.enc", dhash="sample", app="test",
                    window_title="sample", size=(10, 10), text="sample")
    local.forget({"all": True}, ticket_ok=True)
    assert original.read_bytes() == b"untouched"


def test_drive_deletion_failure_keeps_local_records_and_allows_retry(local, monkeypatch):
    from deskmemory import cloud, drive
    cid = picture(local, 1)
    monkeypatch.setattr(cloud, "drive_token", lambda *a: "fixture")
    monkeypatch.setattr(drive, "list_backups", lambda *a: [])
    def offline(*args):
        raise drive.DriveError("offline")
    monkeypatch.setattr(drive, "list_packs", offline)
    request = {"all": True, "cloud": True}
    assert local.forget(request, ticket_ok=True) == {"error": "cloud_delete"}
    assert local.store.get(cid)
    monkeypatch.setattr(drive, "list_packs", lambda *a: [])
    assert local.forget(request, ticket_ok=True)["deleted"] == 1


@pytest.mark.parametrize("all_records", [False, True])
def test_forget_cancels_pre_delete_resumable_snapshot(local, all_records):
    from deskmemory import cloud
    cid = picture(local, 1)
    f = local.data_dir / "cloud-upload-dc1a6bbf.smbak.tmp"
    f.write_bytes(b"encrypted snapshot fixture")
    local.store.set_meta(cloud.PENDING, json.dumps({"file": f.name}))
    local.forget({"all": True} if all_records else {"ids": [cid]}, ticket_ok=True)
    assert not local.store.get_meta(cloud.PENDING)
    assert not f.exists()
