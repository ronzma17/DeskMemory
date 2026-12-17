"""12-16: screenshots go to Drive once, in packs, as smaller WebP copies; the database snapshot
goes by its size; what you delete leaves Drive; a new PC gets everything back."""
import io
import zipfile
from pathlib import PureWindowsPath

import pytest
from PIL import Image

from deskmemory import backup, cloud, drive, favs, packs, uploads
from deskmemory.crypto import decrypt_bytes, load_key, open_image, write_encrypted
from deskmemory.privacy import Settings
from deskmemory.store import Store

from test_cloud import fake_cloud  # noqa: F401  (fixture)

DAY = 86400
T0 = 1_800_000_000.0


def picture(w=1600, h=1000, color="navy"):
    b = io.BytesIO()
    img = Image.new("RGB", (w, h), color)
    for x in range(0, w, 40):                      # some detail, like text
        img.paste("white", (x, 100, x + 20, 120))
    img.save(b, "JPEG", quality=80)
    return b.getvalue()


def memory(tmp_path, name="old"):
    d = tmp_path / name
    d.mkdir()
    key = load_key(d)
    s = Store(d / "screenmemory.db")
    cloud.put_key("url", "tok", s.key)
    return d, key, s


def shot(d, key, s, ts, rel, text):
    (d / rel).parent.mkdir(parents=True, exist_ok=True)
    write_encrypted(key, d / rel, picture())
    return s.add(ts=ts, image_path=rel, dhash=str(ts), app="a", window_title="t", size=(1600, 1000), text=text)


def snaps(files):
    return [n for n in files if n.endswith(".smbak")]


def pack_files(files):
    return [n for n in files if n.endswith(".smpack")]


def test_only_new_screenshots_go_up_and_a_new_pc_gets_them_all(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    shot(d, key, s, 1.0, "shots/d1/a.thumb.jpg.enc", "Container CMAU1234567")
    shot(d, key, s, 2.0, "shots/d1/full.jpg.enc", "a full screenshot stays on the PC")
    r1 = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    shot(d, key, s, 3.0, "shots/d2/b.thumb.jpg.enc", "Booking ABC987654")
    shot(d, key, s, 4.0, "shots/d2/sn_x.jpg.enc", "a screenshot you took")
    r2 = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + 3600)
    s.close()
    assert r1["screenshots"] == 1 and r2["screenshots"] == 2          # each file once
    assert len(pack_files(files)) == 2 and len(snaps(files)) == 2
    for name in snaps(files):                                         # the snapshot holds no pictures
        with zipfile.ZipFile(io.BytesIO(files[name])) as z:
            assert not [n for n in z.namelist() if n.startswith("shots/")]
    first = zipfile.ZipFile(io.BytesIO(files[pack_files(files)[0]]))
    webp = decrypt_bytes(key, first.read("shots/d1/a.thumb.jpg.enc.webp"))
    small = Image.open(io.BytesIO(webp))
    assert small.format == "WEBP" and small.width == packs.WEBP_WIDTH   # the smaller Drive copy

    new = tmp_path / "new"
    out = cloud.restore(new, "tok", "url", Settings())
    assert out["screenshots"] == 3 and out["text_only"] == 1          # the full one stayed behind
    s2 = Store(new / "screenmemory.db")
    assert s2.search("CMAU1234567") and s2.search("ABC987654")
    back = open_image(key, new / "shots/d1/a.thumb.jpg.enc")
    assert back.format == "JPEG" and back.width == packs.WEBP_WIDTH   # JPEG again on the PC
    assert open_image(key, new / "shots/d2/sn_x.jpg.enc").width == 1600   # yours: kept as it was
    paths = dict(s2.conn.execute("SELECT ts, image_path FROM captures"))
    assert paths[2.0] == "" and paths[1.0] == "shots/d1/a.thumb.jpg.enc"
    # the new PC goes on from there: nothing uploaded again
    r3 = cloud.cloud_backup(s2, new, new / "screenmemory.db", Settings(), now=T0 + 2 * DAY)
    assert r3["screenshots"] == 0
    s2.close()


def test_a_big_database_goes_up_less_often_pictures_still_go(tmp_path, fake_cloud, monkeypatch):
    assert cloud.db_every(10_000_000, 1800) == 1800               # under 200 MB: with the pictures
    assert cloud.db_every(500_000_000, 1800) == 3 * 3600 and cloud.db_every(2_000_000_000, 1800) == DAY
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    monkeypatch.setattr(cloud, "DB_SMALL", 0)                     # as if it were over 200 MB: every 3 h
    shot(d, key, s, 1.0, "shots/d1/a.thumb.jpg.enc", "one")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    shot(d, key, s, 2.0, "shots/d1/b.thumb.jpg.enc", "two")
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + 1800)
    assert r.get("pictures_only") and r["screenshots"] == 1
    assert len(snaps(files)) == 1 and len(pack_files(files)) == 2
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + 3 * 3600 + 60)
    assert r["name"] and len(snaps(files)) == 2                   # 3 h later: the database too
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + 3 * 3600 + 120, gentle=False)
    assert r["name"]                                              # "Back up now": always everything
    s.close()


def test_what_you_delete_leaves_drive(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    shot(d, key, s, 1.0, "shots/d1/secret.thumb.jpg.enc", "bank statement")
    shot(d, key, s, 2.0, "shots/d1/keep.thumb.jpg.enc", "recipe")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    old_pack = pack_files(files)[0]
    s.delete_ids([1]) if hasattr(s, "delete_ids") else s.conn.execute("DELETE FROM captures WHERE id = 1")
    s.conn.commit()
    (d / "shots/d1/secret.thumb.jpg.enc").unlink()
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + DAY)
    assert old_pack in files                                      # the kept older snapshot still needs it
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + 2 * DAY)
    assert old_pack not in files                                  # two newer snapshots: gone from Drive
    for name in pack_files(files):
        assert "secret" not in "".join(zipfile.ZipFile(io.BytesIO(files[name])).namelist())
    s.close()
    out = cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert out["screenshots"] == 1 and not (tmp_path / "new/shots/d1/secret.thumb.jpg.enc").exists()


def test_many_small_packs_are_combined(tmp_path, fake_cloud, monkeypatch):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    monkeypatch.setattr(packs, "MANY_SMALL", 3)
    for i in range(4):
        shot(d, key, s, float(i), f"shots/d{i}/k{i}.thumb.jpg.enc", f"screen {i}")
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + i * DAY)
    live = {p for (p,) in s.conn.execute("SELECT DISTINCT pack FROM cloud_files")}
    assert len(live) == 2                                         # the first three combined, plus the newest
    for i in range(2):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + (5 + i) * DAY)
    assert set(pack_files(files)) == live                         # the small ones deleted once unneeded
    s.close()
    out = cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert out["screenshots"] == 4


def test_missing_pack_requires_explicit_text_recovery_and_cannot_replace_drive(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    shot(d, key, s, 1.0, "shots/d1/a.thumb.jpg.enc", "Invoice 4471")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    for name in pack_files(files):
        files.pop(name)
    new = tmp_path / "new"
    with pytest.raises(drive.DriveError, match="pack is missing"):
        cloud.restore(new, "tok", "url", Settings())
    assert not new.exists()
    out = cloud.restore(new, "tok", "url", Settings(), allow_text_only=True)
    assert out["incomplete"] and out["text_only"] == 1 and out["screenshots"] == 0
    s2 = Store(new / "screenmemory.db")
    try:
        assert s2.search("Invoice 4471")
        assert not packs.plan_tidy(s2, new)
        for full in (False, True):
            with pytest.raises(drive.DriveError, match="restore the missing files"):
                cloud.cloud_backup(s2, new, new / "screenmemory.db", Settings(), full=full)
        assert len(snaps(files)) == 1
    finally:
        s2.close()


@pytest.mark.parametrize("failure", ["list", "download", "missing_entry", "damaged", "wrong_key"])
def test_failed_pack_restore_leaves_no_database_and_can_retry(tmp_path, fake_cloud, monkeypatch, failure):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rel = "shots/day/sn_a.jpg.enc"
    shot(d, key, s, 1., rel, "saved")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    new = tmp_path / "new"
    new.mkdir()
    (new / "settings.json").write_bytes(b"unchanged")
    pack = pack_files(files)[0]
    with monkeypatch.context() as bad:
        def fail(*args):
            raise drive.DriveError("offline")
        if failure == "list":
            bad.setattr(drive, "list_packs", fail)
        elif failure == "download":
            download = drive.download
            bad.setattr(drive, "download", lambda token, fid, *a, **kw:
                        fail() if fid == pack else download(token, fid, *a, **kw))
        else:
            blob = io.BytesIO()
            if failure in ("missing_entry", "wrong_key"):
                with zipfile.ZipFile(blob, "w") as z:
                    z.writestr("FORMAT", "DeskMemory pack v1\n")
                    if failure == "wrong_key":
                        from deskmemory.crypto import encrypt_bytes
                        z.writestr(rel, encrypt_bytes(b"0" * 32, picture()))
            bad.setitem(files, pack, blob.getvalue())
        with pytest.raises(drive.DriveError):
            cloud.restore(new, "tok", "url", Settings())
    assert list(new.iterdir()) == [new / "settings.json"]
    assert (new / "settings.json").read_bytes() == b"unchanged"
    assert cloud.restore(new, "tok", "url", Settings())["screenshots"] == 1
    assert open_image(key, new / rel).width == 1600


def test_backslashes_in_legacy_pack_are_only_normalized_for_lookup(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rel = "shots/day/sn_x.jpg.enc"
    shot(d, key, s, 1., rel, "saved")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("FORMAT", "DeskMemory pack v1\n")
        z.writestr(str(PureWindowsPath(rel)), (d / rel).read_bytes())
    files[pack_files(files)[0]] = blob.getvalue()
    new = tmp_path / "new"
    assert cloud.restore(new, "tok", "url", Settings())["screenshots"] == 1
    assert (new / rel).read_bytes() == (d / rel).read_bytes()


def test_unpack_without_drive_permission_never_forgets_required_files(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rel = "shots/day/a.thumb.jpg.enc"
    shot(d, key, s, 1., rel, "saved")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    stage = tmp_path / "stage"
    archive = tmp_path / "local.smbak"
    archive.write_bytes(files[snaps(files)[0]])
    r = backup.import_all(archive, stage, master=key)
    with pytest.raises(drive.DriveError, match="sign in again"):
        cloud.finish_unpack(stage, key, r)
    staged = Store(stage / "screenmemory.db")
    try:
        assert staged.conn.execute("SELECT image_path FROM captures").fetchone()[0] == rel
        assert staged.get_meta(backup.PACKS_PENDING)
        assert packs.plan_tidy(staged, stage) == []
    finally:
        staged.close()
    assert cloud.finish_unpack(stage, key, r, "tok")["screenshots"] == 1


def test_missing_local_file_does_not_retire_a_pack_still_referenced(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rel = "shots/day/a.thumb.jpg.enc"
    shot(d, key, s, 1., rel, "saved")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    pack = pack_files(files)[0]
    (d / rel).unlink()
    for day in (1, 2):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + day * DAY)
    assert pack in files and packs.uploaded(s)[rel] == pack
    s.close()
    assert cloud.restore(tmp_path / "new", "tok", "url", Settings())["screenshots"] == 1


def test_old_windows_paths_and_protected_full_images_round_trip(tmp_path, fake_cloud):
    d, key, s = memory(tmp_path)
    rels = ["shots/day/a.thumb.jpg.enc", "shots/day/kept.jpg.enc", "shots/day/star.jpg.enc",
            "shots/day/ordinary.jpg.enc", "shots/day/sn_x.jpg.enc"]
    for i, rel in enumerate(rels, 1):
        cid = shot(d, key, s, float(i), rel, str(i))
        if i < 5:
            s.conn.execute("UPDATE captures SET image_path=? WHERE id=?", (str(PureWindowsPath(rel)), cid))
    uploads.keep_shots(s, [2])
    favs.set_fav(s, 3, True)
    favs.set_item(s, "sess", {"start": 3.5, "end": 4.5}, True)
    assert favs.ids(s) == {3, 4}
    sent = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    assert sent["screenshots"] == 3
    s.close()
    new = tmp_path / "new"
    restored = cloud.restore(new, "tok", "url", Settings())
    assert restored["screenshots"] == 3 and restored["text_only"] == 2
    s2 = Store(new / "screenmemory.db")
    try:
        assert uploads.kept_shots(s2) == {2} and favs.ids(s2) == {3, 4}
        assert [r for (r,) in s2.conn.execute("SELECT image_path FROM captures ORDER BY id")] == rels[:2] + ["", "", rels[4]]
        assert (new / rels[1]).read_bytes() == (d / rels[1]).read_bytes()
        assert not (new / rels[2]).exists() and not (new / rels[3]).exists()
        assert not packs.plan_tidy(s2, new)
        assert not s2.get_meta(backup.PACKS_PENDING)
    finally:
        s2.close()


def test_turning_backup_off_takes_the_packs_too(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    shot(d, key, s, 1.0, "shots/d1/a.thumb.jpg.enc", "x")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    dev, _ = cloud.device(s)
    s.close()
    assert packs.delete_all("TOKEN", "another-computer") == 0 and pack_files(files)
    assert packs.delete_all("TOKEN", dev) == 1 and not pack_files(files)
    assert drive.list_packs("TOKEN") == []


def test_two_computers_merged_dont_upload_the_same_screenshots_twice(tmp_path, fake_cloud):
    """12-16: a merge copies the other computer's pictures (renamed when the name is taken) and
    points at its packs: nothing goes up a second time, and a new PC still gets everything."""
    from deskmemory import merge
    files, _ = fake_cloud
    a_dir, key, a = memory(tmp_path, "laptop")
    shot(a_dir, key, a, 1.0, "shots/d1/x.thumb.jpg.enc", "Laptop flight AA100")
    shot(a_dir, key, a, 2.0, "shots/d1/y.thumb.jpg.enc", "Laptop hotel booking")
    cloud.cloud_backup(a, a_dir, a_dir / "screenmemory.db", Settings(), now=T0)
    assert len(pack_files(files)) == 1
    b_dir = tmp_path / "desktop"                         # the other computer: same account, same key
    b_dir.mkdir()
    b = Store(b_dir / "screenmemory.db", key=a.key)
    shot(b_dir, key, b, 5.0, "shots/d1/x.thumb.jpg.enc", "Desktop spreadsheet")   # same file name: a clash
    merge.merge(a, a_dir, b, b_dir)
    rows = dict(b.conn.execute("SELECT rel, entry FROM cloud_files"))
    assert rows == {"shots/d1/m2-x.thumb.jpg.enc": "shots/d1/x.thumb.jpg.enc", "shots/d1/y.thumb.jpg.enc": "shots/d1/y.thumb.jpg.enc"}
    r = cloud.cloud_backup(b, b_dir, b_dir / "screenmemory.db", Settings(), now=T0 + DAY)
    assert r["screenshots"] == 1                          # only the desktop's own one went up
    assert len(pack_files(files)) == 2
    a.close()
    b.close()
    out = cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert out["screenshots"] == 3 and out["text_only"] == 0
    s = Store(tmp_path / "new/screenmemory.db")
    assert s.search("AA100") and s.search("spreadsheet")
    renamed = dict(s.conn.execute("SELECT ts, image_path FROM captures"))[1.0]
    assert renamed == "shots/d1/m2-x.thumb.jpg.enc" and open_image(key, tmp_path / "new" / renamed).width == packs.WEBP_WIDTH
    s.close()


def test_different_keys_just_upload_again(tmp_path, fake_cloud):
    files, _ = fake_cloud
    a_dir, key, a = memory(tmp_path, "one")
    shot(a_dir, key, a, 1.0, "shots/d1/x.thumb.jpg.enc", "one")
    cloud.cloud_backup(a, a_dir, a_dir / "screenmemory.db", Settings(), now=T0)
    b_dir = tmp_path / "two"
    b_dir.mkdir()
    b = Store(b_dir / "screenmemory.db", key=load_key(b_dir))
    assert packs.carry(a, b, [("shots/d1/x.thumb.jpg.enc", "shots/d1/x.thumb.jpg.enc")]) == 0
    a.close()
    b.close()


def test_explicit_full_upload_still_restores_ordinary_screenshots(tmp_path, fake_cloud):
    d, key, s = memory(tmp_path)
    rel = "shots/day/ordinary.jpg.enc"
    shot(d, key, s, 4.0, rel, "ordinary")
    assert rel not in packs.missing(s, d)
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0, full=True)
    s.close()
    new = tmp_path / "new"
    cloud.restore(new, "tok", "url", Settings())
    assert (new / rel).read_bytes() == (d / rel).read_bytes()
