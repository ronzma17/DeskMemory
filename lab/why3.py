"""TEMPORARY. Some pages only: which words the old way found and the new one doesn't, and what stands there now."""
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
from deskmemory import textlines
c = sys.argv[1].replace("_", " "); only = sys.argv[2].split(","); k = CONFIGS[c][2]; W.PAGES = {n: f for n, f in PAGES.items() if n in only}; truth = W.draw([c]); m = MultiOcr()
for n in W.PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); text, lines = m.recognize_full(img); have = bits(text)[0]
    old = bits("\n".join(e.recognize(img)[0] for e in m.engines))[0]; t = o = g = 0; out = []
    for size, line, rects in truth[n, c]:
        w = bits(line)[0]; t += sum(w.values()); a = sum(v for x, v in w.items() if have[x]); b = sum(v for x, v in w.items() if old[x]); g += a; o += b
        if a < sum(w.values()):
            r = [v * k for v in (min(q[0] for q in rects), rects[0][1], max(q[0] + q[2] for q in rects), rects[-1][1] + rects[-1][3])]
            got = " / ".join("".join(t for t, _ in l) for l in lines if any(q[0] < r[2] and q[0] + q[2] > r[0] and r[1] - 4 < q[1] + q[3] / 2 < r[3] + 4 for _, q in l))
            out.append((size, sum(w.values()), b, a, line[:40], got[:110]))
    print(f"\n== {c} {n}: {t} words, before {o}, now {g}")
    for size, w, b, a, line, got in out: print(f"   {round(size * k):>3}px {w:>2} words, before {b:>2}, now {a:>2}  {line!r}   read {got!r}")
