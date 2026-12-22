"""TEMPORARY. What is still lost with the app's own code, by size and by kind; and the places that are off."""
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
from deskmemory import textlines
c = sys.argv[1].replace("_", " "); k = CONFIGS[c][2]; truth = draw([c]); m = MultiOcr(); by, lost = {}, []; off = []
for n in PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); text, lines = m.recognize_full(img); have = bits(text)[0]
    for size, line, rects in truth[n, c]:
        w = bits(line)[0]; t = sum(w.values())
        if not t: continue
        g = sum(v for x, v in w.items() if have[x]); s = by.setdefault((round(size), "1-2 words" if t <= 2 else "longer"), [0, 0]); s[0] += t; s[1] += g
        r = [v * k for v in (min(a[0] for a in rects), rects[0][1], max(a[0] + a[2] for a in rects), rects[-1][1] + rects[-1][3])]
        if g < .6 * t:
            got = " / ".join("".join(t for t, _ in l) for l in lines if any(q[0] < r[2] and q[0] + q[2] > r[0] and r[1] < q[1] + q[3] / 2 < r[3] for _, q in l)); lost.append((n, size, line[:26], got[:70]))
        t0 = re.sub(r"\s", "", normalize(line))
        if len(rects) == 1 and len(re.findall(r"[\u3400-\u9fff]", t0)) >= 4:
            for l in m.last_lines:
                s = normalize("".join(t for t, _ in l))
                if s.startswith(t0[:4]) and all(len(t) == 1 for t, _ in l[:4]) and l[0][1][1] < r[3] and l[0][1][1] + l[0][1][3] > r[1] and abs(l[0][1][0] - r[0]) < 60:
                    x, y, w_, h = l[0][1]; off.append((max(abs(x - r[0]), abs(y + h / 2 - (r[1] + r[3]) / 2)), n, line[:14], [round(v) for v in l[0][1]], [round(v) for v in r])); break
print(f"\n== {c}: by size of the letters on the page"); [print(f"   {a[0]:>3} px, {a[1]:<10} {100 * v[1] / v[0]:5.1f}% of {v[0]}") for a, v in sorted(by.items())]
off.sort(key=lambda o: o[0]); print(f"places: {len(off)}; 90% within {off[int(.9 * len(off))][0]:.1f} px; the worst:", *off[-6:], sep="\n   ")
print(f"lost, {len(lost)} texts:"); [print(f"   {n:<15}{s:>5}px  {a!r:<32} read {b!r}") for n, s, a, b in lost[::max(1, len(lost) // 90)]]
