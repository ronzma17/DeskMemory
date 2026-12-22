"""TEMPORARY. The app's own code with other sizes of the letters."""
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
from deskmemory import textlines as X
c = sys.argv[1].replace("_", " "); truth = draw([c]); m = MultiOcr(); names = [n for n in PAGES if n not in ("english", "scenes") and any(bits(l)[0] for _, l, _ in truth[n, c])]
imgs = {n: Image.open(SHOTS / f"{n}@{c}.png").convert("RGB") for n in names}; want = {}; ens = {}
for n in names:
    want[n] = Counter()
    for _, line, _ in truth[n, c]: want[n] += bits(line)[0]
SIZES = [((20, 1.0), (26, .7)), ((22, 1.0), (28, .7)), ((24, 1.0), (30, .7)), ((22, 1.0), (32, .7)), ((20, 1.0), (30, .7)), ((24, 1.0), (20, .7)), ((22, 1.0), (28, .5)), ((22, 1.0), (28, 1.0)), ((23, .85), (27, .6)), ((23, 1.0), (19, .6))]
total = sum(sum(w.values()) for w in want.values()); dark = [n for n in names if n in ("comments", "calendar", "code", "video", "tickets") or "dark" in n]; td = sum(sum(want[n].values()) for n in dark)
def run(ways, on_dark):
    X.WAYS, X.ON_DARK = ways, on_dark; m.forget(); a = b = d = 0; t = time.process_time(); per = {}
    for n in names:
        text, _ = m.recognize_full(imgs[n], ["zh-Hans-CN"]); h1, h2 = bits(text)[0], bits(text_of(m.last_lines))[0]; s = sum(v for w, v in want[n].items() if h1[w]); a += s; b += sum(v for w, v in want[n].items() if h2[w]); d += s * (n in dark); per[n] = 100 * s / max(1, sum(want[n].values()))
    return 100 * a / total, 100 * b / total, 100 * d / td, 1000 * (time.process_time() - t) / len(names), per
print(f"\n== {c}: {total} two-character words on {len(names)} pages, {td} on those with light letters on dark")
for ways in SIZES: r = run(ways, 1.0); print(f"   {ways}: {r[0]:.1f}% (one reading {r[1]:.1f}), light on dark {r[2]:.1f}%; {r[3]:.0f} ms", flush=True)
for o in (1.2, 1.4, 1.7): r = run(((22, 1.0), (28, .7)), o); print(f"   on dark x{o}: {r[0]:.1f}% (one reading {r[1]:.1f}), light on dark {r[2]:.1f}%  " + "; ".join(f"{n} {r[4][n]:.0f}" for n in dark), flush=True)
r = run(((22, 1.0), (28, .7)), 1.0); print("   by page with 22/28: " + "; ".join(f"{n} {v:.0f}" for n, v in r[4].items()))
