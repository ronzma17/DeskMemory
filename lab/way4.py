"""TEMPORARY. Second way only for lines with Chinese in them; and the English engine on the same sheets."""
from itertools import product
import way2 as W
from way2 import *
c = sys.argv[1].replace("_", " "); k = CONFIGS[c][2]; names = [n for n in PAGES if n != "english" and not n.startswith("c_a_") ] + ["english"]
truth = draw([c]); HAN = re.compile(r"[\u3400-\u9fff]")
def pieces(img):
    lines, big = T.find(img); flat, rough = [], []
    for b in lines:
        q = T.cut(img, b)
        if q and q[0][3] <= .3: rough.append(b)
        else: flat += q
    return flat, T.areas(img, rough + big)
def on_sheets(engine, flat, way, most=2400, gap=28, space=12):
    """{number of the piece: [lines of (word, box on the screen)]}"""
    if not flat: return {}
    tall = sorted(q[0].height for q in flat if q[0].height < 26 * max(1, k)); usual = tall[len(tall) // 2] if tall else 14; at, g = way; shown, ks = [], []
    for piece, _, color, share, _ in flat:
        h = piece.height; f = at / usual if .6 * usual <= h <= 1.3 * usual else min(2.6, max(at / h, 24 / 36 if h > 36 else 1.0 if h > 24 else 0)); f = min(f, (most - 60) / piece.width); shown.append(T.show(piece, color, share, f, g)); ks.append(f)
    out = {}
    for sheet, places in T.pack(shown, most, gap, space):
        rows = {}
        for p in places: rows.setdefault(p[2], []).append(p)
        tops = sorted(rows)
        for number, line in enumerate(read(engine, sheet.convert("RGB"))[1]):
            for t, (x, y, w, h) in line:
                cx, cy = x + w / 2, y + h / 2; top = max((r for r in tops if r <= cy + 4), default=tops[0]); n = min(rows[top], key=lambda p: max(p[1] - cx, cx - p[1] - p[3], 0)); f = ks[n[0]]; at_ = flat[n[0]][1]
                out.setdefault(n[0], {}).setdefault(number, []).append((t, (at_[0] + (x - n[1]) / f, at_[1] + (y - n[2]) / f, w / f, h / f)))
    return {n: list(v.values()) for n, v in out.items()}
def text(readings): return text_of(T.rows([sorted(l, key=lambda w: w[1][0]) for v in readings.values() for l in v]))
FIRST = [(a, 1.0) for a in (22, 24, 26, 28)] + [(28, .7)]; SECOND = [(a, g) for a in (22, 25, 28, 30, 32, 36) for g in (1.0, .7, .5)]; ENG = [(a, g) for a in (22, 26, 30) for g in (1.0, .7)]
total = eng = now = 0; one, two, cpu, e_got = Counter(), Counter(), Counter(), Counter(); per = {}
for n in names:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); want, wante = Counter(), Counter(); T.SEEN.clear()
    for size, line, rects in truth[n, c]: a, b = bits(line); want += a; wante += b
    with Timer() as t: e_text, _ = read(en, img)
    cpu["English 1x"] += t.cpu
    with Timer() as t: z_text, _ = read(zh, img)
    cpu["Chinese 1x"] += t.cpu; have = bits(e_text + "\n" + z_text); total += sum(want.values()); eng += sum(wante.values()); got = sum(v for w, v in want.items() if have[0][w]); now += got; per[n] = [sum(want.values()), got]
    with Timer() as t: flat, areas = pieces(img)
    cpu["find and cut"] += t.cpu; pics = []
    for a in areas:
        if a[2] - a[0] >= 40 and a[3] - a[1] >= 14: p = img.crop(a); f = 1.5 if k < 1.5 else 1; pics.append(read(zh, p.resize((round(p.width * f), round(p.height * f)), Image.Resampling.LANCZOS))[0])
    pics = "\n".join(pics); share = lambda s, x: sum(v for w, v in x.items() if s[w])
    e_have = bits(e_text)[1]; e_got["English 1x"] += share(e_have, wante); e_got["now"] += share(have[1], wante)
    for way in ENG:
        with Timer() as t: r = on_sheets(en, flat, way)
        cpu["English", way] += t.cpu; h = bits(text(r) + "\n" + pics)[1]; e_got["sheets", way] += share(h, wante); e_got["1x and sheets", way] += share(h + e_have, wante)
    for a in FIRST:
        with Timer() as t: r1 = on_sheets(zh, flat, a)
        cpu["first", a] += t.cpu; t1 = text(r1) + "\n" + pics; h1 = bits(t1); one[a] += share(h1[0], want); e_got["1x and first", a] += share(h1[1] + e_have, wante)
        chinese = [q for i, q in enumerate(flat) if (s := "".join(t for l in r1.get(i, []) for t, _ in l)) is not None and (HAN.search(s) or len(re.sub(r"\W", "", s)) < 4)]
        if a[0] in (22, 26) or a == (28, .7) or n in ("c_wx_promise", "c_wx_draft"):
            for b in SECOND:
                if a == b: continue
                with Timer() as t: r2 = on_sheets(zh, chinese, b)
                cpu["second", b] += t.cpu; cpu["n", b] += 1; h2 = bits(text(r2))[0]; two[a, b] += share(h1[0] + h2, want); per[n].append((a, b, share(h1[0] + h2, want)))
N = len(names); print(f"{c}: {total} two-character words on {N} pages. Now {100 * now / total:.1f}%")
print("first way:", "; ".join(f"[{a[0]}/{a[1]}] {100 * v / total:.1f}% ({cpu['first', a] / N:.0f} ms)" for a, v in one.items())); print("processor:", "; ".join(f"{w} {cpu[w] / N:.0f} ms" for w in ("English 1x", "Chinese 1x", "find and cut")))
print("with a second way for the lines with Chinese in them (rows: first, columns: second)\n          " + "".join(f"{a}/{g}".rjust(8) for a, g in SECOND) + "\n       ms " + "".join(f"{cpu['second', b] / max(1, cpu['n', b]):8.0f}" for b in SECOND))
for a in FIRST:
    if a[0] in (22, 26) or a == (28, .7): print(f"{a[0]}/{a[1]}".rjust(9) + " " + "".join("       -" if a == b else f"{100 * two[a, b] / total:8.1f}" for b in SECOND))
print(f"English words and numbers, {eng}:", "; ".join(f"{w if isinstance(w, str) else w[0] + ' ' + str(w[1][0]) + '/' + str(w[1][1])} {100 * v / eng:.1f}%" for w, v in e_got.items())); print("   English engine on sheets:", "; ".join(f"{w} {cpu['English', w] / N:.0f} ms" for w in ENG))
best = max(two, key=lambda x: two[x]); print("by page with", best, ":", "; ".join(f"{n} {100 * v[1] / v[0]:.0f} > {100 * next((s for a, b, s in v[2:] if (a, b) == best), 0) / v[0]:.0f}" for n, v in per.items() if v[0]))
