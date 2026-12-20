"""Mixed-format memories keep independently readable pictures after transfer."""
import io
from pathlib import Path
import runpy
import zipfile

import pytest
from PIL import Image

from deskmemory import backup, cloud, crypto, merge, packs, uploads
from deskmemory.phone_records import PhoneRecords
from deskmemory.privacy import Settings
from deskmemory.store import Store
from test_cloud import fake_cloud  # noqa: F401 (Drive fixture)


@pytest.fixture(autouse=True)
def _local_keys(monkeypatch):
    # No OS keychain in these tests.
    for module in (crypto, backup):
        monkeypatch.setattr(module, "_protect", lambda key: key)
    monkeypatch.setattr(crypto, "_unprotect", lambda key: key)


def _picture(fmt):
    out = io.BytesIO()
    image = Image.new("RGB", (1600, 400), "white")
    image.paste("navy", (299, 19, 300, 80))
    image.save(out, fmt)
    return out.getvalue()


def _save(store, folder, rel, raw, ts=1.0):
    crypto.write_encrypted(store.key, folder / rel, raw)
    return store.add(ts=ts, image_path=rel, dhash=str(ts), app="Mail",
                     window_title="Inbox", size=(1600, 400), text="Message")


def test_drive_mixes_native_images_and_legacy_small_copies(tmp_path, fake_cloud):
    old, new = tmp_path / "old", tmp_path / "new"
    key = crypto.load_key(old)
    cloud.put_key("url", "tok", key)
    paths = {"shots/d/a.thumb.webp.enc": _picture("WEBP"),
             "shots/d/b.thumb.avif.enc": _picture("AVIF")}
    legacy = "shots/d/c.thumb.jpg.enc"
    store = Store(old / "screenmemory.db", key)
    try:
        for ts, (rel, raw) in enumerate(paths.items(), 1):
            _save(store, old, rel, raw, ts)
        _save(store, old, legacy, _picture("JPEG"), 3)
        _save(store, old, "shots/d/full.avif.enc", _picture("AVIF"), 4)
        cloud.cloud_backup(store, old, old / "screenmemory.db", Settings(), now=1_800_000_000.0)
    finally:
        store.close()

    files, _ = fake_cloud
    blob, = [v for name, v in files.items() if name.endswith(".smpack")]
    with zipfile.ZipFile(io.BytesIO(blob)) as pack:
        assert set(pack.namelist()) == {"FORMAT", *paths, legacy + ".webp"}
        for rel in paths:
            assert pack.read(rel) == (old / rel).read_bytes()
    result = cloud.restore(new, "tok", "url", Settings())
    assert result["screenshots"] == 3 and result["text_only"] == 1
    for rel, raw in paths.items():
        assert crypto.decrypt_bytes(key, (new / rel).read_bytes()) == raw
        with crypto.open_image(key, new / rel) as restored:
            assert restored.width == 1600
    with crypto.open_image(key, new / legacy) as restored:
        assert restored.format == "JPEG" and restored.width == packs.WEBP_WIDTH


def test_pack_budget_counts_native_sizes(monkeypatch):
    monkeypatch.setattr(packs, "PACK_MAX", 100)
    one, two = "shots/d/a.thumb.webp.enc", "shots/d/b.thumb.avif.enc"
    assert packs._groups({one: 60, two: 60}) == [[one], [two]]


@pytest.mark.parametrize("ext", ["webp", "avif"])
def test_backup_merge_and_phone_keep_original(tmp_path, ext):
    old, new, merged = [tmp_path / folder for folder in ("old", "new", "merged")]
    archive = tmp_path / "backup.smbak"
    rel = f"shots/d/a.{ext}.enc"
    raw = _picture(ext.upper())
    key = crypto.load_key(old)
    store = Store(old / "screenmemory.db", key)
    try:
        _save(store, old, rel, raw)
        backup.export_all(old, old / "screenmemory.db", key, archive, with_recovery=False)
    finally:
        store.close()

    backup.import_all(archive, new, master=key)
    assert (old / rel).read_bytes() == (new / rel).read_bytes()
    other_key = crypto.load_key(merged)
    src = Store(new / "screenmemory.db", key)
    dst = Store(merged / "screenmemory.db", other_key)
    try:
        assert merge.merge(src, new, dst, merged)["screens"] == 1
        cid, path = dst.conn.execute("SELECT id, image_path FROM captures").fetchone()
        assert path == rel and crypto.decrypt_bytes(other_key, (merged / path).read_bytes()) == raw
        records = PhoneRecords(merged)
        assert records.image("screen", str(cid), False) == ("image/" + ext, raw)
        mime, preview = records.image("screen", str(cid), True)
        with Image.open(io.BytesIO(preview)) as thumb:
            assert mime == "image/jpeg" and thumb.format == "JPEG" and thumb.size == (320, 80)
        assert uploads.is_picture("EXPORTED." + ext.upper())
        crypto.write_encrypted(other_key, merged / path, b"invalid image")
        with pytest.raises(ValueError, match="Unreadable image"):
            records.image("screen", str(cid), True)
    finally:
        src.close()
        dst.close()


def test_msix_rejects_detached_images_and_partial_writes():
    check = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/verify_msix.py"))["_key"]
    for name in ("a.thumb.webp.enc", "B.AVIF.enc", "c.avif.enc.tmp"):
        with pytest.raises(ValueError, match="Possible local"):
            check("DeskMemory/" + name)
