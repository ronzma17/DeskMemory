"""Can this computer read who is waiting for whom? Tried on MADE-UP mail and chat windows.

    python tools/found_screens.py              # draws 16 windows in two sizes, reads them, prints a table
    python tools/found_screens.py --save DIR   # also keeps the pictures, to look at one that went wrong

"Found on screen" depends on the text recognition of the computer. This draws the windows with the fonts
installed here, reads them with the same recognition as the recorder, and checks what deskmemory/talks.py
makes of them. Nothing of yours is read or sent. Safe to paste.
"""
from __future__ import annotations

import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from deskmemory import talks  # noqa: E402
from deskmemory.talks import ME, THEM  # noqa: E402

NOW = datetime(2026, 12, 21, 17, 0).timestamp()
LATIN = ("segoeui.ttf", "/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf", "DejaVuSans.ttf")
HAN = ("msyh.ttc", "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Light.ttc",
       "NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "simsun.ttc")
LIGHT = dict(nav="#2e2e2e", list="#ededed", pane="#f5f5f5", bar="#f5f5f5", me="#95ec69", them="#ffffff", ink="#111111", ink_me="#111111", soft="#8a8a8a", line="#d9d9d9")
DARK = dict(nav="#1a1a1a", list="#232323", pane="#111111", bar="#1b1b1b", me="#3eb575", them="#2c2c2c", ink="#e6e6e6", ink_me="#0b0b0b", soft="#7d7d7d", line="#000000")
GREEN = dict(LIGHT, nav="#f0f2f5", list="#ffffff", pane="#efeae2", bar="#f0f2f5", me="#d9fdd3")
VIOLET = dict(LIGHT, nav="#ebebeb", list="#f5f5f5", pane="#ffffff", bar="#ffffff", me="#e8ebfa", them="#f0f0f0")
BLUE = dict(LIGHT, nav="#e9e9eb", list="#f2f2f4", pane="#ffffff", bar="#ffffff", me="#0a7cff", them="#e9e9eb", ink_me="#ffffff")


def _font(size: int, han: bool):
    for name in HAN if han else LATIN:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return None


class Screen:
    """Draws, and remembers where each word stands (used where there is no text recognition)."""
    def __init__(self, k: float, color: str, size=(1500, 900)):
        self.k, self.img = k, Image.new("RGB", (int(size[0] * k), int(size[1] * k)), color)
        self.d, self.lines = ImageDraw.Draw(self.img), []

    def box(self, x0, y0, x1, y1, fill, r=0):
        self.d.rounded_rectangle([int(v * self.k) for v in (x0, y0, x1, y1)], int(r * self.k), fill=fill)

    def text(self, x, y, s, size=14, fill="#111111") -> float:
        """Returns where it ends."""
        px, line, cx = max(8, round(size * self.k)), [], x * self.k
        for piece in re.findall(r"[\u2e80-\uffff]+|[^\u2e80-\uffff]+", s):
            han = piece[0] >= "\u2e80"
            font = _font(px, han)
            self.d.text((cx, y * self.k), piece, font=font, fill=fill)
            at = cx
            for word in piece if han else re.findall(r"\S+|\s+", piece):
                w = font.getlength(word)
                if word.strip():
                    line.append((word, (at, y * self.k, w, px * 1.1)))
                at += w
            cx = at
        self.lines.append(line)
        return cx / self.k

    def width(self, s, size) -> float:
        px = max(8, round(size * self.k))
        return sum(_font(px, p[0] >= "\u2e80").getlength(p) for p in re.findall(r"[\u2e80-\uffff]+|[^\u2e80-\uffff]+", s)) / self.k


def chat(k, who, said, look, sub="", hint="", pictures=True, group=False):
    s = Screen(k, look["pane"])
    s.box(0, 0, 62, 900, look["nav"])
    s.box(62, 0, 340, 900, look["list"])
    s.box(340, 0, 341, 900, look["line"])
    zh = any(c > "\u2e80" for c in who)
    for n, (a, b, c) in enumerate([("Lily 张", "提单收到了", "16:20"), ("物流群", "[图片]", "15:02"), ("Kevin", "ok 明天见", "昨天")] if zh
                                  else [("Lily Zhang", "BL received", "16:20"), ("Warehouse", "Photo", "15:02"), ("Kevin Wu", "ok see you", "Mon")]):
        s.text(130, 22 + 70 * n, a, 14, look["ink"])
        s.text(130, 44 + 70 * n, b, 12, look["soft"])
        s.text(292, 24 + 70 * n, c, 11, look["soft"])
    s.text(364, 20, who, 17, look["ink"])
    if sub:
        s.text(364, 42, sub, 11, look["soft"])
    s.box(341, 62, 1500, 63, look["line"])
    s.box(341, 760, 1500, 900, look["bar"])
    s.box(341, 760, 1500, 761, look["line"])
    if hint:
        s.text(372, 790, hint, 14, look["soft"])
    y = 740 - sum(66 if group and m[0] == THEM else 50 for m in said)
    s.text(890, y - 40, "14:05", 11, look["soft"])
    for side, text, *name in said:
        w = s.width(text, 14.5) + 24
        if group and side == THEM:
            s.text(420, y, name[0], 11.5, look["soft"])
            y += 18
        x = (418 if pictures else 364) if side == THEM else 1500 - (78 if pictures else 26) - w
        s.box(x, y, x + w, y + 38, look["them" if side == THEM else "me"], 6)
        if pictures:
            s.box(*((364, y, 402, y + 38) if side == THEM else (1438, y, 1476, y + 38)), "#b08070", 4)
        s.text(x + 12, y + 9, text, 14.5, look["ink" if side == THEM else "ink_me"])
        y += 50
    return s


def mail(k, subject, sender, to, when, body, zh=False, note="", second=None):
    s = Screen(k, "#ffffff")
    s.box(0, 0, 1500, 46, "#0f6cbd")
    s.text(24, 12, "Outlook", 16, "#ffffff")
    s.box(0, 46, 200, 900, "#f3f3f3")
    for n, x in enumerate(("收件箱 12", "已发送邮件", "草稿", "已删除邮件") if zh else ("Inbox 12", "Sent Items", "Drafts", "Deleted Items")):
        s.text(24, 80 + 34 * n, x, 13)
    s.box(200, 46, 520, 900, "#fafafa")
    s.box(520, 46, 521, 900, "#d5d5d5")
    for n, (a, b) in enumerate([("Evergreen", "Booking confirmation"), ("LinkedIn", "9 searches this week"), ("Amy Chen", "Lunch?")]):
        s.text(220, 80 + 62 * n, a, 13.5)
        s.text(220, 100 + 62 * n, b, 12, "#666666")
    s.text(552, 74, subject, 20)
    if note:
        s.text(552, 108, note, 11.5, "#666666")
    y = 140
    for n, (a, b, c, d) in enumerate([(sender, to, when, body), *([second] if second else [])]):
        s.text(552, y, a, 14.5)
        s.text(1480 - s.width(c, 12), y + 2, c, 12, "#666666")
        s.text(552, y + 22, b, 12, "#666666")
        for m, line in enumerate(d):
            s.text(552, y + 62 + 24 * m, line, 14)
        y += 62 + 24 * len(d) + 40
    return s


def cases(k):
    """(name, program, window title, what is drawn, what should be read: with whom, whose last words, more)"""
    out = "Inbox - ron@awell.example - Outlook"
    web = "ron@awell.example - Gmail - Google Chrome"
    return [
        ("WeChat, light", "Weixin.exe", "微信", chat(k, "王经理", [(ME, "早上好"), (THEM, "客户那边催，40HQ 的报价今天能给吗？")], LIGHT), "王经理", THEM, {}),
        ("WeChat, dark", "Weixin.exe", "微信", chat(k, "赵总", [(THEM, "合同改好了吗？老板下午要签"), (ME, "还差一条，我今晚改完发你")], DARK), "赵总", ME, {}),
        ("WeChat group", "Weixin.exe", "微信", chat(k, "物流群(12)", [(THEM, "明天谁在仓库？", "Lily"), (THEM, "@小马 你能不能去一下？", "老陈")], LIGHT, group=True), "物流群", THEM, {"g": 1}),
        ("WeChat, short answer", "Weixin.exe", "微信", chat(k, "美玲", [(THEM, "发票抬头可以给我吗？"), (ME, "好")], LIGHT), "美玲", ME, {}),
        ("WhatsApp", "chrome.exe", "(2) WhatsApp - Google Chrome", chat(k, "Carlos Ruiz", [(ME, "On my way"), (THEM, "Which gate should the driver use?")], GREEN, "online", "Type a message", False), "Carlos Ruiz", THEM, {}),
        ("Teams", "ms-teams.exe", "Chat | Priya Nair | Microsoft Teams", chat(k, "Priya Nair", [(THEM, "Can you fix the invoice?"), (ME, "I will send the new one before 5pm")], VIOLET, "", "Type a message"), "Priya Nair", ME, {}),
        ("Messages", "Messages", "Tom Baker", chat(k, "Tom Baker", [(THEM, "Are you coming on Saturday?"), (ME, "Yes, I will bring the tent")], BLUE, "", "iMessage", False), "Tom Baker", ME, {}),
        # An AI among the contacts: its name has to be read, or its offers look like somebody waiting.
        ("WeChat, an AI", "Weixin.exe", "微信", chat(k, "元宝", [(ME, "帮我安排一下明天"), (THEM, "需要我帮你把这些事项整理成表格吗？")], LIGHT), "元宝", THEM, {"ai": True}),
        ("WhatsApp, an AI", "chrome.exe", "WhatsApp - Google Chrome", chat(k, "Meta AI", [(ME, "What should I do before the trip"), (THEM, "Would you like me to make a checklist?")], GREEN, "with Llama 4", "Type a message", False), "Meta AI", THEM, {"ai": True}),
        ("Outlook", "OUTLOOK.EXE", out, mail(k, "Quote for two 40HC", "Dana Li", "To: Ron Ma", "Mon 12/21/2026 4:02 PM", ["Hi Ron,", "Can you send me the quote for two 40HC to Savannah by Friday?", "Dana"]), "Dana Li", THEM, {"s": "Quote for two 40HC", "x": 0, "a": 0}),
        ("Outlook, Chinese", "olk.exe", "邮件 - 小马 - Outlook", mail(k, "关于滞港费的减免方案", "刘芳", "收件人: 小马", "2026/12/21 周一 16:02", ["小马你好，", "船公司给了减免方案，今天下班前需要回复是否接受。", "刘芳"], True), "刘芳", THEM, {"x": 0, "a": 0}),
        ("Outlook, answered", "OUTLOOK.EXE", out, mail(k, "Pickup time", "Dana Li", "To: Ron Ma", "Mon 12/21/2026 4:02 PM", ["Can you confirm the pickup time?"], note="You replied on Mon 12/21/2026 4:40 PM"), "Dana Li", THEM, {"a": 1}),
        ("Outlook, automatic", "OUTLOOK.EXE", out, mail(k, "Your registration renewal", "DMV Notices", "To: Ron Ma", "Mon 12/21/2026 9:02 AM", ["Your renewal is due by January 5, 2027.", "This is an automated message. Please do not reply."]), "DMV Notices", THEM, {"x": 1}),
        ("Outlook, old", "OUTLOOK.EXE", out, mail(k, "Rates for November", "Dana Li", "To: Ron Ma", "Mon 11/30/2026 4:02 PM", ["Can you send me the rates?"]), "Dana Li", THEM, {"o": 21}),
        ("Gmail", "chrome.exe", "Quote for two 40HC - " + web, mail(k, "Quote for two 40HC", "Dana Li <dana@orchid.example>", "to me", "4:02 PM (1 hour ago)", ["Can you send me the quote by Friday?"]), "Dana Li", THEM, {"s": "Quote for two 40HC"}),
        ("Gmail, you wrote last", "chrome.exe", "Quote for two 40HC - " + web, mail(k, "Quote for two 40HC", "Dana Li <dana@orchid.example>", "to me", "4:02 PM (1 hour ago)", ["Can you send me the quote by Friday?"],
                                                                                                       second=("Ron Ma <ron@awell.example>", "to Dana", "4:40 PM (20 minutes ago)", ["Here it is, please see attached."])), "Dana", ME, {}),
    ]


def check(read, k: float, save: Path | None = None, again=None) -> tuple[list[str], list[str]]:
    """(right ones, wrong ones with what was read and recognized). read(screen) -> words with positions.
    again(screen) -> the second look of the recorder, (enlarged piece, where it was) -> words."""
    right, wrong = [], []
    for name, app, title, screen, who, last, more in cases(k):
        if save:
            screen.img.save(save / f"{re.sub(r'[^A-Za-z]+', '-', name)}-{int(k * 100)}.png")
        lines = read(screen)
        t = talks.read(app, title, lines, screen.img, None, NOW, again and again(screen))
        ok = bool(t) and t["m"][-1][0] == last and talks.alike(t["w"], who, .6) and talks.assistant(t["w"]) == more.pop("ai", False) \
            and all((talks.alike(str(t.get(x, "")), v, .8) if isinstance(v, str) else t.get(x) == v) for x, v in more.items())
        # The words of the message area, to see what the recognition made of them.
        words = "; ".join(" ".join(w for w, _ in line) for line in lines if line and line[0][1][0] > 340 * k)
        (right if ok else wrong).append(name if ok else f"{name} at {int(k * 100)}%: {t} from [{words[:400]}]")
    return right, wrong


def recognizer():
    """The recognition of this computer: (read, its languages, the second look), or None as the first."""
    try:
        from deskmemory.ocr import MultiOcr
        ocr = MultiOcr()
    except Exception:                       # no recognition on this system, or no language for it
        return None, "none", None

    def read(screen):
        ocr.recognize_full(screen.img)
        return ocr.last_lines
    return read, ", ".join(ocr.languages), lambda screen: lambda piece, box: ocr.best_words(piece)


def main() -> int:
    save = Path(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[1] == "--save" else None
    if save:
        save.mkdir(parents=True, exist_ok=True)
    read, name, again = recognizer()
    if not read:
        print("No text recognition here. Run this on Windows or a Mac.")
        return 1
    print(f"Text recognition: {name}")
    total = [0, 0]
    for k in (1, 1.5):
        t = time.perf_counter()
        right, wrong = check(read, k, save, again)
        print(f"{int(k * 100)}%: {len(right)} of {len(right) + len(wrong)} read right ({time.perf_counter() - t:.1f} s)")
        for w in wrong:
            print("  WRONG " + w)
        total = [total[0] + len(right), total[1] + len(wrong)]
    print(f"\n{total[0]} right, {total[1]} wrong")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
