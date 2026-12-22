"""TEMPORARY. How many lines does a screen give today, and how far apart are the words inside one of them?"""
import way2 as W
from way2 import *
c = sys.argv[1].replace("_", " "); truth = draw([c]); gaps = {"en": Counter(), "zh": Counter()}; N = Counter()
for n in PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); out = []
    for name, e in (("en", en), ("zh", zh)):
        text, lines = read(e, img); N[name, "lines"] += len(lines); N[name, "chars"] += len(normalize(text)); out.append(f"{name} {len(lines)} lines {len(normalize(text))} characters")
        for l in lines:
            ws = sorted((b for _, b in l), key=lambda b: b[0]); h = sorted(b[3] for b in ws)[len(ws) // 2]
            for a, b in zip(ws, ws[1:]): g = (b[0] - a[0] - a[2]) / max(h, 1); gaps[name][min(20, int(g))] += 1
    lines, big = T.find(img); q = [x for b in lines for x in T.cut(img, b)]
    if n in ("sheet", "admin", "news", "files", "code", "shop", "c_wx_promise"): print(f"{n:<14}", "; ".join(out), f"; pieces {len(q)}")
    if n in ("sheet", "admin"):
        for l in lines_ if (lines_ := read(zh, img)[1][8:14]) else []: print("      zh:", "".join(t + (" " * int(max(0, (b2[0] - b[0] - b[2]) // 8)) if b2 else "") for (t, b), (_, b2) in zip(l, l[1:] + [("", None)]))[:200])
        for l in read(en, img)[1][8:14]: print("      en:", " ".join(t for t, _ in l)[:200])
print("all pages:", dict(N)); [print(name, "gaps between words of a line, in letter heights:", sorted(g.items())) for name, g in gaps.items()]
