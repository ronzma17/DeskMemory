"""TEMPORARY. How large must Chinese letters be? One size per picture, every way of enlarging it."""
import os
from common import *
from words import LINES
from PIL import ImageOps
FONTS = {"YaHei": "'Microsoft YaHei'", "SimSun": "'SimSun'"}
print("fonts:", [f for f in ("msyh.ttc", "simsun.ttc", "Deng.ttf", "simhei.ttf", "simkai.ttf", "msjh.ttc", "NotoSansSC-VF.ttf", "simfang.ttf") if Path("C:/Windows/Fonts", f).exists()], "cores:", os.cpu_count(), flush=True)
LOOK = {"black": ("#fff", "#222"), "grey": ("#fff", "#999"), "dark": ("#1e1e1e", "#d4d4d4")}
SIZES = (11, 12, 13, 14, 15, 16, 17.5, 20, 24); WAYS = (1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 3)
L, B = Image.Resampling.LANCZOS, Image.Resampling.BICUBIC
def draw():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        for lcd in (False, True):
            b = browser(p, lcd); page = b.new_context(viewport={"width": 900, "height": 1400}).new_page()
            for f, face in FONTS.items():
                for look, (bg, ink) in LOOK.items():
                    if lcd and look != "black": continue
                    for px in SIZES:
                        body = "".join(f"<div>{x}</div>" for x in LINES[:40]); page.set_content(f"<body style=\"margin:12px;background:{bg};color:{ink};font:{px}px/1.6 {face};white-space:nowrap\">{body}")
                        page.set_viewport_size({"width": int(46 * px + 60), "height": int(40 * 1.6 * px + 40)}); page.screenshot(path=str(SHOTS / f"size-{f}-{look}{'-lcd' if lcd else ''}-{px}.png"))
            b.close()
draw(); _, en, zh = engines(); want = bits("\n".join(LINES[:40]))[0]; n = sum(want.values())
img = Image.open(SHOTS / "size-YaHei-black-lcd-14.png").convert("RGB"); print("coloured edges:", sum(abs(r - b) > 40 for r, g, b in img.getdata()), "of", img.width * img.height, "(LCD);", sum(abs(r - b) > 40 for r, g, b in Image.open(SHOTS / "size-YaHei-black-14.png").convert("RGB").getdata()), "(normal)")
def score(img):
    with Timer() as t: text, lines = read(zh, img)
    have = bits(text)[0]; return 100 * sum(c for w, c in want.items() if have[w]) / n, t, lines
read(zh, img)
for f in FONTS:
    for look in ("black", "black-lcd", "grey", "dark"):
        print(f"\n{f} {look}: share of two-character words found, by size of the letters (rows) and enlargement (columns)\n   px " + "".join(f"{w:>7}" for w in WAYS) + "   how high the characters are measured at 1x")
        for px in SIZES:
            img = Image.open(SHOTS / f"size-{f}-{look}-{px}.png").convert("RGB"); row, high = [], 0
            for w in WAYS:
                if px * w > 52: row.append("      -"); continue
                s, t, lines = score(img if w == 1 else img.resize((round(img.width * w), round(img.height * w)), L)); row.append(f"{s:7.1f}")
                if w == 1: hs = sorted(b[3] for l in lines for c, b in l if re.match(r"[\u3400-\u9fff]", c)); high = hs[len(hs) // 2] if hs else 0
            print(f"{px:>5} " + "".join(row) + f"   {high:.1f}", flush=True)
print("\nother ways, letters enlarged to 28 px")
def dark(i): g = i.convert("L"); return ImageOps.invert(g).convert("RGB") if sum(g.resize((1, 1)).getdata()) < 128 else i
def gamma(i, y): return i.convert("L").point([round(255 * (v / 255) ** y) for v in range(256)]).convert("RGB")
OTHER = {"lanczos": lambda i, k: i.resize((round(i.width * k), round(i.height * k)), L), "bicubic": lambda i, k: i.resize((round(i.width * k), round(i.height * k)), B), "bilinear": lambda i, k: i.resize((round(i.width * k), round(i.height * k)), Image.Resampling.BILINEAR),
         "grey first": lambda i, k: i.convert("L").resize((round(i.width * k), round(i.height * k)), L).convert("RGB"), "contrast": lambda i, k: ImageOps.autocontrast(i.convert("L")).resize((round(i.width * k), round(i.height * k)), L).convert("RGB"),
         "black on white": lambda i, k: ImageOps.autocontrast(dark(i).convert("L")).resize((round(i.width * k), round(i.height * k)), L).convert("RGB"), "gamma 1.5": lambda i, k: gamma(dark(i).resize((round(i.width * k), round(i.height * k)), L), 1.5), "gamma .7": lambda i, k: gamma(dark(i).resize((round(i.width * k), round(i.height * k)), L), .7),
         "4x then half": lambda i, k: i.resize((round(i.width * 2 * k), round(i.height * 2 * k)), L).resize((round(i.width * k), round(i.height * k)), Image.Resampling.BOX)}
for name, way in OTHER.items():
    out = []
    for f in FONTS:
        for look in ("black", "black-lcd", "grey", "dark"):
            s = [score(way(Image.open(SHOTS / f"size-{f}-{look}-{px}.png").convert("RGB"), 28 / px))[0] for px in (12, 13, 14)]; out.append(f"{f} {look} {sum(s) / len(s):5.1f}")
    print(f"{name:<16}" + "   ".join(out), flush=True)
print("\ncost of the Chinese engine alone: letters of 14 px, the same picture enlarged")
img = Image.open(SHOTS / "size-YaHei-black-14.png").convert("RGB")
for w in (1, 1.5, 1.75, 2, 2.5, 3):
    big = img.resize((round(img.width * w), round(img.height * w)), L); ts = [score(big)[1] for _ in range(4)][1:]
    print(f"{w}x  {big.width}x{big.height} = {big.width * big.height / 1e6:.1f} MP: {min(t.wall for t in ts):.0f} ms, {min(t.cpu for t in ts):.0f} ms of processor", flush=True)
