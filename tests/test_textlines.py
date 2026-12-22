"""12-22: each line on the screen is read once, with its letters enlarged (deskmemory/textlines.py).

The letters here are patterns of 4 x 4 blocks that the test's own engine can read at any size, so what it is
shown, how often, and where the words end up can be checked without Windows. The last test uses the real one."""
import asyncio
import re
import sys
from types import SimpleNamespace as NS

import pytest
from PIL import Image, ImageDraw

from deskmemory import ocr, textlines
from deskmemory.ocr import LangPlan, MultiOcr, chinese_in
from deskmemory.textlines import Reader, _cut, _differs, find

LOOKS, NAMES = {}, {}


def pattern(ch):
    """Upper row full, last block full, eleven blocks of its own in between."""
    bits = LOOKS.setdefault(ch, (len(LOOKS) * 787 + 331) % 2048)
    NAMES[bits] = ch
    return [True] * 4 + [bool(bits >> i & 1) for i in range(11)] + [True]


def write(d, x, y, text, size=12, ink="#222222"):
    """Returns where each character stands: [(character, (x, y, w, h))]."""
    out, b = [], size // 4
    for ch in text:
        if ch != " ":
            for i, on in enumerate(pattern(ch)):
                if on:
                    left, top = x + i % 4 * b, y + i // 4 * b
                    d.rectangle((left, top, left + b - 1, top + b - 1), fill=ink)
            out.append((ch, (x, y, 4 * b, 4 * b)))
        x += size + max(2, size // 8)
    return out


def page(size=(900, 600), color="#ffffff"):
    img = Image.new("RGB", size, color)
    return img, ImageDraw.Draw(img)


def gaps(profile, least):
    return textlines._gaps(bytes(255 if v else 0 for v in profile), least)


class Engine:
    """Reads the patterns, dark on light. slip: {character: what it takes it for} the first time it sees a sheet."""
    max_dim, by_lines, language = 2600, True, "zh-Hans-CN"

    def __init__(self, slip=None):
        self.sheets, self.slip = [], slip or {}

    def fit(self, img):
        return img

    async def read_bytes_async(self, data):
        raise AssertionError("not the whole screen")

    async def read_image_async(self, img):
        self.sheets.append(img)
        ink = img.convert("L").point([255] * 128 + [0] * 128)
        lines = []
        for top, bottom in gaps(ink.resize((1, img.height), Image.Resampling.BOX).tobytes(), 3):
            row, words = ink.crop((0, top, img.width, bottom)), []
            for a, b in gaps(row.resize((img.width, 1), Image.Resampling.BOX).tobytes(), 2):
                box = row.crop((a, 0, b, row.height)).getbbox()
                w, h = b - a, box[3] - box[1]
                if w < 8 or not .8 < w / h < 1.25:
                    continue
                on = [ink.getpixel((int(a + (i % 4 + .5) * w / 4), int(top + box[1] + (i // 4 + .5) * h / 4))) > 0 for i in range(16)]
                ch = NAMES.get(sum(v << i for i, v in enumerate(on[4:15])), "?")
                words.append((self.slip.get(ch, ch) if len(self.sheets) == 1 else ch, (a, top + box[1], w, h)))
            if words:
                lines.append(words)
        return lines


def read(reader, img):
    best, other = asyncio.run(reader.read(img))
    return ["".join(t for t, _ in line) for line in best], ["".join(t for t, _ in line) for line in other]


def places(reader, img):
    return {t: box for line in asyncio.run(reader.read(img))[0] for t, box in line}


# ---- where is text? -----------------------------------------------------------------------------
def test_lines_of_text_are_found_and_pictures_told_apart():
    img, d = page()
    write(d, 40, 30, "合同第七条关于违约责任")
    for x in (40, 160, 300):                                    # a table with borders
        d.line((x, 80, x, 200), fill="#cccccc")
        for y in range(80, 201, 24):
            d.line((40, y, 300, y), fill="#cccccc")
    write(d, 46, 86, "上海")
    write(d, 170, 110, "宁波")
    img.paste(Image.effect_noise((200, 150), 90).convert("RGB"), (500, 100))
    write(d, 712, 110, "照片旁边")                               # close to the photo
    lines, pictures = find(img)
    assert len(lines) == 4 and len(pictures) == 1
    (x0, y0, x1, y1), = (b for b in lines if b[1] < 60)
    assert abs(x0 - 40) <= 4 and x1 >= 40 + 11 * 14 - 2 and (y0, y1) == (30, 42)
    assert any(abs(b[0] - 712) <= 4 and b[2] - b[0] < 70 for b in lines)
    assert abs(pictures[0][0] - 500) <= 4 and pictures[0][3] - pictures[0][1] >= 148


def test_nothing_to_find_and_too_much():
    assert find(Image.new("RGB", (800, 600), "#336699")) == ([], [])
    assert find(Image.new("RGB", (8, 4))) == ([], [])
    lines, pictures = find(Image.effect_noise((1200, 900), 90).convert("RGB"))
    assert not lines and pictures[0][2] - pictures[0][0] > 1100


def one(img):
    lines, _ = find(img)
    parts = [part for b in lines for part in _cut(img.crop((max(0, b[0] - 3), max(0, b[1] - 2), b[2] + 3, b[3] + 2)))]
    return parts


def test_frames_underlines_and_colored_labels_are_no_letters():
    img, d = page()
    d.rounded_rectangle((40, 40, 140, 70), 5, outline="#999999")            # a button
    write(d, 60, 49, "重置")
    d.rounded_rectangle((152, 40, 262, 70), 5, fill="#1a73e8")              # one of another color close to it
    write(d, 180, 49, "查询", ink="#ffffff")
    d.rounded_rectangle((40, 100, 170, 118), 4, fill="#d50000")             # a small label
    write(d, 46, 103, "会议改到周四", ink="#ffffff")
    write(d, 40, 160, "带下划线的链接")
    d.line((40, 174, 40 + 7 * 14, 174), fill="#222222")
    parts = [p for p in one(img) if p[3] < 30]                              # (without the bare end of a frame)
    assert len(parts) == 4
    for piece, _, _, high in parts:
        assert high == 12 and piece.height == 14, (piece.size, high)        # the letters and one pixel around them
    assert sorted(color for _, _, color, _ in parts) == [(26, 115, 232), (213, 0, 0), (255, 255, 255), (255, 255, 255)]


def test_two_lines_beside_a_portrait_and_an_icon_beside_small_letters():
    img, d = page()
    d.rectangle((40, 40, 79, 79), fill="#c0504d")
    write(d, 88, 44, "王经理")
    write(d, 88, 62, "报价什么时候能给我", ink="#888888")
    d.ellipse((40, 150, 69, 179), outline="#222222", width=3)               # an icon of 30 pixels
    write(d, 80, 159, "设置")
    parts = [(piece.width // 14, high) for piece, _, _, high in one(img)]
    assert (3, 12) in parts and (9, 12) in parts and (2, 12) in parts        # none of them smaller because of its neighbor
    assert _cut(Image.effect_noise((120, 16), 90).convert("RGB")) is None    # no paper to cut from


# ---- each line once -----------------------------------------------------------------------------
TEXT = ["这批货已经清关完毕", "请提前安排好卸货的人手", "会议改到周四上午十点", "合同第七条需要重新确认", "发票抬头一定要写公司全称", "库存只剩最后十二箱"]


def screen(lines, top=40, dy=0, **kw):
    img, d = page(color=kw.pop("color", "#ffffff"))
    at = {}
    for i, t in enumerate(lines):
        at.update({(i, k): v for k, v in enumerate(write(d, 50, top + 26 * i + dy, t, **kw))})
    return img, at


def test_every_line_is_read_once_even_after_scrolling():
    engine = Engine()
    reader = Reader(engine)
    img, _ = screen(TEXT)
    assert read(reader, img) == (TEXT, [])
    assert len(engine.sheets) == 2                              # shown in two ways
    assert read(reader, img) == (TEXT, []) and len(engine.sheets) == 2
    moved, _ = screen(["图书馆的自习室要预约", *TEXT[:4]], dy=9)      # scrolled, with a new line on top
    assert read(reader, moved)[0] == ["图书馆的自习室要预约", *TEXT[:4]]
    assert len(engine.sheets) == 4 and engine.sheets[2].height < 90      # only the new one was shown


@pytest.mark.parametrize("size, ink, color", [(12, "#222222", "#ffffff"), (12, "#d4d4d4", "#1e1e1e"), (16, "#999999", "#ffffff"),
                                              (20, "#222222", "#f5f5f5"), (28, "#222222", "#ffffff"), (44, "#222222", "#ffffff")])
def test_words_are_where_they_stand(size, ink, color):
    """The black box over a password relies on it."""
    text = ["合同第七条", "需要重新确认"]
    img, d = page(color=color)
    at = write(d, 50, 40, text[0], size, ink) + write(d, 300, 200, text[1], size, ink)
    engine = Engine()
    found = places(Reader(engine), img)
    assert set(found) == {ch for ch, _ in at}
    for ch, box in at:
        assert all(abs(a - b) <= 2 for a, b in zip(found[ch], box)), (ch, box, found[ch])
    high = [b[3] for line in asyncio.run(engine.read_image_async(engine.sheets[0])) for _, b in line]
    assert min(high) >= min(19, size) and max(high) <= 45      # small letters were enlarged, large ones left alone


def test_the_second_look_adds_what_differs():
    """What the first way gets wrong the second often gets right. Only the part around it is kept."""
    line = "请提前安排好卸货的人手和叉车并且通知门口的保安留好车位"
    img, _ = screen([line])
    best, other = read(Reader(Engine(slip={"卸": "御"})), img)
    assert best == [line.replace("卸", "御")] and len(other) == 1
    assert "安排好卸货的人手" in other[0] and len(other[0]) < len(line)
    # Nothing recognized at first: the second reading is the reading.
    best, other = read(Reader(Engine(slip={"已": "-", "签": "-", "收": "-"})), screen(["已签收"])[0])
    assert best == ["已签收"] and other == []


def test_only_what_differs():
    def words(s):
        return [[(c, (0, 0, 1, 1)) for c in s]]

    def text(lines):
        return ["".join(t for t, _ in line) for line in lines]
    a = "0123456789abcdefXghijklmnopqrst"
    assert text(_differs(words(a.replace("X", "Y")), words(a), around=3)) == ["defYghi"]
    assert _differs(words("同样"), words("同样")) == [] and _differs([], words("x")) == [] and _differs(words("x"), []) == []


def test_english_is_shown_once():
    engine = Engine()
    img, _ = screen(["Container", "released"])
    assert read(Reader(engine), img)[0] == ["Container", "released"] and len(engine.sheets) == 1


def test_a_picture_is_read_as_it_is_and_once():
    img, d = page()
    write(d, 40, 40, "照片下面的说明")
    img.paste(Image.effect_noise((300, 200), 90).convert("RGB"), (100, 100))
    engine = Engine()
    reader = Reader(engine)
    read(reader, img)
    (w, h), = [s.size for s in engine.sheets][2:]
    assert 450 <= w <= 480 and 300 <= h <= 315                  # one and a half times as large, small letters around it
    read(reader, img)
    assert len(engine.sheets) == 3


def test_nothing_is_remembered_if_the_engine_fails():
    class Broken(Engine):
        async def read_image_async(self, img):
            raise OSError("engine")
    reader = Reader(Broken())
    img, _ = screen(TEXT)
    with pytest.raises(OSError):
        read(reader, img)
    assert not reader.known
    reader.engine = Engine()
    assert read(reader, img)[0] == TEXT


def test_it_forgets():
    clock = NS(t=1000.0)
    reader = Reader(Engine(), clock=lambda: clock.t)
    img, at = screen(TEXT)
    read(reader, img)
    assert len(reader.known) == 6
    x, y, w, h = at[2, 3][1]
    reader.forget([(x - 3, y - 3, x + w + 3, y + h + 3)])       # a black box over one word: its line
    assert len(reader.known) == 5
    read(reader, img)
    assert len(reader.known) == 6
    clock.t += 1000
    read(reader, screen(TEXT[:2])[0])
    clock.t += 1000                                            # what was off the screen for half an hour
    read(reader, screen(TEXT[:2])[0])
    assert len(reader.known) == 2
    reader.forget()
    assert not reader.known and not reader.last


def test_a_lot_of_lines_take_little_memory():
    assert len(textlines._small([[(c, (i * 14, 0, 12, 12)) for i, c in enumerate(TEXT[1])]])[1]) == 8 * len(TEXT[1])
    kept = textlines._small([[("a\tb", (5, 6, 7, 8)), ("c", (15, 6, 7, 8))], [("d", (1, 2, 3, 4))]], 10, 20)
    assert textlines._large(kept, 100, 200, (1000, 1000)) == [[("a b", (115, 226, 7, 8)), ("c", (125, 226, 7, 8))], [("d", (111, 222, 3, 4))]]
    assert textlines._large(kept, -20, -24, (4, 5)) == [[("a b", (0, 2, 2, 3)), ("c", (3, 2, 1, 3))], [("d", (0, 0, 1, 2))]]     # never outside


# ---- in the recognition of the app --------------------------------------------------------------
class English:
    language, max_dim, seen = "en-US", 2600, 0

    def fit(self, img):
        return img

    async def read_bytes_async(self, data):
        self.seen += 1
        return "BL 774201", [[("BL", (1, 1, 20, 10)), ("774201", (30, 1, 50, 10))]]


def app(*engines):
    m = MultiOcr.__new__(MultiOcr)
    m.engines, m.languages = list(engines), [e.language for e in engines]
    return m


def test_the_app_reads_chinese_by_lines_and_english_at_once():
    en, zh = English(), Engine(slip={"卸": "御"})
    m = app(en, zh)
    img, _ = screen(TEXT)
    text, lines = m.recognize_full(img)
    assert text.split("\n")[:3] == ["BL 774201", TEXT[0], TEXT[1].replace("卸", "御")] and "卸货" in text
    assert list(m.last_by_lang) == ["en-US", "zh-Hans-CN"] and len(lines) == 1 + 6 + 1
    assert ["".join(t for t, _ in line) for line in m.last_lines][3:] == TEXT[3:]        # each line once
    m.recognize_full(img)
    assert en.seen == 2 and len(zh.sheets) == 2
    assert m.recognize_full(img, ["en-US"])[0] == "BL 774201" and len(zh.sheets) == 2
    # Selecting text in a picture and importing one leave nothing behind.
    assert len(m.best_words(img)) == 6 and not m.readers[id(zh)].known
    assert TEXT[5] in m.recognize(img) and not m.readers[id(zh)].known


def test_if_it_fails_the_screen_is_read_as_before(capsys):
    class Broken(Engine):
        async def read_image_async(self, img):
            raise OSError("secret text")

        async def read_bytes_async(self, data):
            return "整个屏幕", [[("整个屏幕", (1, 2, 3, 4))]]
    m = app(English(), Broken())
    assert m.recognize_full(screen(TEXT)[0])[0] == "BL 774201\n整个屏幕"
    assert "OSError" in (said := capsys.readouterr().out) and "secret" not in said


def test_a_blank_screen_costs_the_chinese_engine_nothing_and_a_tiny_picture_is_read_at_once():
    class Whole(Engine):
        async def read_bytes_async(self, data):
            return "小图", [[("小图", (0, 0, 9, 9))]]
    assert app(Whole()).recognize_full(Image.new("RGB", (18, 6)))[0] == "小图"


def test_a_photo_is_also_read_as_it_is():
    class Both(Engine):
        async def read_bytes_async(self, data):
            return "整张照片", [[("整张照片", (0, 0, 9, 9))]]
    photo = Image.effect_noise((400, 300), 40).convert("RGB")
    assert "整张照片" in app(Both()).recognize(photo) and "整张照片" not in app(Both()).recognize(screen(TEXT)[0])


def test_icons_are_not_chinese():
    """Read by the Chinese engine on English screens (Windows, 12-22). Four such characters switched it on for three days."""
    icons = "俯 三园 一 河 田 口 囗 囗 囗 囗 代 日日些 乜囗 乙 日 日 曼 日 日兮日 口口 丨 尾 巧 尾\n分 回日囗徇 冈 日日 秆 目 舍 日日\n一 引 口舍 厂 口回囗囗 丿"
    assert chinese_in(icons) < 4 <= chinese_in("好的，谢谢您")
    plan = LangPlan(["en-US", "zh-Hans-CN"], {"hans": 0}, clock=lambda: 1_800_000_000)
    for _ in range(2):
        plan.pick("Shipments - Excel")
        plan.learn({"en-US": "Pending", "zh-Hans-CN": icons})
    assert plan.pick("Shipments - Excel") == ["en-US"]
    plan.learn({"zh-Hans-CN": "这批货已经清关完毕"})
    assert plan.pick("Shipments - Excel") == ["en-US", "zh-Hans-CN"]
    # Whose lines are used where each is needed once? The English engine's, unless there is real Chinese.
    a, b = ("Pending", [], ["english"]), (icons, [], ["chinese"])
    assert MultiOcr._one_of([a, b]) == ["english"] and MultiOcr._one_of([a, ("合同改好了吗", [], ["chinese"])]) == ["chinese"]


# ---- with Windows' own recognition --------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows' text recognition")
def test_small_chinese_letters_on_windows():
    """At 100% display scaling. Without Chinese recognition on this computer there is nothing to check."""
    from tools.found_screens import _WindowsPen
    m = MultiOcr()
    zh = next((e for e in m.engines if e.language.lower().startswith("zh")), None)
    if zh is None:
        return
    lines = ["这批货已经清关完毕，预计明天下午三点前送到仓库", "会议改到周四上午十点，请各部门负责人准时参加", "合同第七条关于违约责任的部分需要重新确认",
             "系统将于本周六凌晨进行维护，期间无法查询订单", "申请退款需要提供订单编号和付款截图", "医生说指标基本正常，注意休息，少熬夜"]
    img, pen, at = Image.new("RGB", (900, 420), "#ffffff"), _WindowsPen(), []
    for i in range(18):
        x, y, text = 40 + 430 * (i % 2), 30 + 40 * (i // 2), lines[i % 6]
        pen.draw(img, x, y, text, 14, True, "#222222")
        at.append((text, x, y, pen.width(text, 14, True)))

    def share(text):
        pairs = [t[i:i + 2] for t in lines for i in range(len(t) - 1) if re.fullmatch(r"[\u3400-\u9fff]{2}", t[i:i + 2])]
        return sum(p in text for p in pairs) / len(pairs)
    at_once = asyncio.run(m._at_once(img, [zh]))[0][0]
    text, words = m.recognize_full(img)
    assert share(text) >= .9 and share(text) > share(at_once), (share(at_once), share(text), text)
    # Every character read right stands where it was drawn: the black box over a password relies on it.
    checked = 0
    for text, x, y, wide in at:
        for line in m.last_lines:
            for i, (t, (a, b, w, h)) in enumerate(line):
                if len(t) == 1 and t in text and text.count(t) == 1 and x - 4 <= a <= x + wide and y - 2 <= b <= y + 20:
                    due = x + pen.width(text[:text.index(t)], 14, True)
                    assert abs(a - due) <= 5 and y - 1 <= b and b + h <= y + 21, (t, (a, b, w, h), due, y)
                    checked += 1
    assert checked > 150
    assert ocr.asyncio is asyncio
