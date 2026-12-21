"""Exercise independent consumers of encrypted single-hop lossless screenshots."""
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PIL import Image, ImageChops, ImageDraw

from deskmemory import __main__ as cli
from deskmemory import backup, cloud, crypto, delta, merge, osopen, packs, storage_metrics, uploads
from deskmemory.config import Config
from deskmemory.phone_records import PhoneRecords
from deskmemory.privacy import Settings
from deskmemory.store import Store
from test_cloud import fake_cloud  # noqa: F401
from test_smart_media import _local_keys  # noqa: F401


SIZE = (3840, 2160)
BASE = "shots/2026-12-20/120500_000-1234567890abcdef1234.webp.enc"
# Earlier filename emulates a wall-clock adjustment while recording.
PATCH = "shots/2026-12-20/120100_000-4321567890abcdef1234.dmd.enc"
NATIVE = PATCH.removesuffix(".dmd.enc") + ".webp.enc"
T = 1_800_000_000


@pytest.fixture(scope="module")
def native():
    before = Image.new("RGB", SIZE, "#fafafa")
    draw = ImageDraw.Draw(before)
    for y in range(30, 2020, 28):
        for x in range(10, 3520, 420):
            draw.text((x, y), f"Ref INV-{1000*y+x}    USD {x}.{y % 100:02d}", fill="#17315a")
    after = before.copy()
    after.putpixel((3815, 2101), (10, 21, 93))
    after.putpixel((5, 5), (252, 132, 12))
    buf = BytesIO()
    before.save(buf, "WEBP", lossless=True)
    payload = buf.getvalue()
    patch = delta.pack(Path(BASE).name, payload, before, after)
    assert patch and len(patch) < len(payload) // 4
    return payload, patch, after


def _write(store, root, native, rel=PATCH):
    def add(path, data, ts):
        crypto.write_encrypted(store.key, root / path, data)
        return store.add(ts=ts, image_path=path, dhash=str(ts), app="Calc", window_title="Orders",
                         size=SIZE, text=f"Invoice ID {ts}")
    return add(BASE, native[0], T), add(rel, native[1], T+1)


def _check(image, native):
    assert image.size == SIZE and ImageChops.difference(image.convert("RGB"), native[2]).getbbox() is None


def test_local_backup_keeps_compact_data_and_closed_dependencies(tmp_path, native):
    root, target, archive = tmp_path / "old", tmp_path / "new", tmp_path / "a.smbak"
    key = crypto.load_key(root)
    with closing(Store(root / "screenmemory.db", key)) as store:
        base, child = _write(store, root, native)
        # A pending file in the same folder does not belong to this snapshot.
        pending = PATCH.replace("120100", "120101")
        crypto.write_encrypted(key, root / pending, native[1])
        backup.export_all(root, store.db_path, key, archive, with_recovery=False)
    with ZipFile(archive) as z:
        assert pending not in z.namelist()
        assert z.namelist().index(BASE) < z.namelist().index(PATCH)
        assert z.read(PATCH) == (root / PATCH).read_bytes()
        assert z.read(BASE) == (root / BASE).read_bytes()
    assert backup.import_all(archive, target, master=key) == {"screenshots": 2, "text_only": 0}
    with crypto.open_image(key, target / PATCH) as image:
        _check(image, native)
    with closing(Store(target / "screenmemory.db", key)) as store:
        assert store.conn.execute("SELECT base FROM shot_refs WHERE child=?", (child,)).fetchone() == (base,)
        for rel in store.delete_captures([base]):
            (target / rel).unlink(missing_ok=True)
        assert not (target / BASE).exists()
        with crypto.open_image(key, target / store.get(child)[1]) as image:
            _check(image, native)


def test_incomplete_local_archive_cannot_activate_a_dependent_picture(tmp_path, native):
    root, target = tmp_path / "old", tmp_path / "new"
    archive, broken = tmp_path / "a.smbak", tmp_path / "broken.smbak"
    key = crypto.load_key(root)
    with closing(Store(root / "screenmemory.db", key)) as store:
        _write(store, root, native)
        backup.export_all(root, store.db_path, key, archive, with_recovery=False)
    with ZipFile(archive) as src, ZipFile(broken, "w") as dst:
        for name in src.namelist():
            if name != BASE:
                dst.writestr(name, src.read(name))
    with pytest.raises(ValueError, match="Missing screenshot anchor"):
        backup.import_all(broken, target, master=key)
    assert not (target / crypto.KEY_FILE).exists()


@pytest.mark.parametrize("supported", [True, False])
def test_local_restore_relinks_identical_copies_only_when_supported(tmp_path, native, monkeypatch, supported):
    root, target = tmp_path / "old", tmp_path / "new"
    archive = tmp_path / "a.smbak"
    key = crypto.load_key(root)
    reuse = BASE.replace(".webp.", ".reuse.webp.")
    with closing(Store(root / "screenmemory.db", key)) as store:
        _write(store, root, native)
        try:
            os.link(root / BASE, root / reuse)
        except OSError:
            pytest.skip("Hard links unavailable")
        store.add(ts=T+2, image_path=reuse, dhash="3", app="Calc", window_title="Orders", size=SIZE, text="Invoice")
        backup.export_all(root, store.db_path, key, archive, with_recovery=False)
    if not supported:
        def unsupported(*args, **kwargs):
            raise OSError("No links on this volume")
        monkeypatch.setattr(os, "link", unsupported)
    assert backup.import_all(archive, target, master=key)["screenshots"] == 3
    assert (target / BASE).samefile(target / reuse) == supported
    assert (target / reuse).read_bytes() == (root / BASE).read_bytes()
    assert not list(target.rglob("*.tmp"))


def test_reuse_never_trusts_a_matching_zip_crc_alone(tmp_path):
    first, other = tmp_path / "base.webp.enc", tmp_path / "other.reuse.webp.enc"
    first.write_bytes(bytes(200_000) + b"a")
    other.write_bytes(bytes(200_000) + b"b")
    backup._restore_links({(200_001, 0): [first, other]})
    assert not first.samefile(other) and other.read_bytes().endswith(b"b")


@pytest.mark.parametrize("missing", [True, False])
def test_missing_or_changed_anchor_never_replaces_a_good_archive(tmp_path, native, missing):
    root, archive = tmp_path / "old", tmp_path / "a.smbak"
    key = crypto.load_key(root)
    archive.write_bytes(b"earlier backup")
    with closing(Store(root / "screenmemory.db", key)) as store:
        _write(store, root, native)
        if missing:
            (root / BASE).unlink()
        else:
            crypto.write_encrypted(key, root / BASE, native[0]+b"other")
        with pytest.raises(ValueError, match="anchor"):
            backup.export_all(root, store.db_path, key, archive, with_recovery=False)
        assert archive.read_bytes() == b"earlier backup" and not list(tmp_path.rglob("*.tmp"))


def test_partial_backup_sends_no_unselected_anchor(tmp_path, native):
    root, target, archive = tmp_path / "old", tmp_path / "new", tmp_path / "a.smbak"
    key = crypto.load_key(root)
    kept = PATCH.replace(".dmd.", ".thumb.dmd.")
    with closing(Store(root / "screenmemory.db", key)) as store:
        _write(store, root, native, kept)
        backup.export_all(root, store.db_path, key, archive, with_recovery=False, key_shots_only=True)
    with ZipFile(archive) as z:
        assert BASE not in z.namelist() and crypto.decrypt_bytes(key, z.read(kept)).startswith(b"RIFF")
    assert backup.import_all(archive, target, master=key) == {"screenshots": 1, "text_only": 1}
    assert not (target / BASE).exists()
    with crypto.open_image(key, target / kept) as image:
        _check(image, native)


def test_individually_kept_delta_roundtrips_through_drive_without_anchor(tmp_path, native, fake_cloud):
    root, target = tmp_path / "old", tmp_path / "new"
    key = crypto.load_key(root)
    cloud.put_key("url", "tok", key)
    with closing(Store(root / "screenmemory.db", key)) as store:
        _, child = _write(store, root, native)
        uploads.keep_shots(store, [child])
        assert list(packs.missing(store, root)) == [PATCH]
        size = packs._pack_sizes(root, key, [PATCH])[PATCH]
        assert size == (root / BASE).stat().st_size + (root / PATCH).stat().st_size
        cloud.cloud_backup(store, root, store.db_path, Settings(), now=T+60)
    files, _ = fake_cloud
    blob, = [v for k, v in files.items() if k.endswith(".smpack")]
    with ZipFile(BytesIO(blob)) as z:
        assert set(z.namelist()) == {"FORMAT", PATCH}
        assert crypto.decrypt_bytes(key, z.read(PATCH)).startswith(b"RIFF")
    result = cloud.restore(target, "tok", "url", Settings())
    assert result["screenshots"] == result["text_only"] == 1 and not (target / BASE).exists()
    with crypto.open_image(key, target / PATCH) as image:
        _check(image, native)
    with closing(Store(target / "screenmemory.db", key)) as store:
        assert not packs.missing(store, target)
        assert packs._pack_sizes(target, key, [PATCH])[PATCH] == (target / PATCH).stat().st_size


def test_merge_detaches_before_renaming_and_rekeying(tmp_path, native):
    root, target = tmp_path / "one", tmp_path / "two"
    first, second = crypto.load_key(root), crypto.load_key(target)
    with closing(Store(root / "screenmemory.db", first)) as src, closing(
            Store(target / "screenmemory.db", second)) as dst:
        _write(src, root, native)
        for name in (BASE, NATIVE):
            crypto.write_encrypted(second, target / name, b"occupied")
        assert merge.merge(src, root, dst, target)["screens"] == 2
        assert merge.merge(src, root, dst, target)["screens"] == 0
        child = dst.conn.execute("SELECT image_path FROM captures WHERE ts=?", (T+1,)).fetchone()[0]
        assert Path(child).name == "m2-" + Path(NATIVE).name
        assert crypto.decrypt_bytes(second, (target / NATIVE).read_bytes()) == b"occupied"
        with crypto.open_image(second, target / child) as image:
            _check(image, native)


def test_phone_thumb_and_full_resolution_and_late_forget(tmp_path, native, monkeypatch):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        _, child = _write(store, tmp_path, native)
        phone = PhoneRecords(tmp_path)
        mime, raw = phone.image("screen", str(child), False)
        assert mime == "image/webp" and raw.startswith(b"RIFF")
        with Image.open(BytesIO(raw)) as image:
            _check(image, native)
        monkeypatch.setattr(delta, "resolve", lambda *a: pytest.fail("redundant full encode for preview"))
        mime, small = phone.image("screen", str(child), True)
        assert mime == "image/jpeg" and Image.open(BytesIO(small)).size == (320, 180)
        original = delta.decode

        def forget(*args):
            store.delete_captures([child])
            return original(*args)
        monkeypatch.setattr(delta, "decode", forget)
        with pytest.raises(KeyError):
            phone.image("screen", str(child), True)


def test_cli_uses_real_image_bytes_and_removes_temporary_copy(tmp_path, native, monkeypatch):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        _, child = _write(store, tmp_path, native)
        opened = []

        def inspect(path):
            opened.append(path)
            assert path.suffix == ".webp"
            with Image.open(path) as image:
                _check(image, native)
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
        monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(cli, "VIEW_SECONDS", 0)
        monkeypatch.setattr(osopen, "open_path", inspect)
        assert cli.show_cmd(Config(tmp_path), store, child, PATCH) == 0
        assert len(opened) == 1 and not opened[0].exists()
        assert not list((tmp_path / "DeskMemory-view").iterdir())


def test_cli_stats_count_linked_bytes_once_and_preview_separately(tmp_path, native, monkeypatch, capsys):
    cfg = Config(tmp_path)
    with closing(Store(cfg.db_path, crypto.load_key(tmp_path))) as store:
        _write(store, tmp_path, native)
        reuse = BASE.replace(".webp.", ".reuse.webp.")
        preview = BASE.replace(".webp.", ".preview.webp.")
        try:
            os.link(tmp_path / BASE, tmp_path / reuse)
        except OSError:
            pytest.skip("Hard links unavailable")
        crypto.write_encrypted(store.key, tmp_path / preview, b"preview")
        assert cli._screenshot_bytes(cfg.shots_dir) == sum((tmp_path / r).stat().st_size for r in [BASE, PATCH, preview])
        for n, rel in enumerate((reuse, preview), 2):
            store.add(ts=T+n, image_path=rel, dhash=str(n), app="Calc", window_title="Invoice", size=SIZE, text="USD")
    monkeypatch.setattr(storage_metrics, "read", lambda db: [
        dict(day="2026-12-20", frames=4, webp=1, avif=0, jpeg=0, dmr=0, delta=1, duplicate=1,
             preview=1, ocr_only=0, budget_only=0, paced_only=0, db_bytes=0, image_bytes=0, peak_rss=0, p95_ms=25)])
    assert cli._run(cfg, SimpleNamespace(cmd="stats")) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any("3 full, 0 key, 0 text only, 1 preview only" in row for row in lines)
    assert "Delta Reused Preview" in lines[-2] and lines[-1].split()[9:12] == ["1", "1", "1"]


def test_msix_rejects_incremental_media():
    check = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/verify_msix.py"))["_key"]
    for name in ("new.dmd.enc", "B.THUMB.DMD.ENC", "c.dmd.enc.tmp", "d.reuse.webp.enc", "e.preview.webp.enc"):
        with pytest.raises(ValueError, match="Possible local"):
            check("DeskMemory/" + name)
