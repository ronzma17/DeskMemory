"""Independent lossless screen bands, including the on-disk DMB1 contract."""
from io import BytesIO
from struct import pack, unpack_from

import pytest
from PIL import Image, ImageDraw

from deskmemory import bands


def _page():
    img = Image.new("RGB", (321, 203), "#e0e4ee")
    draw = ImageDraw.Draw(img)
    # Short rows at both boundaries and a tall pass-through block between.
    for top, height in ((0, 7), (11, 13), (30, 129), (174, 7), (190, 13)):
        for x in range(0, 321, 5):
            draw.line((x, top, x, top + height - 1), fill=(x % 256, 12, top))
    img.putpixel((320, 202), (255, 15, 2))
    img.info["exif"] = b"do not retain this metadata"
    return img


def test_every_rgb_pixel_survives_and_input_is_unchanged():
    img = _page()
    original = img.tobytes()
    data = bands.encode(img)
    assert data and data.startswith(b"DMB1") and img.info["exif"] not in data
    assert img.tobytes() == original
    with bands.decode(data) as restored:
        assert restored.mode == "RGB" and restored.size == img.size
        assert restored.tobytes() == original


def test_dmb1_reads_an_independently_packed_picture():
    # Plain rows 0, 3, then two equal-height transposed bands (1,2) and
    # (4,5). Check the order explicitly so encoder/decoder drift is caught.
    order = (0, 1, 2, 9, 10, 11, 3, 6, 4, 7, 5, 8, 12, 15, 13, 16, 14, 17)
    img = Image.frombytes("RGB", (3, 6), bytes(i for i in order for _ in range(3)))
    buf = BytesIO()
    img.save(buf, "WEBP", lossless=True)
    header = pack(">4s7H", b"DMB1", 3, 6, 4, 1, 0x8002, 1, 0x8002)
    with bands.decode(header + buf.getvalue()) as restored:
        assert restored.tobytes() == bytes(i for i in range(18) for _ in range(3))


def test_unsuitable_inputs_skip_encoding(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("ineligible image reached the encoder")
    monkeypatch.setattr(Image.Image, "save", fail)
    assert bands.encode(_page().convert("RGBA")) is None
    assert bands.encode(Image.new("RGB", (32, 0))) is None
    assert bands.encode(Image.new("RGB", (16384, 3))) is None
    assert bands.encode(Image.new("RGB", (80, 200))) is None
    noisy = Image.new("RGB", (32, 385))
    for y in range(0, 385, 2):
        noisy.putpixel((3, y), (1, 250, 100))
    assert bands.encode(noisy) is None


def test_failed_or_inexact_local_decoder_cannot_replace_original(monkeypatch):
    img = _page()
    damaged = img.copy()
    damaged.putpixel((0, 0), (1, 12, 0))  # one color value off by one
    monkeypatch.setattr(bands, "decode", lambda data: damaged)
    assert bands.encode(img) is None

    def unavailable(data):
        raise OSError("decoder unavailable")
    monkeypatch.setattr(bands, "decode", unavailable)
    assert bands.encode(img) is None


def test_bad_envelopes_and_vp8l_metadata_rejected_before_pillow(monkeypatch):
    data = bands.encode(_page())
    pos = 10 + 2 * unpack_from(">H", data, 8)[0]
    dims = unpack_from("<I", data, pos + 21)[0]

    def fail(*args, **kwargs):
        pytest.fail("untrusted image header reached the decoder")
    monkeypatch.setattr(Image, "open", fail)
    for offset, replacement in [
        (0, b"DMB2"), (4, pack(">H", 0)), (4, pack(">H", 16384)),
        (4, pack(">HH", 4000, 3001)), (8, pack(">H", 385)), (8, pack(">H", 2)),
        (10, pack(">H", 0x8000)), (10, pack(">H", 0x8008)),
        (pos, b"JUNK"), (pos + 4, pack("<I", 0)), (pos + 8, b"TEMP"),
        (pos + 12, b"VP8 "), (pos + 12, b"VP8X"), (pos + 12, b"ANIM"),
        (pos + 16, pack("<I", 5)), (pos + 20, b"X"),
        (pos + 21, pack("<I", dims ^ 1)), (pos + 21, pack("<I", dims | (1 << 28))),
        (pos + 21, pack("<I", dims | (1 << 29))),
    ]:
        with pytest.raises(ValueError):
            bands.decode(data[:offset] + replacement + data[offset + len(replacement):])
    # An extra chunk is invalid even when included in the RIFF length.
    extra = data + b"ANIM" + bytes(4)
    extra = extra[:pos + 4] + pack("<I", len(extra) - pos - 8) + extra[pos + 8:]
    for bad in (data[:8], data[:pos + 24], data[:-1], extra):
        with pytest.raises(ValueError):
            bands.decode(bad)
    monkeypatch.setattr(bands, "_MAX_BYTES", len(data) - 1)
    with pytest.raises(ValueError):
        bands.decode(data)


def test_too_tall_transposed_band_rejected_even_when_total_is_correct():
    data = bands.encode(_page())
    assert unpack_from(">H", data, 18)[0] == 129
    with pytest.raises(ValueError, match="rows"):
        bands.decode(data[:18] + pack(">H", 0x8000 | 129) + data[20:])
