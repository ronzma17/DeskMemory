"""TEMPORARY. Large letters: how high should they be shown?"""
import html, random
from common import *
from words import LINES
from deskmemory import textlines as X
from playwright.sync_api import sync_playwright
R = random.Random(5); _, en, zh = engines(); K = float(sys.argv[1]) if len(sys.argv) > 1 else 1
TEXT = [re.sub(r"[，。、；：？！]", "", l) for l in (LINES.splitlines() if isinstance(LINES, str) else LINES) if l.strip()]
SHOW = (16, 18, 20, 22, 24, 26, 28, 30, 32, 34, 36, 40, 44)
CSS = [(26, 400), (34, 400), (34, 700), (44, 400), (44, 700), (60, 400), (60, 700), (84, 700), (120, 700)]
def lines(px): n = min(14, int(1700 / px)); return [t[(i := R.randrange(0, max(1, len(t) - n))):i + n] for t in R.sample(TEXT, min(len(TEXT), 40))]
JOBS = []
print(f"\n== large letters; {len(TEXT)} lines; shown so high (the tight box of a line), share of two-character words read; regular strokes / bolder (.7)")
with sync_playwright() as p:
    b = browser(p, True); page = b.new_context(viewport={"width": 1900, "height": 1000}, device_scale_factor=1).new_page()
    for dark in (0, 1):
        for px, weight in CSS:
            ls = lines(px); page.set_content(f"<body style='margin:20px;background:{'#1f2937' if dark else '#fff'};color:{'#f3f4f6' if dark else '#222'};font:{weight} {px}px \"Microsoft YaHei\"'>" + "".join(f"<div class=l style='white-space:nowrap;margin-bottom:12px'>{html.escape(l)}</div>" for l in ls)); f = SHOTS / "large.png"; page.screenshot(path=str(f), full_page=True)
            img = Image.open(f).convert("RGB"); boxes = page.evaluate("()=>[...document.querySelectorAll('.l')].map(e=>{const r=document.createRange();r.selectNodeContents(e);const b=r.getBoundingClientRect();return [b.left,b.top+scrollY,b.right,b.bottom+scrollY]})")
            JOBS.append((dark, px, weight, ls, img, boxes))
    b.close()
for dark, px, weight, ls, img, boxes in JOBS:
            pieces = [q for x0, y0, x1, y1 in boxes for q in X._cut(img.crop((int(x0) - 8, int(y0), int(x1) + 8, int(y1))))]; tall = sorted(q[3] for q in pieces)[len(pieces) // 2]; want = Counter()
            for l in ls: want += bits(l)[0]
            row = []
            for bold in (1.0, .7):
                for s in SHOW:
                    k = s / tall; shown = [X._shown(q[0], q[2], k, bold * (X.ON_DARK if dark else 1)) for q in pieces]
                    async def go():
                        out = []
                        for sheet, _ in X._sheets(shown, 2400): out += await zh.read_image_async(sheet)
                        return "\n".join("".join(t for t, _ in line) for line in out)
                    got = bits(asyncio.run(go()))[0]; row.append(100 * sum((want & got).values()) / sum(want.values()))
            whole = bits("\n".join("".join(t for t, _ in l) for l in read(zh, img)[1]))[0]
            print(f"  {'dark ' if dark else ''}{px}px {weight} ({tall} high, {len(pieces)} pieces; as it is {100 * sum((want & whole).values()) / sum(want.values()):.0f}): " + " ".join(f"{s}:{v:.0f}" for s, v in zip(SHOW, row)) + "  |  " + " ".join(f"{s}:{v:.0f}" for s, v in zip(SHOW, row[len(SHOW):])), flush=True)
