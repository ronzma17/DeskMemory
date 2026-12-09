from PIL import Image, ImageDraw

from deskmemory.capture import ChangeDetector
from deskmemory.ocr import clean_text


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


def test_photographs_the_screen_you_work_on(monkeypatch):
    # Two screens: the laptop (1920 wide) and a monitor on its LEFT (starts at -2560).
    from deskmemory import capture, display
    mons = [{"left": -2560, "top": 0, "width": 4480, "height": 1440},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": -2560, "top": 0, "width": 2560, "height": 1440}]
    monkeypatch.setattr(display, "front_window_center", lambda: (-1200, 700))
    assert capture.pick_monitor(capture.FOLLOW, mons) == 2           # window on the left screen
    monkeypatch.setattr(display, "front_window_center", lambda: (900, 500))
    assert capture.pick_monitor(capture.FOLLOW, mons) == 1
    monkeypatch.setattr(display, "front_window_center", lambda: None)  # nothing in front
    assert capture.pick_monitor(capture.FOLLOW, mons) == 1
    assert capture.pick_monitor(5, mons) == 1                        # screen 5 unplugged: main one
    assert capture.pick_monitor(0, mons) == 0                        # "all screens" still works
