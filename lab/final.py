"""TEMPORARY. The code of the app itself, before and now, on all pages."""
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
from deskmemory import textlines
import textnorm_old
def bits_before(t):
    global normalize; W.normalize = None
    import common; new = common.normalize; common.normalize = textnorm_old.normalize
    try: return bits(t)
    finally: common.normalize = new
c = sys.argv[1].replace("_", " "); k = CONFIGS[c][2]; truth = draw([c]); m = MultiOcr(); tot, got, cpu, wall, size = Counter(), Counter(), Counter(), Counter(), Counter(); per = {}; off = []
for n in PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); want, wante = Counter(), Counter()
    for _, line, rects in truth[n, c]: a, b = bits(line); want += a; wante += b
    with Timer() as t: e_text, e_lines = read(en, img)
    with Timer() as t2: z_text, z_lines = read(zh, img)
    cpu["before"] += t.cpu + t2.cpu; wall["before"] += max(t.wall, t2.wall); before = e_text + "\n" + z_text; size["lines before"] += len(set(before.split("\n"))); size["characters before"] += len(before)
    with Timer() as t: text, lines = m.recognize_full(img)
    cpu["now"] += t.cpu; wall["now"] += t.wall; size["lines now"] += len(set(text.split("\n"))); size["characters now"] += len(text)
    with Timer() as t: text2, _ = m.recognize_full(img)
    cpu["now, the same again"] += t.cpu; wall["now, the same again"] += t.wall; assert text2 == text
    H = {"before": bits_before(before), "now": bits(text), "now, one reading": bits(e_text + "\n" + text_of(m.last_lines)), "both": bits(before + "\n" + text)}; tot["zh"] += sum(want.values()); tot["en"] += sum(wante.values()); per[n] = [sum(want.values())]
    for way, h in H.items(): a, b = (sum(v for w, v in x.items() if h[i][w]) for i, x in enumerate((want, wante))); got[way, "zh"] += a; got[way, "en"] += b; per[n].append(a)
    # are the words where they say they are? each Chinese character of a line that was read right
    for _, line, rects in truth[n, c]:
        t0 = re.sub(r"\s", "", normalize(line)); r = [v * k for v in (rects[0][0], rects[0][1], rects[-1][0] + rects[-1][2], rects[-1][1] + rects[-1][3])]
        if len(rects) == 1 and len(re.findall(r"[\u3400-\u9fff]", t0)) >= 4:
            for l in m.last_lines:
                s = normalize("".join(t for t, _ in l)); 
                if t0[:4] in s and (i := s.index(t0[:4])) + 3 < len(l) and all(len(t) == 1 for t, _ in l[i:i + 4]) and l[i][1][1] < r[3] and l[i][1][1] + l[i][1][3] > r[1] and abs(l[i][1][0] - r[0]) < 40:
                    x, y, w, h = l[i][1]; off.append((abs(x + w / 2 - (r[0] + w / 2 + 1)), abs(y + h / 2 - (r[1] + r[3]) / 2))); break
N = len(PAGES); print(f"\n== {c}, {N} pages: {tot['zh']} two-character words, {tot['en']} English words and numbers")
for way in ("before", "now", "now, one reading", "both"): print(f"   {way:<20} Chinese {100 * got[way, 'zh'] / tot['zh']:5.1f}%   English {100 * got[way, 'en'] / tot['en']:5.1f}%" + (f"   {cpu[way] / N:4.0f} ms of processor, {wall[way] / N:4.0f} ms" if way in cpu else ""))
print(f"   the same screen again: {cpu['now, the same again'] / N:.0f} ms of processor, {wall['now, the same again'] / N:.0f} ms;  of that English {0:.0f}"); print("  ", "; ".join(f"{a} {b / N:.0f}" for a, b in size.items()))
off.sort(key=max); print(f"   places: {len(off)} lines checked, middle {max(off[len(off) // 2]):.1f} px off, 95% within {max(off[int(.95 * len(off))]):.1f}, worst {max(off[-1]):.1f}" if off else "   no places")
print("   by page, before > one reading > now:", "; ".join(f"{n} {100 * v[1] / v[0]:.0f}>{100 * v[3] / v[0]:.0f}>{100 * v[2] / v[0]:.0f}" for n, v in per.items() if v[0]))
size = Counter()
for n in PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); e_text, _ = read(en, img); z_text, _ = read(zh, img); m.forget(); text, lines = m.recognize_full(img, ["zh-Hans-CN"]); best = text_of(m.last_lines); other = text[len(normalize(best)):]
    size["English"] += len(normalize(e_text)); size["Chinese before"] += len(normalize(z_text)); size["now, best"] += len(normalize(best)); size["now, second"] += len(normalize(text_of(lines[len(m.last_lines):]))); size["lines before"] += len(z_text.split("\n")); size["best lines"] += len(m.last_lines); size["second lines"] += len(lines) - len(m.last_lines)
print("characters:", {a: round(b / len(PAGES)) for a, b in size.items()}); from deskmemory.ocr import COMMON
for n in ("office_en", "chat_en"): t = m.recognize_full(Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"), ["zh-Hans-CN"])[0]; print(n, [r for r in re.findall(r"[\u3400-\u9fff]{2,}", t) if set(r) & COMMON])
