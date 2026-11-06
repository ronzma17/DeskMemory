from PIL import Image, ImageDraw

from screenmemory.capture import ChangeDetector
from screenmemory.ocr import clean_text


def page(lines):
    img = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        d.text((20, 20 + i * 30), line, fill="black")
    return img


def test_identical_frame_is_skipped():
    det = ChangeDetector()
    assert det.check(page(["hello"]))[0] is True
    assert det.check(page(["hello"]))[0] is False


def test_very_different_frame_is_kept():
    det = ChangeDetector()
    det.check(page(["hello"]))
    # A screen full of different text should count as new.
    busy = page([f"line {i} " * 8 for i in range(18)])
    assert det.check(busy)[0] is True


def test_dhash_only_sees_edges():
    # dHash compares neighbouring pixels, so two flat screens (all white vs
    # all black) look identical to it. Fine for us: neither has any text.
    det = ChangeDetector()
    det.check(Image.new("RGB", (800, 600), "white"))
    assert det.check(Image.new("RGB", (800, 600), "black"))[0] is False


def test_clean_text_joins_chinese_only():
    assert clean_text("海 运 提 单 CMAU 123") == "海运提单CMAU 123"
    assert clean_text("hello world") == "hello world"


def test_normalize_real_ocr_output():
    # Lines copied from a real OCR result (2026-11-06, capture #16).
    assert clean_text("材质：木 + 铁（的比例占 5 ％") == "材质:木+铁(的比例占5%"
    assert clean_text("中文品名 : 床英文品名 : lron bed") == "中文品名:床英文品名:lron bed"
    assert clean_text("562 - 951 - 6018") == "562-951-6018"
    assert clean_text("Wood  bed") == "Wood bed"
    assert clean_text("line one\nline two") == "line one\nline two"  # keeps lines
