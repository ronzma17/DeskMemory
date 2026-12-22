"""TEMPORARY. Every line of text once, enlarged and packed, instead of the whole screen as it is."""
import json, statistics
from common import *
import site_pages as site, textlines as T
from deskmemory.redact import join_words
site.write(); configs = [a.replace("_", " ") for a in sys.argv[1:]] or ["FHD 100"]
CHATS = [f.stem for f in sorted((HERE / "pages").glob("*.html")) if len(re.findall(r"[\u3400-\u9fff]{4}", f.read_text("utf8").split("</style>", 1)[1])) >= 1][::4] if (HERE / "pages").exists() else []
PAGES = {**{n: site.OUT / f"{n}.html" for n in site.PAGES}, **{"c_" + n: HERE / "pages" / f"{n}.html" for n in CHATS}}
CLEAN = [n for n in PAGES if n not in ("english", "trad", "video", "photos", "scenes")]; PICTURES = ["video", "photos", "scenes"]
def draw(configs):
    from playwright.sync_api import sync_playwright
    truth = {}
    with sync_playwright() as p:
        b = browser(p, True)
        for c in configs:
            w, h, k = CONFIGS[c]; page = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=k).new_page()
            for n, f in PAGES.items(): page.goto(f.as_uri()); page.screenshot(path=str(SHOTS / f"{n}@{c}.png")); truth[n, c] = page.evaluate(JS)
        b.close()
    return truth
def text_of(lines): return "\n".join(join_words(l)[0] for l in lines)
truth = draw(configs) if __name__ == "__main__" else {}; _, en, zh = engines(); read(zh, Image.new("RGB", (300, 100), "white")); read(en, Image.new("RGB", (300, 100), "white")); print(len(PAGES), "pages;", zh.max_dim, flush=True)
from deskmemory.ocr import WindowsOcr
POOL = [zh, WindowsOcr("zh-Hans-CN"), WindowsOcr("zh-Hans-CN")]; USE = 1; BUSY = set()
async def one_of_them(data):
    """One engine reads one picture at a time."""
    while True:
        free = [e for e in POOL[:USE] if e not in BUSY]
        if free: break
        await asyncio.sleep(.002)
    BUSY.add(free[0])
    try: return (await free[0].read_bytes_async(data))[1]
    finally: BUSY.discard(free[0])
async def sheet(c): return await one_of_them(encode_for_ocr(c.convert("RGB")))
VARIANTS = {"28": {}, "24": dict(ways=((24, 1.0),)), "32": dict(ways=((32, 1.0),)), "28 dark .7": dict(dark_gamma=.7), "28 dark .8": dict(dark_gamma=.8), "28 all .85": dict(ways=((28, .85),)), "28 not normalized": dict(normal=False), "28 gap 14": dict(gap=14), "28 gap 42 space 24": dict(gap=42, space=24),
            "24 and 32/.7": dict(ways=((24, 1.0), (32, .7))), "28 and 28/.6": dict(ways=((28, 1.0), (28, .6))), "26 and 36": dict(ways=((26, 1.0), (36, 1.0)))}
def look(img, options, most=2500, pic=1.5):
    lines, big = T.find(img); once = T.Once(sheet, most); flat, rough = [], []
    for b in lines: c = T.cut(img, b); (flat if not c or c[0][3] > .3 else rough).append(b)
    usual = statistics.median([b[3] - b[1] for b in flat]) if flat else 14
    async def go():
        parts = [once(img, flat, **options)]
        for a in T.areas(img, rough + big):
            if a[2] - a[0] < 40 or a[3] - a[1] < 14: continue
            p = img.crop(a); k = pic if usual < 19 else 1; parts.append(area(p.resize((round(p.width * k), round(p.height * k)), Image.Resampling.LANCZOS), a, k))
        r = await asyncio.gather(*parts); return T.rows(r[0]) + [l for x in r[1:] for l in x]
    async def area(p, a, k): return [[(t, (a[0] + x / k, a[1] + y / k, w / k, h / k)) for t, (x, y, w, h) in l] for l in await one_of_them(encode_for_ocr(p))]
    return asyncio.run(go()), once, flat, rough, big
for c in configs if __name__ == "__main__" else ():
    k = CONFIGS[c][2]; got, cost, wall, total, per, miss = {}, Counter(), Counter(), Counter(), {}, Counter()
    for n in PAGES:
        img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); want = Counter(); T_ = {}; kind = "pictures" if n in PICTURES else "clean" if n in CLEAN else n
        for size, line, rects in truth[n, c]: want += bits(line)[0]
        with Timer() as t: e_text, e_lines = read(en, img)
        cost[kind, "English 1x"] += t.cpu; wall[kind, "English 1x"] += t.wall
        with Timer() as t: z_text, z_lines = read(zh, img)
        cost[kind, "Chinese 1x"] += t.cpu; wall[kind, "Chinese 1x"] += t.wall; T_["now"] = e_text + "\n" + z_text
        big = img.resize((round(img.width * 1.75), round(img.height * 1.75)), Image.Resampling.LANCZOS)
        if k < 1.6: T_["whole 1.75x too"] = T_["now"] + "\n" + read(zh, big)[0]
        for v, o in VARIANTS.items():
            with Timer() as t: lines, once, flat, rough, tall = look(img, o)
            cost[kind, v] += t.cpu; wall[kind, v] += t.wall; s = text_of(lines); T_[v] = e_text + "\n" + s
            if v == "28":
                T_["28, and Chinese 1x"] = T_["now"] + "\n" + s
                for size, line, rects in truth[n, c]:
                    w = sum(bits(line)[0].values()); r = [(a * k, b * k, (a + ww) * k, (b + h) * k) for a, b, ww, h in rects]
                    miss[kind, "all"] += w; miss[kind, "no line found"] += w * (not all(any(b[0] < x[2] and b[2] > x[0] and b[1] < (x[1] + x[3]) / 2 < b[3] for b in flat + rough + tall) for x in r)); miss[kind, "lines"] += 0
                miss[kind, "lines"] += len(flat)
        if n in PICTURES or n in ("admin", "code"):
            for pic in (1, 2): T_[f"28, pictures {pic}x"] = e_text + "\n" + text_of(look(img, {}, pic=pic)[0])
        for most, USE in ((1300, 1), (1300, 2), (900, 3)):
            with Timer() as t: look(img, {}, most)
            cost[kind, f"28, {USE} engines, sheets of {most}"] += t.cpu; wall[kind, f"28, {USE} engines, sheets of {most}"] += t.wall
        USE = 1
        lines, once, flat, rough, tall = look(img, {})
        with Timer() as t: T.find(img); [T.cut(img, b) for b in flat]; asyncio.run(once(img, flat))
        cost[kind, "all lines known"] += t.cpu; wall[kind, "all lines known"] += t.wall
        words = sum(want.values()); total[kind] += words; total[kind, "pages"] += 1
        for way, text in T_.items(): have = bits(text)[0]; s = sum(v for w, v in want.items() if have[w]); got.setdefault(kind, Counter())[way] += s; per.setdefault(n, {})[way] = 100 * s / max(1, words)
    for kind in got:
        N = total[kind, "pages"]; print(f"\n== {c}, {kind}: {total[kind]} two-character words on {N} pages; no line found for {100 * miss[kind, 'no line found'] / max(1, miss[kind, 'all']):.1f}%; {miss[kind, 'lines'] / N:.0f} lines a page")
        for way, g in got[kind].items(): print(f"   {way:<24} {100 * g / max(1, total[kind]):5.1f}%" + (f"   {cost[kind, way] / N:5.0f} ms of processor, {wall[kind, way] / N:5.0f} ms" if (kind, way) in cost else ""))
        print("   " + "; ".join(f"{w} {cost[kind, w] / N:.0f} ({wall[kind, w] / N:.0f})" for w in ("English 1x", "Chinese 1x", "28, 1 engines, sheets of 1300", "28, 2 engines, sheets of 1300", "28, 3 engines, sheets of 900", "all lines known")))
    show = ("now", "whole 1.75x too", "28", "28, and Chinese 1x", "28 dark .7", "24 and 32/.7"); print("   page              " + "".join(f"{w:>20}" for w in show))
    for n in per: print(f"   {n:<18}" + "".join(f"{per[n].get(w, 0):>20.1f}" for w in show))
    sys.stdout.flush()
