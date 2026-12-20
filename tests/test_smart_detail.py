"""Synthetic approval UI. Never read desktop pixels, user data or real credentials."""
from io import BytesIO
from random import Random
from struct import unpack_from

import pytest
from PIL import Image, ImageChops, ImageDraw

from deskmemory import crypto, detail, preview, regions, shotcodec

LIMIT = preview.MAX_BYTES
LINES = [[("Invoice", (40, 30, 44, 17)), ("AB-123456", (88, 30, 67, 17))],
         [("PAID", (46, 72, 34, 20)), ("$1,234.01", (82, 72, 67, 20))],
         [("已付款", (32, 120, 68, 24)), ("PRIVATE_OCR_LABEL", (110, 120, 65, 24))],
         [("Settings", (46, 225, 70, 18))]]


def sample(size=(960, 540)):
    pic = Image.new("RGB", size, "#f8faff")
    draw = ImageDraw.Draw(pic)
    for line in LINES:
        for text, (x, y, w, h) in line:
            draw.text((x, y), text, fill="#102060")
    draw.line((127, 72, 127, 90), fill="red")
    draw.rectangle((110, 120, 174, 143), fill="black")  # already covered by privacy filter
    draw.line((301, 180, 301, 430), fill="#f00")
    pic.info.update(exif=b"PRIVATE_METADATA", xmp=b"PRIVATE_METADATA", icc_profile=b"PRIVATE_METADATA")
    return pic


@pytest.mark.parametrize("size,limit", [((960, 540), 4064), ((540, 960), 8160),
                                        ((1920, 1080), LIMIT)])
def test_native_details_only_with_small_context_and_no_metadata(size, limit, tmp_path):
    src = sample(size)
    boxes = detail.protected_boxes(LINES, size, limit)
    assert set(boxes) == shotcodec.text_regions(LINES[:3], size)
    data = detail.encode(src, LINES, limit)
    assert data and len(data) <= limit
    assert b"PRIVATE_METADATA" not in data and b"PRIVATE_OCR_LABEL" not in data
    assert src.info["icc_profile"] == b"PRIVATE_METADATA"
    magic, fg_bytes, scene_bytes = unpack_from(">4sII", data)
    assert magic == b"DMR1" and len(data) == 12 + fg_bytes + scene_bytes
    with Image.open(BytesIO(data[12:12+fg_bytes]), formats=("WEBP",)) as fg:
        assert fg.mode == "RGBA" and fg.size == size
        mask = Image.new("L", size)
        for box in boxes:
            mask.paste(255, box)
        assert ImageChops.difference(mask, fg.getchannel("A")).getbbox() is None
        assert fg.getpixel((301, 200)) == (0, 0, 0, 0)
    with Image.open(BytesIO(data[12+fg_bytes:]), formats=("AVIF",)) as scene:
        assert max(scene.size) <= preview.EDGE
    path = tmp_path / "shot.detail.preview.dmr.enc"
    key = bytes(range(32))
    crypto.write_encrypted(key, path, data)
    assert path.stat().st_size == len(data) + 32
    with crypto.open_image(key, path) as out:
        assert out.size == size and out.mode == "RGB"
        diff = ImageChops.difference(out, src)
        assert diff.getbbox() is not None
        assert all(diff.crop(box).getbbox() is None for box in boxes)
        assert out.crop((110, 120, 175, 144)).getbbox() is None
        assert out.getpixel((127, 85)) == (255, 0, 0)


def test_late_transaction_outranks_dates_and_ocr_duplicates_use_one_slot():
    dates = [[("2026-12-20", (10, y, 80, 14))] for y in range(6, 300, 20)]
    priority = [[("訂單編號 ＡＢ－１２３４５６", (344.5, 100, 155, 18))],
                [("已付款", (344, 150, 60, 18)), ("￥１２３．４５", (410, 150, 90, 18))],
                [("Invoice #267", (344, 180, 140, 18))]]
    size = (960, 540)
    boxes = detail.protected_boxes(dates + priority * 3, size, LIMIT)
    assert shotcodec.text_regions(priority, size).issubset(boxes)
    assert len(boxes) == 9  # eight lines, one with two words
    assert (9, 285, 91, 301) not in boxes
    assert detail.protected_boxes(dates + priority, size, LIMIT) == boxes


def test_bad_inputs_and_uninteresting_frames_skip_all_codec_work(monkeypatch):
    monkeypatch.setattr(shotcodec, "_optional", lambda *args, **kw: pytest.fail("costly trial"))
    src = sample()
    bad = [None, "bad", [], [[]], [[("Mark as paid", (2, 1, 20, 30))]],
           [[("Invoice #267", (2, 1, 920, 480))]], [[("PAID", (2, 1, 5, 8))]] * 1537,
           [[("PAID", (2, 1, 5, 8))] * 8193], [[("PAID" * 1024, (2, 1, 5, 8))]]]
    for rect in [(0, 1, 20, 0), (0, -3, 20, 4), (0, 1, 9610, 4),
                 (1, 2, 3, float("nan")), (2, 1, 0), None]:
        bad.append(LINES + [[("PAID", rect)]])
    for lines in bad:
        assert detail.encode(src, lines, LIMIT) is None
    for limit in (-1, 0, 128, None):
        assert detail.encode(src, LINES, limit) is None
    assert detail.encode(src.convert("RGBA"), LINES, LIMIT) is None
    for size in ((384, 216), (3840, 3840), (20000, 12), (0, 1440), None):
        assert not detail.protected_boxes(LINES, size, LIMIT)


def test_no_oversized_stream_or_implicit_retries(monkeypatch):
    calls = []
    src = sample()

    def fake(img, fmt, **options):
        calls.append(fmt)
        return b"x" * 2040 if fmt == "AVIF" else b"y" * 2020

    monkeypatch.setattr(shotcodec, "_optional", fake)
    monkeypatch.setattr(regions, "decode", lambda data: pytest.fail("over budget"))
    assert detail.encode(src, LINES, 2000) is None
    assert calls == ["AVIF"]
    calls.clear()
    assert detail.encode(src, LINES, 4064) is None  # container header counts too
    assert calls == ["AVIF", "WEBP"]
    monkeypatch.setattr(shotcodec, "_optional", lambda *args, **kw: None)
    assert detail.encode(src, LINES, LIMIT) is None


def test_noise_and_a_single_mismatched_pixel_decline_detail(monkeypatch):
    src = sample()
    noise = Image.frombytes("RGB", (320, 200), Random(101).randbytes(320 * 200 * 3))
    src.paste(noise, (0, 0))
    lines = [[("Approved $42.03", (0, 0, 320, 200))]]
    assert detail.encode(src, lines, LIMIT * 2) is None  # hard 32 KiB ceiling
    src = sample()
    actual = src.copy()
    actual.putpixel((127, 87), (254, 0, 0))
    monkeypatch.setattr(regions, "decode", lambda data: actual)
    assert detail.encode(src, LINES, LIMIT) is None

    def broken(data):
        raise OSError("decoder unavailable")

    monkeypatch.setattr(regions, "decode", broken)
    assert detail.encode(src, LINES, LIMIT) is None
