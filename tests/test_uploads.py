"""12-10: pictures and files added by hand: searchable, on their own day, kept by clean-up,
in backups, carried along when two memories merge."""
import io
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS

from PIL import Image

from deskmemory import retention, uploads
from deskmemory.privacy import Settings

from test_forget import api_of
from test_web import data  # noqa: F401  (fixture)


def _png(color="white", exif_time=None):
    img = Image.new("RGB", (64, 40), color)
    buf = io.BytesIO()
    if exif_time:
        ex = Image.Exif()
        ex[306] = exif_time
        img.save(buf, "JPEG", exif=ex)
    else:
        img.save(buf, "PNG")
    return buf.getvalue()


def _docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def test_a_picture_becomes_a_screenshot_with_its_text(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api._ocr = NS(recognize=lambda img: "Booking BKG7781 confirmed")
    r = api.upload("phone photo.png", _png(), datetime(2026, 11, 3, 14, 30).timestamp())
    assert r["kind"] == "picture"
    c = api.capture(r["id"])
    assert c["app"] == uploads.UPLOAD_APP and c["title"] == "phone photo.png" and c["image"]
    assert datetime.fromtimestamp(c["ts"]).strftime("%Y-%m-%d") == "2026-11-03"
    assert [h["id"] for h in api.search("BKG7781")["hits"]] == [r["id"]]
    # a photo's own "taken" time when the page sends none
    r2 = api.upload("IMG_1.jpg", _png("red", "2025:07:04 09:15:00"), None)
    assert datetime.fromtimestamp(api.capture(r2["id"])["ts"]).strftime("%Y-%m-%d %H:%M") == "2025-07-04 09:15"
    # clean-up keeps uploaded pictures whole, however old
    plan = retention.make_plan(api.store, tmp_path, Settings(keep_screenshots_days=1, keep_keyframes_days=1, keep_text_days=1),
                               now=datetime(2027, 6, 1).timestamp())
    assert r["id"] not in [x[0] for x in plan.to_keyframe + plan.to_drop] and r["id"] not in plan.old_captures


def test_a_file_is_kept_encrypted_and_found_by_its_words(data, monkeypatch, tmp_path_factory):
    tmp_path, _ = data
    api = api_of(tmp_path)
    when = datetime(2026, 12, 2, 10, 0).timestamp()
    # Preserve the original ZIP bytes. Rebuilding the DOCX can change its timestamp.
    original = _docx("Ocean freight USD 2,450 per 40HC")
    r = api.upload("Quote Harborline.docx", original, when)
    assert r["kind"] == "file" and r["text"]
    stored = tmp_path / f"uploads/{r['id']}.enc"
    assert stored.exists() and b"Ocean freight" not in stored.read_bytes()          # encrypted at rest
    s = api.search("2,450")["uploads"]
    assert [u["name"] for u in s] == ["Quote Harborline.docx"] and "2,450" in s[0]["snippet"]
    assert [u["name"] for u in api.search("Harborline")["uploads"]] == ["Quote Harborline.docx"]
    day = api.files_day("2026-12-02")
    assert [u["name"] for u in day["uploads"]] == ["Quote Harborline.docx"] and "2026-12-02" in day["days"]
    # a file that isn't a picture though named like one is kept as a file
    assert api.upload("broken.png", b"not a picture", when)["kind"] == "file"
    # save a copy
    home = tmp_path_factory.mktemp("home"); (home / "Downloads").mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    out = api.upload_open({"id": r["id"], "how": "save"})
    assert Path(out["path"]).read_bytes() == original
    # the AI finds it too
    from deskmemory.ask import Asker
    got = Asker(api.store, None)._run_tool("search_files", {"query": "freight"})["results"]
    assert any(x.get("uploaded") and x["name"] == "Quote Harborline.docx" for x in got)
    # delete
    assert api.upload_delete({"id": r["id"]})["deleted"] and not stored.exists()
    assert api.search("2,450")["uploads"] == []


def test_uploads_go_into_backups_and_merges(data, tmp_path_factory):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api._ocr = None
    pic = api.upload("scan.png", _png(), None)
    f = api.upload("notes.txt", "remember the pallet count 37".encode(), None)
    from deskmemory import backup
    out = tmp_path_factory.mktemp("bk") / "b.smbak"
    backup.export_all(tmp_path, tmp_path / "screenmemory.db", api.store.key, out, with_recovery=False, key_shots_only=True)
    names = zipfile.ZipFile(out).namelist()
    assert f"uploads/{f['id']}.enc" in names and any(n.startswith("shots/") and "/up_" in n for n in names)
    # merge into another memory
    from deskmemory import merge
    from deskmemory.crypto import load_key
    from deskmemory.store import Store
    other = tmp_path_factory.mktemp("other")
    load_key(other)
    dst = Store(other / "screenmemory.db")
    counts = merge.merge(api.store, tmp_path, dst, other)
    assert counts["uploads"] == 1 and uploads.search(dst, "pallet count")[0]["name"] == "notes.txt"
    assert uploads.read(dst, other, uploads.search(dst, "pallet")[0]["id"])[1] == b"remember the pallet count 37"
    assert merge.merge(api.store, tmp_path, dst, other)["uploads"] == 0                # twice adds nothing
    dst.close()


def test_too_big_is_refused(data, monkeypatch):
    tmp_path, _ = data
    api = api_of(tmp_path)
    monkeypatch.setattr(uploads, "MAX", 10)
    import pytest
    with pytest.raises(ValueError):
        api.upload("big.bin", b"x" * 11, None)


def test_manage_uploads_in_storage(data):
    """12-10: Settings > Storage shows what you uploaded and how much room it takes; delete some."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    api._ocr = None
    pic = api.upload("scan.png", _png(), None)
    a = api.upload("a.txt", b"x" * 5000, None)
    b = api.upload("b.txt", b"y" * 100, None)
    items = api.uploads_list()["items"]
    assert {(i["kind"], i["name"]) for i in items} == {("picture", "scan.png"), ("file", "a.txt"), ("file", "b.txt")}
    assert all(i["disk"] > 0 for i in items)
    st = api.storage()
    assert st["uploads_n"] == 2 and st["pics_n"] == 1 and st["uploads"] == sum(i["disk"] for i in items if i["kind"] == "file")
    assert api.upload_delete({"ids": [a["id"], b["id"]]})["deleted"] == 2
    assert [i["kind"] for i in api.uploads_list()["items"]] == ["picture"] and api.storage()["uploads_n"] == 0


def test_keep_a_copy_of_a_file_it_saw(data, tmp_path_factory):
    """12-10: hover a file on the Files page > Keep a copy: it goes into the file library."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    from deskmemory.files import FileEvent
    d = tmp_path_factory.mktemp("docs")
    f = d / "Invoice 55821.txt"
    f.write_text("Invoice total USD 980")
    with api.store.lock:
        api.store.add_file_events([FileEvent(datetime(2026, 12, 9, 9, 25).timestamp(), "created", str(f), size=20)])
    r = api.upload_keep({"path": str(f)})
    assert r["kind"] == "file" and not r.get("already")
    assert api.upload_keep({"path": str(f)})["already"]                      # once is enough
    item = [x for x in api.uploads_list()["items"] if x["kind"] == "file"][0]
    assert item["src"] == str(f) and item["name"] == "Invoice 55821.txt"
    assert api.files_day("2026-12-09")["files"][0]["kept"] == r["id"]
    f.unlink()                                                               # the original goes: the copy stays
    assert api.search("USD 980")["uploads"][0]["name"] == "Invoice 55821.txt"
    import pytest
    with pytest.raises(ValueError):
        api.upload_keep({"path": str(d / "never seen.txt")})


def test_screenshot_library_keeps_screenshots(data):
    """12-10: Gallery > Keep: a screenshot goes into the screenshot library and clean-up leaves it whole."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    api._ocr = None
    with api.store.lock:
        a = api.store.conn.execute("SELECT id FROM captures WHERE image_path != '' ORDER BY id LIMIT 1").fetchone()[0]
    b = api.upload("other.png", _png(), datetime(2026, 1, 5).timestamp())["id"]
    api.store.conn.execute("UPDATE captures SET app = 'EXCEL.EXE' WHERE id = ?", (b,))   # an ordinary screenshot now
    assert api.shots_keep({"ids": [a, b]})["changed"] == 2
    assert api.shots_keep({"id": a})["changed"] == 0                         # already kept
    pics = [x for x in api.uploads_list()["items"] if x["kind"] == "picture"]
    assert {x["id"] for x in pics} == {a, b} and all(x["origin"] == "kept" for x in pics)
    d = datetime.fromtimestamp(api.capture(a)["ts"]).strftime("%Y-%m-%d")
    assert [x["kept"] for x in api.gallery(d)["shots"] if x["id"] == a] == [True]
    plan = retention.make_plan(api.store, tmp_path, Settings(keep_screenshots_days=1, keep_keyframes_days=1, keep_text_days=1),
                               now=datetime(2030, 1, 1).timestamp())
    assert a not in [x[0] for x in plan.to_keyframe + plan.to_drop] + plan.old_captures
    assert api.shots_keep({"ids": [b], "on": False})["changed"] == 1
    assert {x["id"] for x in api.uploads_list()["items"] if x["kind"] == "picture"} == {a}


def test_library_pins(data):
    """12-10: pin files / pictures to the top of their library, in your own order."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    a = api.upload("a.txt", b"a", None)["id"]
    b = api.upload("b.txt", b"b", None)["id"]
    assert api.uploads_list()["pins"] == {"file": [], "picture": []}
    r = api.lib_pins({"kind": "file", "ids": [b, a, b]})
    assert r["pins"]["file"] == [b, a]
    import pytest
    with pytest.raises(ValueError):
        api.lib_pins({"kind": "todo", "ids": [1]})


def test_todo_links_uploaded_image_and_file_without_copying_contents(tmp_path, data):
    api = api_of(tmp_path)
    api._ai_ok = lambda *a: False
    stamp = datetime.now()
    picture = api.upload("sample.png", _png(), stamp.timestamp())
    doc = api.upload("brief.txt", b"Example", stamp.timestamp())
    result = api.update_loop({"day": stamp.date().isoformat(), "action": "add",
                              "text": "Read\nReview", "item": {"attachments": [picture, doc]}})
    task = next(x for x in result["open"] if x["text"] == "Read\nReview")
    files = api.uploads_list()["items"]
    for a in task["attachments"]:
        assert any(all(row[k] == v for k, v in a.items()) and row["disk"] for row in files)
    assert [a["kind"] for a in task["attachments"]] == ["picture", "file"]
    api.update_loop({"day": task["day"], "id": task["id"], "action": "set", "item": {"attachments": []}})
    assert uploads.read(api.store, tmp_path, doc["id"]) == ("brief.txt", b"Example")
