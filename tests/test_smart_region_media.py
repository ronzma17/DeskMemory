"""A region screenshot is one opaque encrypted file until a user views it."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import zipfile

import pytest
from cryptography.exceptions import InvalidTag
from PIL import Image

from deskmemory import __main__ as cli
from deskmemory import backup, cloud, crypto, merge, osopen, packs, regions, retention, storage_metrics
from deskmemory.config import Config
from deskmemory.phone_records import PhoneRecords
from deskmemory.privacy import Settings
from deskmemory.store import Store
from test_cloud import fake_cloud  # noqa: F401
from test_smart_media import _local_keys  # noqa: F401


SIZE = (3840, 2160)
INK = (10, 35, 128)
REL = "shots/day/test.dmr.enc"
KEY_REL = "shots/day/test.thumb.dmr.enc"


@pytest.fixture(scope="module")
def layered():
    fg = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    fg.paste("white", (0, 0, SIZE[0], 120))
    fg.putpixel((3383, 49), (*INK, 255))
    one, two = BytesIO(), BytesIO()
    fg.save(one, "WEBP", lossless=True)
    Image.new("RGB", (1920, 1080), "green").save(two, "AVIF", max_threads=1)
    return regions.pack(one.getvalue(), two.getvalue())


def _add(store, root, payload, rel=REL):
    crypto.write_encrypted(store.key, root / rel, payload)
    return store.add(ts=1_800_000_000, image_path=rel, dhash="1", app="Calc",
                     window_title="Orders", size=SIZE, text="Total ABC002197")


def _check(image):
    assert image.size == SIZE and image.getpixel((3383, 49)) == INK
    assert image.getpixel((3384, 49)) == (255, 255, 255)
    assert image.getpixel((700, 600))[1] >= 120  # from the background


@pytest.mark.parametrize("smart", [True, False])
def test_region_screenshot_retained_at_native_size_after_policy_switch(tmp_path, layered, smart):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        cid = _add(store, tmp_path, layered)
        source = tmp_path / REL
        original = source.read_bytes()
        assert not original.startswith(b"DMR1") and layered not in original
        prefs = Settings(smart_storage=smart, keyframe_width=640)
        now = 1_800_000_000 + 10 * retention.DAY
        plan = retention.make_plan(store, tmp_path, prefs, now=now)
        assert plan.bytes_now == plan.bytes_kept == len(original)
        result = retention.run(store, tmp_path, prefs, now=now)
        assert result["keyframes"] == 1 and store.get(cid)[1] == KEY_REL
        assert not source.exists() and (tmp_path / KEY_REL).read_bytes() == original
        assert not packs._uses_small_copy(KEY_REL)
        with crypto.open_image(key, tmp_path / KEY_REL) as picture:
            _check(picture)


@pytest.mark.parametrize("smart", [True, False])
def test_broken_layer_stops_promotion_without_removing_the_original(tmp_path, layered, smart):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        cid = _add(store, tmp_path, layered[:-10])
        before = (tmp_path / REL).read_bytes()
        with pytest.raises(ValueError):
            retention.run(store, tmp_path, Settings(smart_storage=smart), now=1_800_000_000 + 10 * retention.DAY)
        assert store.get(cid)[1] == REL and (tmp_path / REL).read_bytes() == before
        assert not (tmp_path / KEY_REL).exists() and store.search("ABC002197")
        with pytest.raises(ValueError):
            PhoneRecords(tmp_path).image("screen", str(cid), True)


def test_damaged_encrypted_file_is_rejected_before_any_format_check(tmp_path, layered, monkeypatch):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        cid = _add(store, tmp_path, layered)
        path = tmp_path / REL
        blob = path.read_bytes()
        path.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
        monkeypatch.setattr(regions, "is_region", lambda _: pytest.fail("inspected unauthenticated data"))
        with pytest.raises(InvalidTag):
            crypto.open_image(key, path)
        with pytest.raises(InvalidTag):
            retention.make_keyframe(key, path)
        with pytest.raises(InvalidTag):
            PhoneRecords(tmp_path).image("screen", str(cid), False)
        assert path.exists() and not (tmp_path / KEY_REL).exists()


def test_drive_roundtrip_keeps_single_native_key_without_reencoding(tmp_path, layered, fake_cloud):
    src, restored = tmp_path / "src", tmp_path / "restored"
    key = crypto.load_key(src)
    cloud.put_key("url", "tok", key)
    with closing(Store(src / "screenmemory.db", key)) as store:
        _add(store, src, layered, KEY_REL)
        cloud.cloud_backup(store, src, store.db_path, Settings(), now=1_800_000_000.0)
    files, _ = fake_cloud
    blob, = [v for name, v in files.items() if name.endswith(".smpack")]
    with zipfile.ZipFile(BytesIO(blob)) as pack:
        assert set(pack.namelist()) == {"FORMAT", KEY_REL}
        assert pack.read(KEY_REL) == (src / KEY_REL).read_bytes()
    assert cloud.restore(restored, "tok", "url", Settings())["screenshots"] == 1
    assert (src / KEY_REL).read_bytes() == (restored / KEY_REL).read_bytes()
    with crypto.open_image(key, restored / KEY_REL) as picture:
        _check(picture)


def test_local_backup_and_cross_key_merge_then_phone_view(tmp_path, layered, monkeypatch):
    root, unpack, merged = (tmp_path / sub for sub in ("src", "restored", "merged"))
    archive = tmp_path / "safe.smbak"
    key, other = crypto.load_key(root), crypto.load_key(merged)
    with closing(Store(root / "screenmemory.db", key)) as store:
        _add(store, root, layered)
        backup.export_all(root, store.db_path, key, archive, with_recovery=False)
    backup.import_all(archive, unpack, master=key)
    assert (root / REL).read_bytes() == (unpack / REL).read_bytes()
    with closing(Store(unpack / "screenmemory.db", key)) as src, closing(Store(merged / "screenmemory.db", other)) as dst:
        assert merge.merge(src, unpack, dst, merged)["screens"] == 1
        cid, rel = dst.conn.execute("SELECT id, image_path FROM captures").fetchone()
        assert rel == REL and crypto.decrypt_bytes(other, (merged / rel).read_bytes()) == layered
        records = PhoneRecords(merged)
        mime, raw = records.image("screen", str(cid), False)
        with Image.open(BytesIO(raw)) as image:
            assert mime == "image/png" and image.format == "PNG"
            _check(image)
        mime, raw = records.image("screen", str(cid), True)
        with Image.open(BytesIO(raw)) as image:
            assert mime == "image/jpeg" and image.format == "JPEG" and image.size == (320, 180)
        assert list((merged / "shots").rglob("*.*")) == [merged / REL]
        original = regions.decode

        def forget(data):
            dst.delete_captures([cid])
            return original(data)

        monkeypatch.setattr(regions, "decode", forget)
        with pytest.raises(KeyError):
            records.image("screen", str(cid), True)


def test_cli_view_opens_only_a_temporary_flattened_png(tmp_path, layered, monkeypatch):
    key = crypto.load_key(tmp_path)
    crypto.write_encrypted(key, tmp_path / REL, layered)
    viewed = []

    def inspect(path):
        viewed.append(path)
        with Image.open(path) as img:
            assert path.suffix == ".png" and img.format == "PNG"
            _check(img)

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cli, "VIEW_SECONDS", 0)
    monkeypatch.setattr(osopen, "open_path", inspect)
    assert cli.show_cmd(Config(tmp_path), SimpleNamespace(key=key), 7, REL) == 0
    assert len(viewed) == 1 and not viewed[0].exists()
    assert not list((tmp_path / "DeskMemory-view").iterdir())


def test_cli_stats_count_layered_and_paced_separately(tmp_path, layered, monkeypatch, capsys):
    cfg = Config(tmp_path)
    now = 1_800_000_000
    with closing(Store(cfg.db_path, crypto.load_key(tmp_path))) as store:
        metrics = storage_metrics.Metrics()
        cid = _add(store, tmp_path, layered)
        metrics.observe(cid, now, REL, (tmp_path / REL).stat().st_size, True, 33, 0)
        for paced in (True, False):
            cid = store.add(ts=now, image_path="", dhash="2", app="Calc",
                            window_title="Orders", size=SIZE, text="Total ABC002197")
            metrics.observe(cid, now, "", 0, True, 33, 0, paced=paced)
        metrics.flush(store, now)
    original = storage_metrics.read
    monkeypatch.setattr(storage_metrics, "read", lambda db: original(db, now=now))
    assert cli._run(cfg, SimpleNamespace(cmd="stats")) == 0
    output = capsys.readouterr().out.splitlines()
    assert "DMR" in output[-2] and "Paced" in output[-2]
    assert output[-1].split()[1:9] == "3 0 0 0 1 2 2 1".split()


def test_region_data_excluded_from_msix():
    check = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/verify_msix.py"))["_key"]
    for name in ("a.dmr.enc", "B.THUMB.DMR.ENC", "c.dmr.enc.tmp"):
        with pytest.raises(ValueError, match="Possible local"):
            check("DeskMemory/" + name)
