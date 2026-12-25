"""12-24: a power cut or a crash leaves the last screenshot with its name and size on the disk, but
only zeros inside. One such file stopped cloud backup from being turned on, for good: "ValueError:
not a DeskMemory encrypted file". It has to lose its picture only, never hold up all the others.
It stopped every automatic clean-up as well: see the second half."""
import io
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import cloud, delta, drive, favs, merge, packs, restore, retention, uploads
from deskmemory.config import Config
from deskmemory.crypto import decrypt_bytes, load_key, open_image, write_encrypted
from deskmemory.privacy import Settings, load_settings, save_settings
from deskmemory.store import Store
from deskmemory.web import Api

from test_cloud import fake_cloud  # noqa: F401  (fixture)
from test_packs import memory, pack_files, picture, shot, snaps

DAY = 86400
T0 = 1_800_000_000.0


def never_written(path):
    """What the power cut leaves: the right size, only zeros."""
    path.write_bytes(bytes(path.stat().st_size))


def half_written(path):
    """The beginning reached the disk, the rest (with the tag that seals it) didn't."""
    data = path.read_bytes()
    path.write_bytes(data[:len(data) // 2] + bytes(len(data) - len(data) // 2))


DAMAGE = pytest.mark.parametrize("damage", [never_written, half_written])


def paths(store):
    return dict(store.conn.execute("SELECT ts, image_path FROM captures"))


def an_edit(root, key, store, ts):
    """A screenshot kept as what changed since another one, as the recorder does. Returns both names."""
    before = Image.new("RGB", (800, 600), "#fafafa")
    for x in range(0, 780, 30):
        before.paste(((x * 7) % 255, (x * 13) % 255, 90), (x, 40, x + 12, 560))
    after = before.copy()
    after.paste("navy", (20, 20, 60, 30))
    buf = io.BytesIO()
    before.save(buf, "WEBP", lossless=True)
    base = "shots/2026-12-20/120500_000-1234567890abcdef1234.webp.enc"
    edit = "shots/2026-12-20/120505_000-4321567890abcdef1234.dmd.enc"
    change = delta.pack(Path(base).name, buf.getvalue(), before, after)
    assert change
    for n, (rel, data) in enumerate(((base, buf.getvalue()), (edit, change))):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        write_encrypted(key, root / rel, data)
        store.add(ts=ts + n, image_path=rel, dhash=f"edit{n}", app="Calc", window_title="Orders",
                  size=(800, 600), text=f"Orders sheet {n}")
    return base, edit


@DAMAGE
def test_cloud_backup_turns_on_although_a_screenshot_is_damaged(tmp_path, fake_cloud, monkeypatch, damage):
    """The whole way, as in the window: the account has a memory from another computer, this one
    has its own with a damaged screenshot in it. They become one, and it goes up."""
    from deskmemory import ask
    files, _ = fake_cloud
    monkeypatch.setattr(cloud, "relay_call", lambda *a, **kw: {"ok": True, "user": "me@x.com", "id": "ticket"})
    monkeypatch.setattr(ask, "load_ai_key", lambda d, f: "tok")
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "me@x.com")
    a_dir, a_key, a = memory(tmp_path, "laptop")
    shot(a_dir, a_key, a, 1.0, "shots/d1/a.thumb.jpg.enc", "Laptop flight AA100")
    cloud.cloud_backup(a, a_dir, a_dir / "screenmemory.db", Settings(), now=T0)
    a.close()

    b_dir = tmp_path / "desktop"
    b_dir.mkdir()
    b_key = load_key(b_dir)
    b = Store(b_dir / "screenmemory.db", threads=True)
    shot(b_dir, b_key, b, 5.0, "shots/d2/before.jpg.enc", "Desktop invoice INV-1")
    shot(b_dir, b_key, b, 6.0, "shots/d2/cut_off.jpg.enc", "Desktop booking BK-2")
    shot(b_dir, b_key, b, 7.0, "shots/d2/after.jpg.enc", "Desktop letter LT-3")
    damage(b_dir / "shots/d2/cut_off.jpg.enc")
    left = (b_dir / "shots/d2/cut_off.jpg.enc").read_bytes()
    api = Api(b, b_dir)
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {"ok": True})
    s = load_settings(b_dir)
    s.ai_relay_url, s.ai_provider, s.google_client_id = "https://relay.test", "relay", "cid"
    save_settings(b_dir, s)
    monkeypatch.setattr(cloud, "has_drive", lambda d, s: True)

    class Now:                                    # the job runs right here instead of in the background
        def __init__(self, target, **kw):
            self.start = target
    monkeypatch.setattr("threading.Thread", Now)
    st = api.cloud_on()
    assert not st["error"] and st["done"] and st["on"], st["detail"]
    assert st["result"]["restart"] and st["result"]["merged"]["screens"] == 3
    b.close()
    assert (b_dir / "shots/d2/cut_off.jpg.enc").read_bytes() == left        # nothing here was changed
    assert restore.apply_pending(b_dir)                                    # the next start
    both = Store(b_dir / "screenmemory.db")
    for words in ("AA100", "INV-1", "BK-2", "LT-3"):
        assert both.search(words)                                          # its text came along
    assert paths(both)[6.0] == "" and all(paths(both)[t] for t in (1.0, 5.0, 7.0))
    for t in (1.0, 5.0, 7.0):
        assert open_image(both.key, b_dir / paths(both)[t]).width
    sent = cloud.cloud_backup(both, b_dir, b_dir / "screenmemory.db", load_settings(b_dir), now=T0 + DAY)
    assert sent["name"] in files and cloud.safe_to_upload(both, "TOKEN")
    both.close()


@pytest.mark.parametrize("lost", ["edit", "base"])
@DAMAGE
def test_a_screenshot_kept_as_a_change_loses_its_picture_when_either_file_is_damaged(tmp_path, damage, lost):
    src_dir, dst_dir = tmp_path / "one", tmp_path / "two"
    key = load_key(src_dir)
    with (closing(Store(src_dir / "screenmemory.db", key)) as src,
          closing(Store(dst_dir / "screenmemory.db", load_key(dst_dir))) as dst):
        base, edit = an_edit(src_dir, key, src, 1.0)
        damage(src_dir / (edit if lost == "edit" else base))
        assert merge.merge(src, src_dir, dst, dst_dir)["screens"] == 2
        got = paths(dst)
        assert got[2.0] == "" and bool(got[1.0]) == (lost == "edit")
        assert dst.search("Orders sheet 0") and dst.search("Orders sheet 1")


def test_a_file_that_is_only_busy_still_stops_the_merge(tmp_path, monkeypatch):
    """Not being able to read a file right now isn't damage: its picture must not be left behind."""
    src_dir, dst_dir = tmp_path / "one", tmp_path / "two"
    key = load_key(src_dir)
    with (closing(Store(src_dir / "screenmemory.db", key)) as src,
          closing(Store(dst_dir / "screenmemory.db", load_key(dst_dir))) as dst):
        shot(src_dir, key, src, 1.0, "shots/d1/a.jpg.enc", "one")
        read = Path.read_bytes
        monkeypatch.setattr(Path, "read_bytes", lambda p: (_ for _ in ()).throw(PermissionError("in use"))
                            if p.name == "a.jpg.enc" else read(p))
        with pytest.raises(PermissionError):
            merge.merge(src, src_dir, dst, dst_dir)


@DAMAGE
def test_a_damaged_added_file_doesnt_stop_the_merge(tmp_path, damage):
    src_dir, dst_dir = tmp_path / "one", tmp_path / "two"
    key = load_key(src_dir)
    with (closing(Store(src_dir / "screenmemory.db", key)) as src,
          closing(Store(dst_dir / "screenmemory.db", load_key(dst_dir))) as dst):
        bad = uploads.add_file(src, src_dir, b"draft of the contract", "draft.txt", 1.0)["id"]
        uploads.add_file(src, src_dir, b"the signed contract", "signed.txt", 2.0)
        damage(src_dir / f"uploads/{bad}.enc")
        assert merge.merge(src, src_dir, dst, dst_dir)["uploads"] == 1
        (uid, name), = dst.conn.execute("SELECT id, name FROM uploads")
        assert name == "signed.txt" and uploads.read(dst, dst_dir, uid)[1] == b"the signed contract"


@DAMAGE
def test_a_damaged_picture_never_goes_up(tmp_path, fake_cloud, damage):
    """Older versions can't restore a pack with one in it, so it stays out of Drive."""
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    good = ["shots/d1/a.thumb.jpg.enc", "shots/d1/sn_a.jpg.enc", "uploads/1.enc"]
    bad = ["shots/d1/b.thumb.jpg.enc", "shots/d1/sn_b.jpg.enc", "uploads/2.enc"]
    for t, rel in enumerate((good[0], good[1], bad[0], bad[1]), 1):
        shot(d, key, s, float(t), rel, f"screen {t}")
    for text in (b"kept file", b"damaged file"):
        uploads.add_file(s, d, text, "note.txt", 9.0)
    for rel in bad:
        damage(d / rel)
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    assert r["screenshots"] == 3 and set(packs.uploaded(s)) == set(good)
    pack, = pack_files(files)
    names = zipfile.ZipFile(io.BytesIO(files[pack])).namelist()
    assert {n.removesuffix(".webp") for n in names} == {"FORMAT", *good}
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + DAY)
    assert r["screenshots"] == 0 and pack_files(files) == [pack] and len(snaps(files)) == 2
    s.close()
    out = cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert out["screenshots"] == 3 and out["text_only"] == 2 and not out.get("incomplete")


@pytest.mark.parametrize("lost", ["edit", "base"])
@DAMAGE
def test_a_damaged_kept_change_doesnt_stop_the_upload(tmp_path, fake_cloud, damage, lost):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    base, edit = an_edit(d, key, s, 1.0)
    uploads.keep_shots(s, [2])
    shot(d, key, s, 9.0, "shots/d1/a.thumb.jpg.enc", "another one")
    damage(d / (edit if lost == "edit" else base))
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    assert r["name"] and set(packs.uploaded(s)) == {"shots/d1/a.thumb.jpg.enc"}
    s.close()


@pytest.mark.parametrize("lost", ["edit", "base"])
@DAMAGE
def test_everything_at_once_goes_up_without_the_damaged_change(tmp_path, fake_cloud, damage, lost):
    """Settings > More > upload all screenshots."""
    d, key, s = memory(tmp_path)
    base, edit = an_edit(d, key, s, 1.0)
    damage(d / (edit if lost == "edit" else base))
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0, full=True)
    s.close()
    new = tmp_path / "new"
    out = cloud.restore(new, "tok", "url", Settings())
    assert out["screenshots"] == 1 and out["text_only"] == 1 and not (new / edit).exists()
    assert (new / base).read_bytes() == (d / base).read_bytes()


def an_old_pack(files, data_dir, rels):
    """Up to 1.0.7 a damaged file went into a pack as it was."""
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        z.writestr("FORMAT", "DeskMemory pack v1\n")
        for rel in rels:
            z.writestr(rel, (data_dir / rel).read_bytes())
    files[pack_files(files)[0]] = blob.getvalue()


@DAMAGE
def test_a_damaged_picture_already_in_drive_doesnt_stop_a_restore(tmp_path, fake_cloud, damage):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rels = [f"shots/d1/sn_{x}.jpg.enc" for x in "abc"]
    for t, rel in enumerate(rels, 1):
        shot(d, key, s, float(t), rel, f"Receipt R-{t}")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    damage(d / rels[0])
    an_old_pack(files, d, rels)
    new = tmp_path / "new"
    out = cloud.restore(new, "tok", "url", Settings())
    assert out["screenshots"] == 2 and out["text_only"] == 1 and not out.get("incomplete")
    s2 = Store(new / "screenmemory.db")
    try:
        assert paths(s2) == {1.0: "", 2.0: rels[1], 3.0: rels[2]} and s2.search("R-1")
        assert (new / rels[1]).read_bytes() == (d / rels[1]).read_bytes()
        # The restored memory is complete: it goes up, and the damaged file leaves Drive with its pack.
        for day in range(1, 4):
            cloud.cloud_backup(s2, new, new / "screenmemory.db", Settings(), now=T0 + day * DAY)
        inside = [n for p in pack_files(files) for n in zipfile.ZipFile(io.BytesIO(files[p])).namelist()]
        assert sorted(n for n in inside if n != "FORMAT") == rels[1:]
    finally:
        s2.close()


def test_a_pack_of_which_nothing_can_be_read_is_not_taken_for_damage(tmp_path, fake_cloud):
    """Every picture unreadable is a wrong key, not a power cut: stop, and forget no picture."""
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rels = [f"shots/d1/sn_{x}.jpg.enc" for x in "ab"]
    for t, rel in enumerate(rels, 1):
        shot(d, key, s, float(t), rel, "x")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    s.close()
    for rel in rels:
        write_encrypted(b"0" * 32, d / rel, picture())
    an_old_pack(files, d, rels)
    with pytest.raises(drive.DriveError, match="damaged pack"):
        cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert not (tmp_path / "new").exists()


@DAMAGE
def test_a_file_damaged_later_never_replaces_its_good_copy_in_drive(tmp_path, fake_cloud, damage):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    rels = [f"shots/d1/sn_{x}.jpg.enc" for x in "abc"]
    for t, rel in enumerate(rels, 1):
        shot(d, key, s, float(t), rel, f"screen {t}")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0)
    first = pack_files(files)[0]
    damage(d / rels[0])
    s.delete_captures([3])                        # a deleted screenshot: its pack is built anew
    (d / rels[2]).unlink()
    for day in range(1, 4):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=T0 + day * DAY)
    assert packs.uploaded(s)[rels[0]] == first and first in files
    s.close()
    new = tmp_path / "new"
    assert cloud.restore(new, "tok", "url", Settings())["screenshots"] == 2
    assert decrypt_bytes(key, (new / rels[0]).read_bytes()) == picture()


# ---- clean-up ----------------------------------------------------------------------------------
NOON = (datetime.now().replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=12)).timestamp()


@pytest.fixture
def pc(tmp_path):
    with closing(Store(tmp_path / "screenmemory.db", load_key(tmp_path), threads=True)) as s:
        yield SimpleNamespace(store=s, root=tmp_path, key=s.key)


def one_window(pc, ts, names, text):
    """The same screen every 5 seconds: one of these pictures is worth keeping."""
    rels = [f"shots/day/{name}.jpg.enc" for name in names]
    for n, rel in enumerate(rels):
        shot(pc.root, pc.key, pc.store, ts + 5 * n, rel, text)
    return rels


def clean_up(pc, now=None, **rules):
    return retention.run(pc.store, pc.root, Settings(**rules), now=now)


def now_at(pc):
    return list(paths(pc.store).values())


def kept(pc, rel):
    """A key screenshot that opens."""
    with open_image(pc.key, pc.root / rel) as img:
        return ".thumb." in rel and img.width > 0


@pytest.mark.parametrize("bad", [1, 2, 3])
@DAMAGE
def test_clean_up_keeps_another_picture_instead_of_a_damaged_one(pc, damage, bad):
    letter = one_window(pc, NOON, "abc", "Letter LT-1 sent")
    one_window(pc, NOON + 3600, "de", "Order OR-2 paid")
    left = {}
    for rel in letter[:bad]:
        damage(pc.root / rel)
        left[rel] = (pc.root / rel).read_bytes()
    for _ in range(2):                                            # and again the next time
        clean_up(pc)
        *first, d, e = now_at(pc)
        assert first[:bad] == letter[:bad] and all((pc.root / rel).read_bytes() == b for rel, b in left.items())
        assert all(kept(pc, rel) for rel in first[bad:bad + 1]) and not any(first[bad + 1:])
        assert kept(pc, d) and e == ""
    assert [hit.frames for words in ("LT-1", "OR-2") for hit in pc.store.search(words)] == [3, 2]


@pytest.mark.parametrize("lost", ["edit", "base"])
@DAMAGE
def test_clean_up_goes_on_past_a_damaged_change(pc, damage, lost):
    """One is kept as what changed since the other: without either file there is no picture."""
    rels = an_edit(pc.root, pc.key, pc.store, NOON)
    one_window(pc, NOON + 3600, "de", "Order OR-2 paid")
    damage(pc.root / rels[lost == "edit"])
    left = [(pc.root / rel).read_bytes() for rel in rels]
    for _ in range(2):
        clean_up(pc)
        *both, d, e = now_at(pc)
        assert both == list(rels) and [(pc.root / rel).read_bytes() for rel in rels] == left
        assert kept(pc, d) and e == ""


@pytest.mark.parametrize("worth", ["keep", "drop"])
@pytest.mark.parametrize("lost", ["edit", "base"])
@DAMAGE
def test_clean_up_leaves_what_a_damaged_favorite_needs(pc, damage, lost, worth):
    """The favorite stays, whatever happens: so does the screenshot it was kept as a change of."""
    if worth == "drop":                                           # the same was on the screen 5 seconds before
        write_encrypted(pc.key, pc.root / "shots/day/a.jpg.enc", picture(80, 50))
        pc.store.add(ts=NOON + 55, image_path="shots/day/a.jpg.enc", dhash="0", app="Calc",
                     window_title="Orders", size=(80, 50), text="Orders sheet 0")
    rels = an_edit(pc.root, pc.key, pc.store, NOON + 60)
    one_window(pc, NOON + 3600, "de", "Order OR-2 paid")
    base, edit = (pc.store.conn.execute("SELECT id FROM captures WHERE image_path=?", (rel,)).fetchone()[0]
                  for rel in rels)
    favs.set_fav(pc.store, edit, True)
    plan = retention.make_plan(pc.store, pc.root, Settings())
    assert (base, rels[0]) in (plan.to_keyframe if worth == "keep" else plan.to_drop)
    damage(pc.root / rels[lost == "edit"])
    left = [(pc.root / rel).read_bytes() for rel in rels]
    for _ in range(2):
        clean_up(pc)
        *before, now_base, now_edit, d, e = now_at(pc)
        assert (now_base, now_edit) == rels and [(pc.root / rel).read_bytes() for rel in rels] == left
        assert all(kept(pc, rel) for rel in (*before, d)) and e == ""


@pytest.mark.parametrize("days", [0, 7])
@DAMAGE
def test_old_text_goes_although_a_damaged_favorite_needs_a_screenshot_of_that_time(pc, damage, days):
    rels = an_edit(pc.root, pc.key, pc.store, NOON)
    one_window(pc, NOON + 3600, "de", "Order OR-2 paid")
    favs.set_fav(pc.store, 2, True)
    damage(pc.root / rels[1])
    for deleted in (2, 0):
        r = clean_up(pc, keep_screenshots_days=days, keep_text_days=10)
        assert r["captures_deleted"] == deleted and now_at(pc) == list(rels)
    assert not pc.store.search("OR-2") and not (pc.root / "shots/day").exists()


@DAMAGE
def test_nothing_goes_because_of_a_damaged_picture_that_isnt_old_enough_yet(pc, damage):
    """A day is looked at as a whole: the morning may go if the afternoon shows the same and more."""
    a = NOON + 600
    shot(pc.root, pc.key, pc.store, a, "shots/day/a.jpg.enc", "Order OR-2")
    shot(pc.root, pc.key, pc.store, a + 5, "shots/day/b.jpg.enc", "Order OR-2\nPayment approved")
    damage(pc.root / "shots/day/b.jpg.enc")
    clean_up(pc, now=a + 2 + 7 * DAY)
    first, second = now_at(pc)
    assert kept(pc, first) and second == "shots/day/b.jpg.enc"


@DAMAGE
def test_free_up_space_goes_on_past_damaged_pictures(pc, damage):
    """Settings > Storage, by hand."""
    a, *_ = one_window(pc, NOON, "abc", "Letter LT-1 sent")
    rels = an_edit(pc.root, pc.key, pc.store, NOON + 1800)
    one_window(pc, NOON + 3600, "de", "Order OR-2 paid")
    damage(pc.root / a)
    damage(pc.root / rels[1])
    api = Api(pc.store, pc.root)
    choice = next(x for x in api.storage_plan()["choices"] if x["keep"] == 7)
    r = api.storage_clean({**choice, "smart_storage": True})
    assert not r.get("error") and r["freed"] and not api.clean_status().get("error")
    first, b, c, *both, d, e = now_at(pc)
    assert first == a and both == list(rels)
    assert kept(pc, b) and kept(pc, d) and c == e == ""


@DAMAGE
def test_the_cleanup_command_goes_on_past_a_damaged_picture(pc, damage):
    from deskmemory import __main__ as cli
    a, *_ = one_window(pc, NOON, "abc", "Letter LT-1 sent")
    damage(pc.root / a)
    assert cli.cleanup_cmd(Config(pc.root), pc.store, SimpleNamespace(yes=True)) == 0
    first, b, c = now_at(pc)
    assert first == a and kept(pc, b) and c == ""


def test_a_file_that_is_only_busy_still_stops_the_clean_up(pc, monkeypatch):
    rels = one_window(pc, NOON, "abc", "Letter LT-1 sent")
    read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda p: (_ for _ in ()).throw(PermissionError("in use"))
                        if p.name == "a.jpg.enc" else read(p))
    with pytest.raises(PermissionError):
        clean_up(pc)
    assert now_at(pc) == rels and all((pc.root / rel).exists() for rel in rels)
