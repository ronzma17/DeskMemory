"""Synthetic RGB frames only. No screen or filesystem access."""
from io import BytesIO
from random import Random

import pytest
from PIL import Image, ImageDraw, JpegImagePlugin

from deskmemory import bands, regions, shotcodec


def test_text_screen_stays_pixel_exact():
    img = Image.new("RGB", (1280, 720), "white")
    draw = ImageDraw.Draw(img)
    for y in range(10, 700, 24):
        draw.text((20, y), f"Invoice {y:06}    $1,271.01", fill="#1447af")
        draw.rectangle((230, y, 237, y + 7), outline="#dc272e")
    ext, data = shotcodec.encode(img)
    assert ext == ".dmr" and data.startswith(bands.MAGIC)
    with regions.decode(data) as result:
        assert result.size == img.size
        assert result.convert("RGB").tobytes() == img.tobytes()
    ext, data = shotcodec.encode(img, motion=True)
    assert ext == ".webp"
    assert shotcodec.image_type(data) == (ext, "image/webp")
    with Image.open(BytesIO(data)) as result:
        assert result.size == img.size
        assert result.convert("RGB").tobytes() == img.tobytes()


def test_detailed_screen_uses_full_chroma_and_dimensions(monkeypatch):
    img = Image.frombytes("RGB", (321, 179), Random(71).randbytes(321 * 179 * 3))
    calls = []
    original = Image.Image.save

    def record(self, fp, fmt, **options):
        calls.append((fmt, options))
        return original(self, fp, fmt, **options)

    monkeypatch.setattr(Image.Image, "save", record)
    ext, data = shotcodec.encode(img)
    assert ext == ".avif"
    assert shotcodec.image_type(data) == (ext, "image/avif")
    assert [fmt for fmt, _ in calls] == ["AVIF"]
    assert calls[0][1]["subsampling"] == "4:4:4"
    assert calls[0][1]["max_threads"] == 1
    with Image.open(BytesIO(data)) as result:
        assert result.format == "AVIF" and result.size == img.size
        result.load()


@pytest.mark.parametrize(("lossy_size", "expected"), [(799, ".avif"), (800, ".webp"), (None, ".webp")])
def test_expensive_lossless_copy_requires_a_substantial_saving(monkeypatch, lossy_size, expected):
    img = Image.new("RGB", (64, 64))
    blobs = {"WEBP": b"w" * 1000, "AVIF": b"a" * lossy_size if lossy_size else None}
    monkeypatch.setattr(shotcodec, "_optional", lambda image, fmt, **opts: blobs[fmt])
    assert shotcodec.encode(img)[0] == expected


@pytest.mark.parametrize("reason", ["fast", "unavailable", "broken", "wrong_size"])
def test_fallback_is_readable_full_chroma_jpeg(monkeypatch, reason):
    img = Image.new("RGB", (321, 191), "#fcecca")
    if reason == "fast":
        monkeypatch.setattr(shotcodec, "_optional", lambda *args, **kw: pytest.fail("slow codec"))
    elif reason == "unavailable":
        monkeypatch.setattr(shotcodec.features, "check_module", lambda name: False)
    else:
        original = Image.Image.save

        def broken(self, fp, fmt, **options):
            if fmt == "JPEG":
                return original(self, fp, fmt, **options)
            if reason == "wrong_size":
                return original(Image.new("RGB", (64, 64)), fp, fmt, **options)
            fp.write(b"broken")

        monkeypatch.setattr(Image.Image, "save", broken)
    ext, data = shotcodec.encode(img, fast=reason == "fast")
    assert ext == ".jpg"
    assert shotcodec.image_type(data) == (ext, "image/jpeg")
    with Image.open(BytesIO(data)) as result:
        assert result.size == img.size and JpegImagePlugin.get_sampling(result) == 0
        result.load()


def test_no_bad_bytes_when_every_codec_fails(monkeypatch):
    monkeypatch.setattr(Image.Image, "save", lambda image, fp, fmt, **opts: fp.write(b"broken"))
    with pytest.raises(OSError):
        shotcodec.encode(Image.new("RGB", (320, 180)))


def test_legacy_and_other_media_types():
    assert shotcodec.image_type(b"\x89PNG\r\n\x1a\n") == (".png", "image/png")
    for data in (b"", b"RIFFxxxxWAVE", b"\x00\x00\x00\x20ftypheic"):
        assert shotcodec.image_type(data) == (".jpg", "image/jpeg")
    with pytest.raises(ValueError):
        shotcodec.encode(Image.new("RGBA", (32, 32)))
