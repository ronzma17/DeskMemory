"""TEMPORARY. Whole pages: what the first look finds, what a second one adds, and what it costs."""
from common import *
import site_pages as site, strips
from deskmemory.redact import join_words
site.write(); names = [n for n in site.PAGES if n not in ("english", "trad")]; configs = [a.replace("_", " ") for a in sys.argv[1:]] or list(CONFIGS)[:5]
def draw(configs):
    from playwright.sync_api import sync_playwright
    truth = {}
    with sync_playwright() as p:
        b = browser(p, True)
        for c in configs:
            w, h, k = CONFIGS[c]; page = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=k).new_page()
            for n in site.PAGES: page.goto((site.OUT / f"{n}.html").as_uri()); page.screenshot(path=str(SHOTS / f"{n}@{c}.png")); truth[n, c] = page.evaluate(JS)
        b.close()
    return truth
L = Image.Resampling.LANCZOS
def bigger(img, k): return img.resize((round(img.width * k), round(img.height * k)), L)
def text_of(lines): return "\n".join(join_words(l)[0] for l in lines)
def touches(rect, lines):
    x0, y0, x1, y1 = rect
    return any(b[0] < x1 and b[0] + b[2] > x0 and b[1] < y1 and b[1] + b[3] > y0 for l in lines for _, b in l)
truth = draw(configs); _, en, zh = engines(); read(zh, Image.new("RGB", (300, 100), "white")); read(en, Image.new("RGB", (300, 100), "white"))
for c in configs:
    k = CONFIGS[c][2]; got, cost, wall, unseen, total, per = Counter(), Counter(), Counter(), Counter(), 0, {}
    ways = {}
    for n in names:
        img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); want = Counter(); T = {}
        for size, line, rects in truth[n, c]: want += bits(line)[0]
        with Timer() as t: e_text, e_lines = read(en, img)
        cost["English 1x"] += t.cpu; wall["English 1x"] += t.wall
        with Timer() as t: z_text, z_lines = read(zh, img)
        cost["Chinese 1x"] += t.cpu; wall["Chinese 1x"] += t.wall; first = e_text + "\n" + z_text; T["now"] = first
        for size, line, rects in truth[n, c]:
            w = sum(bits(line)[0].values())
            if not w: continue
            r = [(a * k, b * k, (a + ww) * k, (b + h) * k) for a, b, ww, h in rects]; zs = any(touches(x, z_lines) for x in r); es = any(touches(x, e_lines) for x in r)
            unseen["all"] += w; unseen["no Chinese line there"] += w * (not zs); unseen["no line at all there"] += w * (not zs and not es)
        for f in (1.75, 2.25):
            if k * f > 3.4: continue
            big = bigger(img, f)
            if max(big.size) > zh.max_dim: print("too large", big.size, zh.max_dim)
            with Timer() as t: b_text, _ = read(zh, bigger(img, f))
            cost[f"whole {f}x"] += t.cpu; wall[f"whole {f}x"] += t.wall; T[f"whole {f}x instead"] = e_text + "\n" + b_text; T[f"whole {f}x too"] = first + "\n" + b_text
        for at, normal, gap in ((28, True, 1), (24, True, 1), (28, False, 1), (28, True, .4), (28, True, 2)):
            name = f"strips {at}{'' if normal else ' as they are'}{'' if gap == 1 else f' gap {gap}'}"
            with Timer() as t:
                boxes = [strips.grow(img, b) for b in strips.find(z_lines)]
                s_lines = []
                if boxes: canvas, places = strips.pack(img, boxes, at, normal=normal, gap=gap); s_lines = strips.back(read(zh, canvas.convert("RGB"))[1], places)
            if boxes and at == 28 and normal and gap == 1 and n in ("admin", "sheet", "news") and c == configs[0]: canvas.save(f"strips-{n}.png")
            cost[name] += t.cpu; wall[name] += t.wall; s = text_of(s_lines); T[name + " too"] = first + "\n" + s
            if at == 28 and normal and gap == 1:
                kept = [l for l in z_lines if not all(any(b[0] - 2 <= x + w / 2 <= b[2] + 2 and b[1] - 2 <= y + h / 2 <= b[3] + 2 for b in boxes) for _, (x, y, w, h) in l)]; T[name + " instead"] = e_text + "\n" + text_of(kept) + "\n" + s
                unseen["MP of strips"] += sum((p[0].width * p[0].height) for p in places) / 1e6 if boxes else 0; unseen["strips"] += len(boxes)
        total += sum(want.values())
        for way, text in T.items(): have = bits(text)[0]; s = sum(v for w, v in want.items() if have[w]); got[way] += s; per.setdefault(n, {})[way] = 100 * s / max(1, sum(want.values()))
    N = len(names); print(f"\n== {c}: {CONFIGS[c]}; {total} two-character words on {N} pages; {100 * unseen['no Chinese line there'] / unseen['all']:.1f}% stand where the Chinese engine reported nothing, {100 * unseen['no line at all there'] / unseen['all']:.1f}% where neither did; {unseen['strips'] / N:.0f} strips a page, {unseen['MP of strips'] / N:.1f} MP enlarged")
    for way, g in got.items(): print(f"   {way:<28} {100 * g / total:5.1f}%")
    print("   processor (wall) ms a page: " + "; ".join(f"{w} {v / N:.0f} ({wall[w] / N:.0f})" for w, v in cost.items()))
    show = [w for w in ("now", "whole 1.75x too", "whole 2.25x too", "strips 28 too", "strips 28 instead") if w in got]; print("   page         " + "".join(f"{w:>20}" for w in show))
    for n in names: print(f"   {n:<13}" + "".join(f"{per[n].get(w, 0):>20.1f}" for w in show))
    sys.stdout.flush()
