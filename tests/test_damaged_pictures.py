"""12-24: a power cut or a crash leaves the last screenshot with its name and size on the disk, but
only zeros inside. One such file stopped cloud backup from being turned on, for good: "ValueError:
not a DeskMemory encrypted file". It has to lose its picture only, never hold up all the others."""
import io
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image

from deskmemory import cloud, delta, merge, restore, uploads
from deskmemory.crypto import load_key, open_image, write_encrypted
from deskmemory.privacy import Settings, load_settings, save_settings
from deskmemory.store import Store
from deskmemory.web import Api

from test_cloud import fake_cloud  # noqa: F401  (fixture)
from test_packs import memory, shot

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
