"""Lossless layout selection, storage and viewer compatibility."""
from io import BytesIO
from random import Random

import pytest
from PIL import Image

from deskmemory import bands, crypto, delta, regions, shotcodec
from test_smart_delta import api, edit, forget, page, save, verify  # noqa: F401


def test_a_settled_text_screen_costs_one_lossless_encode(page, monkeypatch):
    plain = ".webp", b"x" * 50_000
    tried = []
    monkeypatch.setattr(shotcodec, "_standard", lambda *a, **kw: tried.append("plain") or plain)

    def skip(*args):
        pytest.fail("unnecessary band trial")
    monkeypatch.setattr(bands, "encode", skip)
    assert shotcodec.encode(page, fast=True) == plain
    assert shotcodec.encode(page, motion=True) == plain
    assert tried == ["plain"] * 2
    # Packed rows are kept without trying the other layout ...
    limit = int(page.width * page.height * shotcodec.EXACT_LIMIT)
    monkeypatch.setattr(bands, "encode", lambda _: b"y" * limit)
    assert shotcodec.encode(page) == (".dmr", b"y" * limit)
    assert tried == ["plain"] * 2
    # ... unless there are too few text rows, or lossless is too big for this picture.
    monkeypatch.setattr(bands, "encode", lambda _: None)
    assert shotcodec.encode(page) == plain
    monkeypatch.setattr(bands, "encode", lambda _: b"y" * (limit + 1))
    assert shotcodec.encode(page) == plain
    # Colorful pictures go straight to the lossy formats.
    monkeypatch.setattr(bands, "encode", skip)
    noise = Image.frombytes("RGB", (640, 360), Random(5).randbytes(640 * 360 * 3))
    assert shotcodec.encode(noise) == plain


def test_band_recording_view_reuse_and_anchor_deletion(api, page, monkeypatch):
    # An incompressible icon keeps the anchor above the 8 KiB patch floor.
    page = page.copy()
    icon = Image.frombytes("RGB", (120, 60), Random(71).randbytes(120 * 60 * 3))
    page.paste(icon, (0, 300))
    session = delta.Session(api.store)
    cid, rel = save(api, session, page)
    assert rel.endswith(".bands.dmr.enc")
    raw = (api.data_dir / rel).read_bytes()
    assert raw.startswith(b"SMe1")
    decoded = crypto.decrypt_bytes(api.store.key, raw)
    assert decoded.startswith(bands.MAGIC)
    with Image.open(BytesIO(regions.portable(decoded))) as png:
        assert png.format == "PNG" and png.tobytes() == page.tobytes()
    verify(api, cid, page)
    child, patch = save(api, session, edit(page), 3)
    assert patch.endswith(".dmd.enc")
    verify(api, child, edit(page))
    # A volume without hard links must save an independent band picture.

    def unsupported(*args):
        raise OSError("hard links unavailable")
    monkeypatch.setattr(session, "link", unsupported)
    copy, path = save(api, session, page, 6)
    assert path.endswith(".bands.dmr.enc") and ".reuse." not in path
    forget(api, cid)
    verify(api, copy, page)
    verify(api, child, edit(page))


def test_mixed_and_preview_files_are_never_band_anchors(page):
    raw = bands.encode(page)
    prefix = "010203_000-0123456789abcdef0123"
    for suffix in [".dmr.enc", ".webp.enc", ".detail.preview.dmr.enc", ".reuse.bands.dmr.enc"]:
        assert delta.pack(prefix + suffix, raw, page, edit(page)) is None
    with pytest.raises(ValueError, match="dimensions"):
        delta._anchor(raw, prefix + ".bands.dmr.enc", (1, 1))
