"""Encrypted backup and cleanup with a row-packed DMB1 screenshot anchor."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageChops

from deskmemory import backup, bands, cloud, crypto, delta, retention, uploads
from deskmemory.phone_records import PhoneRecords
from deskmemory.privacy import Settings
from deskmemory.store import Store
from test_cloud import fake_cloud  # noqa: F401
from test_smart_delta import T, edit, page  # noqa: F401
from test_smart_media import _local_keys  # noqa: F401

BASE = "shots/day/102030_000-1234567890abcdef1234.bands.dmr.enc"
COPY = BASE.replace(".bands.", ".reuse.bands.")
PATCH = "shots/day/102031_000-4321567890abcdef1234.dmd.enc"


def _pair(store, root, page):
    def write(rel, payload, at):
        crypto.write_encrypted(store.key, root / rel, payload)
        return store.add(ts=at, image_path=rel, dhash=str(at), app="Calc", window_title="Orders",
                         size=page.size, text="Invoice")

    image = bands.encode(page)
    assert image
    patch = delta.pack(Path(BASE).name, image, page, edit(page))
    assert patch
    return write(BASE, image, T), write(PATCH, patch, T+1)


def _verify(key, path, expected):
    with crypto.open_image(key, path) as image:
        assert image.size == expected.size
        assert ImageChops.difference(image, expected).getbbox() is None


def test_restore_band_anchor_rebuilds_refs_and_survives_deletion(tmp_path, page):
    root, new, archive = tmp_path / "old", tmp_path / "new", tmp_path / "backup.smbak"
    key = crypto.load_key(root)
    with closing(Store(root / "screenmemory.db", key)) as store:
        base, child = _pair(store, root, page)
        # Independently named identical ciphertext in a local archive.
        (root / COPY).write_bytes((root / BASE).read_bytes())
        store.add(ts=T+2, image_path=COPY, dhash="copy", app="Calc", window_title="Orders",
                  size=page.size, text="Invoice")
        backup.export_all(root, store.db_path, key, archive, with_recovery=False)
    with ZipFile(archive) as z:
        assert z.read(PATCH) == (root / PATCH).read_bytes()
    assert backup.import_all(archive, new, master=key) == dict(screenshots=3, text_only=0)
    try:
        (tmp_path / "probe").hardlink_to(root / BASE)
    except (OSError, NotImplementedError):
        pass  # Independent copies must still work on volumes without hard links.
    else:
        assert (new / BASE).samefile(new / COPY)
    with closing(Store(new / "screenmemory.db", key)) as store:
        assert store.conn.execute("SELECT child,base FROM shot_refs").fetchall() == [(child, base)]
        _verify(key, new / PATCH, edit(page))
        for rel in store.delete_captures([base]):
            (new / rel).unlink()
        assert not (new / BASE).exists()
        assert not store.conn.execute("SELECT 1 FROM shot_refs").fetchall()
        _verify(key, new / PATCH, edit(page))
        _verify(key, new / COPY, page)


def test_promoted_edit_roundtrips_without_its_band_anchor(tmp_path, page):
    root, new, archive = tmp_path / "old", tmp_path / "new", tmp_path / "keys.smbak"
    key = crypto.load_key(root)
    with closing(Store(root / "screenmemory.db", key)) as store:
        _, child = _pair(store, root, page)
        plan = retention.Plan(to_keyframe=[(child, PATCH)], smart=True)
        retention.apply_plan(store, root, plan)
        promoted = store.get(child)[1]
        assert promoted.endswith(".thumb.webp.enc")
        backup.export_all(root, store.db_path, key, archive, with_recovery=False, key_shots_only=True)
    with ZipFile(archive) as z:
        assert BASE not in z.namelist()
    assert backup.import_all(archive, new, master=key) == dict(screenshots=1, text_only=1)
    _verify(key, new / promoted, edit(page))


def test_promoting_band_anchor_skips_discarded_patch(tmp_path, page):
    key = crypto.load_key(tmp_path)
    with closing(Store(tmp_path / "screenmemory.db", key)) as store:
        base, child = _pair(store, tmp_path, page)
        # Cleanup must never read a discarded patch just to expand it.
        (tmp_path / PATCH).write_bytes(b"unreadable")
        plan = retention.Plan(to_keyframe=[(base, BASE)], to_drop=[(child, PATCH)], smart=True)
        result = retention.apply_plan(store, tmp_path, plan)
        assert (result["keyframes"], result["dropped"]) == (1, 1)
        assert not (tmp_path / PATCH).exists() and not (tmp_path / BASE).exists()
        assert store.get(child)[1] == ""
        promoted = store.get(base)[1]
        assert promoted == BASE.replace(".bands.", ".thumb.bands.")
        _verify(key, tmp_path / promoted, page)


def test_drive_pack_and_phone_exports_roundtrip_exact_pixels(tmp_path, page, fake_cloud):
    root, target = tmp_path / "old", tmp_path / "new"
    key = crypto.load_key(root)
    cloud.put_key("url", "tok", key)
    with closing(Store(root / "screenmemory.db", key)) as store:
        base, child = _pair(store, root, page)
        uploads.keep_shots(store, [base, child])
        cloud.cloud_backup(store, root, store.db_path, Settings(), now=T+60)
    assert cloud.restore(target, "tok", "url", Settings())["screenshots"] == 2
    assert (root / BASE).read_bytes() == (target / BASE).read_bytes()
    assert not delta.is_delta(crypto.decrypt_bytes(key, (target / PATCH).read_bytes()))
    _verify(key, target / PATCH, edit(page))
    records = PhoneRecords(target)
    mime, picture = records.image("screen", str(base), False)
    with Image.open(BytesIO(picture)) as png:
        assert mime == "image/png" and png.tobytes() == page.tobytes()
    mime, picture = records.image("screen", str(base), True)
    with Image.open(BytesIO(picture)) as jpeg:
        assert mime == "image/jpeg" and jpeg.size == (320, 180)
