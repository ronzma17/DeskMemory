"""Draw a synthetic Windows desktop: seven office programs, a taskbar and its clock.

Everything is generated from the word lists below. No screenshot, font file,
photo or name from a real computer is used. render() also returns each text run
with its position, in the shape of the OCR result the recorder expects.
"""
from __future__ import annotations

from functools import lru_cache
import random

from PIL import Image, ImageDraw, ImageFont

EN = ("container booking freight customs invoice payment total draft review meeting schedule update vessel port "
      "arrival departure consignee shipper weight volume charge rate quote confirm attached regards please status "
      "report summary budget forecast table column value approved pending release original copy balance account "
      "receipt statement contract supplier delivery warehouse inventory forward reply request deadline project").split()
ZH = ("订单 发票 付款 提单 船期 客户 报价 会议 合同 金额 明细 数量 单价 合计 备注 到港 离港 报关 清关 仓库 运费 确认 附件 "
      "回复 审核 通过 取消 更新 汇总 本周 下周 项目 进度 负责人 电话 地址 核对 对账 余额 收款 供应商 采购 入库 出库").split()
NAMES = "E. Young,D. Li,Y. Chen,M. Blair,K. Osei,R. Novak,S. Tan,A. Ruiz".split(",")
APPS = {"excel": "EXCEL.EXE", "mail": "OUTLOOK.EXE", "web": "chrome.exe", "chat": "ms-teams.exe", "word": "WINWORD.EXE",
        "code": "Code.exe", "pdf": "Acrobat.exe", "meeting": "ms-teams.exe"}
SANS = ("NotoSansCJK-Regular.ttc", "msyh.ttc", "PingFang.ttc", "LiberationSans-Regular.ttf", "DejaVuSans.ttf")
MONO = ("LiberationMono-Regular.ttf", "consola.ttf", "Menlo.ttc", "DejaVuSansMono.ttf")
INK, BLUE, RED, GREY, LINE = "#20262e", "#154cbd", "#b3261e", "#6b7684", "#d6dde6"


@lru_cache(maxsize=64)
def font(size: int, mono: bool = False):
    for name in MONO if mono else SANS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def phrase(r: random.Random, low=3, high=9) -> str:
    n = r.randint(low, high)
    if r.random() < .4:
        return "".join(r.choice(ZH) for _ in range(max(2, n // 2)))
    return " ".join(r.choice(EN) for _ in range(n)).capitalize()


@lru_cache(maxsize=512)
def document(kind: str, doc: int, rows: int = 240) -> tuple:
    """The unedited content of one document. The same (kind, doc) is always the same."""
    r = random.Random(f"{kind}/{doc}")
    if kind == "excel":
        return tuple((f"INV-{r.randint(10000, 99999)}", f"CMAU{r.randint(1000000, 9999999)}", r.choice(["上海", "Houston", "New York", "宁波", "Savannah"]),
                      r.choice(["确认", "Pending", "On hold", "Released", "审核中"]), f"2026/12/{r.randint(1, 28):02d}", str(r.randint(1, 400)),
                      f"{r.randint(1000, 999999) / 100:,.2f}", "USD", phrase(r, 2, 4), r.choice(NAMES)) for _ in range(rows))
    if kind == "mail":
        return tuple((r.choice(NAMES), phrase(r, 3, 6), f"{r.randint(8, 18)}:{r.randint(10, 59)}", tuple(phrase(r, 8, 15) for _ in range(9))) for _ in range(rows))
    if kind == "code":
        return tuple(r.choice([f"def update_{r.choice(EN)}_{r.randint(1, 99)}(rows, total=0):", f"    # {phrase(r, 4, 7)}", f"    {r.choice(EN)} = rows[{r.randint(0, 40)}].get('{r.choice(EN)}')",
                               f"    if {r.choice(EN)} > {r.randint(1, 900)}:", f"        return round(total * {r.randint(1, 99)} / 100, 2)", ""]) for _ in range(rows))
    if kind == "chat":
        return tuple((r.choice(NAMES), phrase(r, 4, 14)) for _ in range(rows))
    return tuple(phrase(r, 9, 16) for _ in range(rows))


@lru_cache(maxsize=24)
def photo(seed: int, size: tuple[int, int]) -> Image.Image:
    """Something that compresses like a photograph: soft shapes with fine grain."""
    r = random.Random(seed)
    tint = [r.randrange(90, 190) for _ in range(3)]
    im = Image.new("RGB", size, tuple(tint))
    for n, weight in ((5, .55), (19, .3), (73, .14), (290, .06)):
        rows = n * 2 // 3 + 1
        small = Image.frombytes("RGB", (n, rows), bytes(
            max(0, min(255, t + shade)) for _ in range(n * rows) for shade in [r.randrange(-110, 111)] for t in tint))
        im = Image.blend(im, small.resize(size, Image.Resampling.BICUBIC), weight)
    return im


class Desktop:
    """scale=1 for 1920 x 1080, 1.25 / 1.5 for sharper monitors with larger text."""

    def __init__(self, size=(1920, 1080), scale: float = 1.0):
        self.size, self.k = size, scale

    def px(self, n: float) -> int:
        return round(n * self.k)

    def _text(self, x, y, s, size=13, color=INK, mono=False, limit=None):
        """Coordinates in unscaled units. Cut at `limit` like a real cell or pane."""
        if not s:
            return
        f = font(self.px(size), mono and s.isascii())      # code fonts have no Chinese
        x, y = self.px(x), self.px(y)
        w = f.getlength(s)
        room = (self.px(limit) if limit else self.size[0] - x) - self.px(4)
        while w > room and len(s) > 2:
            s = s[:max(2, int(len(s) * room / w))].rstrip()
            w = f.getlength(s)
        self.d.text((x, y), s, font=f, fill=color)
        self.runs.append((s, (x, y, max(1, round(w)), self.px(size * 1.25))))

    def _box(self, x, y, w, h, color):
        self.d.rectangle((self.px(x), self.px(y), self.px(x + w) - 1, self.px(y + h) - 1), fill=color)

    def render(self, kind, doc=0, top=0, edits=(), typed="", clock="09:00", frame=0, unread=0, toast=""):
        """edits: ((row, column, text), ...). typed: text being written now. frame: video position."""
        W, H = self.size[0] / self.k, self.size[1] / self.k
        self.im = Image.new("RGB", self.size, "white")
        self.d = ImageDraw.Draw(self.im)
        self.runs = []
        B = H - 44
        title = self.title(kind, doc, unread)
        self._box(0, 0, W, 34, "#f3f3f3")
        self._text(12, 9, title, 12)
        for i, s in enumerate("—▢✕"):
            self._text(W - 130 + 45 * i, 8, s, 12, GREY)
        getattr(self, "_" + kind)(W, B, doc, top, {(a, b): c for a, b, c in edits}, typed, frame)
        self._box(0, B, W, 44, "#e9eef4")
        for i, name in enumerate(("Start", "Search", *dict.fromkeys(APPS.values()))):
            active = name == APPS[kind]
            self._box(20 + i * 118, B + 4, 112, 36, "#ffffff" if active else "#e9eef4")
            self._text(28 + i * 118, B + 13, name.removesuffix(".EXE").removesuffix(".exe").title(), 11, INK if active else GREY)
        self._text(W - 92, B + 5, clock, 12)
        self._text(W - 92, B + 22, "2026/12/22", 11, GREY)
        if toast:
            self._box(W - 380, B - 110, 364, 98, "#ffffff")
            self.d.rectangle((self.px(W - 380), self.px(B - 110), self.px(W - 16), self.px(B - 12)), outline=BLUE, width=max(1, self.px(2)))
            self._text(W - 362, B - 88, toast, 14)
        return self.im, [[run] for run in self.runs]

    @staticmethod
    def title(kind, doc, unread=0):
        r = random.Random(f"title/{kind}/{doc}")
        name = {"excel": f"{r.choice(EN)}_{doc:03d}.xlsx - Excel", "mail": "Inbox - Outlook", "web": f"{phrase(r, 3, 5)} - Google Chrome",
                "chat": f"Chat | {NAMES[doc % len(NAMES)]} | Microsoft Teams", "word": f"{r.choice(EN)} {doc}.docx - Word", "code": f"module_{doc}.py - Visual Studio Code",
                "pdf": f"{r.choice(EN)}-{doc}.pdf - Adobe Acrobat", "meeting": "Weekly sync | Microsoft Teams"}[kind]
        return f"({unread}) {name}" if unread else name

    def _excel(self, W, B, doc, top, edits, typed, _):
        for i, s in enumerate(("File", "Home", "Insert", "Page Layout", "公式", "数据", "Review", "View", "Help")):
            self._text(14 + i * 92, 42, s, 13)
        self._box(0, 64, W, 86, "#f7f7f7")
        for i in range(int(W // 110)):
            self._text(14 + i * 110, 84, ("Paste Calibri Bold Merge Wrap 居中 Number Format Sort Filter Find 条件格式 Insert Delete Sum".split() * 2)[i % 26], 11, GREY)
        rows, cols = document("excel", doc), (42, 96, 122, 94, 86, 98, 62, 104, 56, 260, 110)
        self._text(8, 156, "fx", 13, GREY)
        self._text(120, 156, typed or rows[top % 240][6], 13)
        y, r = 182, 0
        heads = ("", "Invoice", "Container", "Port", "Status", "Due", "Qty", "Amount", "Cur", "备注 Note", "Owner")
        while y < B - 24:
            x = 0
            self._box(0, y, W, 24, "#e8efe9" if not r else "#ffffff" if r % 2 else "#f8fafc")
            self._box(0, y + 23, W, 1, LINE)
            i = top + r - 1
            cells = heads if not r else (str(i + 1), *rows[i % 240])
            reps = max(1, int(W // sum(cols)))
            for rep in range(reps):
                for c, w in enumerate(cols):
                    s = cells[c]
                    if r and not rep:
                        s = edits.get((i, c), s)
                    elif r and c and rep:
                        s = f"{(i * 37 + c * 11 + rep) % 9973}" if c % 3 else s
                    self._text(x + 5, y + 5, s, 12, RED if s == "On hold" else INK, limit=w)
                    x += w
            y += 24
            r += 1
        self._text(10, B - 18, f"Ready    Average: {(top * 13 + len(edits) * 7) % 900}.42    Count: {rows[top % 240][5]}", 11, GREY)

    def _mail(self, W, B, doc, top, edits, typed, _):
        items = document("mail", 0)
        for i, s in enumerate(("Inbox   314", "Starred", "Drafts   12", "Sent Items", "Archive", "发票归档", "Customers", "Junk")):
            self._text(18, 60 + i * 34, s, 13, BLUE if not i else INK)
        for j in range(int((B - 50) // 58)):
            who, subject, at, body = items[(top + j) % 240]
            sel = (top + j) % 240 == doc % 240
            self._box(200, 48 + j * 58, 330, 57, "#dcebfb" if sel else "#ffffff")
            self._text(212, 54 + j * 58, who, 13)
            self._text(470, 54 + j * 58, at, 11, GREY)
            self._text(212, 74 + j * 58, subject, 12, GREY, limit=310)
        who, subject, at, body = items[doc % 240]
        self._text(560, 60, subject, 20)
        self._text(560, 96, f"{who}    to me    {at}", 12, GREY)
        y = 134
        for row in range(int((B - 180) // 24)):
            s = body[row % 9] if row < 9 else phrase(random.Random(f"{doc}/{row}"), 8, 16) if row % 5 else ""
            self._text(560, y, s, 14, limit=W - 600)
            y += 24
        if typed:
            self._box(560, B - 190, W - 600, 180, "#f4f8fd")
            for i in range(0, min(len(typed), 700), 100):
                self._text(576, B - 176 + i // 100 * 24, typed[i:i + 100], 14)

    def _web(self, W, B, doc, top, edits, typed, _):
        self._box(0, 34, W, 40, "#dfe5ec")
        for i in range(8):
            self._text(20 + i * 190, 44, phrase(random.Random(f"tab{(doc + i) % 40}"), 2, 4), 12, INK if not i else GREY, limit=170)
        self._text(120, 82, f"https://www.example.com/articles/{doc}", 13, GREY)
        text = document("web", doc)
        im = photo(doc % 6, (self.px(420), self.px(280)))
        y0 = 120 - top * 24
        for i in range(120):
            y = y0 + i * 24
            if 108 < y < B - 24:
                self._text(180, y, text[i % 240], 15, limit=W - 720)
        for i in range(8):
            y = y0 + 20 + i * 620
            if 108 < y and y + 280 < B:
                self.im.paste(im, (self.px(W - 480), self.px(y)))
                self._text(W - 480, y + 286, phrase(random.Random(f"cap{doc}/{i}"), 4, 7), 12, GREY)

    def _chat(self, W, B, doc, top, edits, typed, _):
        self._box(0, 34, 280, B - 34, "#f0f0f5")
        for i, n in enumerate(NAMES * 2):
            self._text(20, 56 + i * 44, n, 13, BLUE if i == doc % 8 else INK)
        log = document("chat", doc)
        for j in range(int((B - 130) // 52)):
            who, s = log[(top + j) % 240]
            mine = (top + j) % 3 == 0
            x = W * .45 if mine else 310
            self._box(x, 50 + j * 52, W * .5, 46, "#e5ecff" if mine else "#f5f5f5")
            self._text(x + 10, 54 + j * 52, who, 11, GREY)
            self._text(x + 10, 71 + j * 52, s, 13, limit=W * .48)
        self._text(320, B - 46, typed or "Type a message", 14, INK if typed else GREY, limit=W - 400)

    def _word(self, W, B, doc, top, edits, typed, _):
        self._box(0, 34, W, B - 34, "#e6e6e6")
        for i, s in enumerate("File Home Insert Draw Design Layout References Mailings Review View".split()):
            self._text(14 + i * 92, 44, s, 13)
        x, w = W / 2 - 460, 920
        self._box(x, 90, w, B - 90, "#ffffff")
        text = document("word", doc)
        lines = int((B - 130) // 27)
        for j in range(lines):
            i = top + j
            self._text(x + 90, 120 + j * 27, "" if i % 7 == 6 else text[i % 240], 15, BLUE if i % 21 == 0 else INK, limit=740)
        if typed:
            self._box(x + 80, 120 + (lines - 2) * 27, 760, 54, "#ffffff")
            for i in range(0, min(len(typed), 180), 90):
                self._text(x + 90, 120 + (lines - 2) * 27 + i // 90 * 27, typed[i:i + 90], 15)

    def _code(self, W, B, doc, top, edits, typed, _):
        self._box(0, 34, W, B - 34, "#1e2430")
        for i in range(int((B - 60) // 22)):
            self._text(14, 48 + i * 22, f"{r}" if (r := EN[(doc * 7 + i) % len(EN)] + "_" + str(i)) else "", 12, "#9aa7b8", limit=200)
        text = document("code", doc)
        for j in range(int((B - 60) // 21)):
            i = top + j
            s = edits.get((i, 0), text[i % 240])
            self._text(230, 46 + j * 21, f"{i + 1:4d}", 13, "#64748b", mono=True)
            self._text(290, 46 + j * 21, s, 13, "#87d2b8" if "#" in s else "#e0e9fb", mono=True)

    def _pdf(self, W, B, doc, top, edits, typed, _):
        self._box(0, 34, W, B - 34, "#525659")
        text = document("pdf", doc)
        for p in range(2):
            x = W / 2 - 760 + p * 770
            self._box(x, 60, 740, B - 60, "#ffffff")
            for j in range(int((B - 100) // 23)):
                i = top + j + p * 60
                self._text(x + 50, 84 + j * 23, "" if i % 9 == 8 else text[i % 240], 13, limit=640)

    def _meeting(self, W, B, doc, top, edits, typed, frame):
        self._box(0, 34, W, B - 34, "#201f24")
        w, h = (W - 60) / 2, (B - 130) / 2
        for i in range(4):
            x, y = 20 + (i % 2) * (w + 20), 50 + (i // 2) * (h + 20)
            im = photo(10 + i, (self.px(w) + 80, self.px(h) + 60))
            dx, dy = (frame * (7 + i)) % 80, (frame * (3 + i)) % 60      # people move, a little and all the time
            self.im.paste(im.crop((dx, dy, dx + self.px(w), dy + self.px(h))), (self.px(x), self.px(y)))
            self._box(x + 8, y + h - 30, 110, 24, "#000000")
            self._text(x + 14, y + h - 26, NAMES[i], 12, "#ffffff")
        self._text(W / 2 - 200, B - 40, f"Mute   Stop video   Share   Chat   Leave   {frame // 60:02d}:{frame % 60:02d}", 13, "#ffffff")
