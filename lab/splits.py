"""TEMPORARY. What is a character taken for? True lines against what was read in the same place."""
import way2 as W, difflib
from way2 import *
from deskmemory.ocr import MultiOcr
c = sys.argv[1].replace("_", " "); k = CONFIGS[c][2]; truth = draw([c]); m = MultiOcr(); two, one, n_chars = Counter(), Counter(), Counter()
for n in PAGES:
    if n in ("english", "trad", "scenes", "photos", "video"): continue
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); m.recognize_full(img, ["zh-Hans-CN"]); lines = [("".join(t for t, _ in l), min(b[1] for _, b in l), max(b[1] + b[3] for _, b in l), min(b[0] for _, b in l), max(b[0] + b[2] for _, b in l)) for l in m.last_lines]
    for size, line, rects in truth[n, c]:
        if len(rects) > 1: continue
        t0 = normalize(line); x0, y0, w, h = (v * k for v in rects[0]); y = y0 + h / 2
        if len(re.findall(r"[\u3400-\u9fff]", t0)) < 2: continue
        near = [normalize(t) for t, a, b, l, r in lines if a < y < b and l < x0 + w and r > x0]
        for ch in t0: n_chars[ch] += 1
        for got in near:
            s = difflib.SequenceMatcher(None, t0, got, autojunk=False)
            if s.ratio() < .5 and len(t0) > 2: continue
            for op, a, b, d, e in s.get_opcodes():
                if op == "replace" and b - a == 1 and e - d == 2: two[t0[a:b], got[d:e]] += 1
                elif op == "replace" and b - a == e - d: one.update(zip(t0[a:b], got[d:e]))
print(f"\n== {c}: one character read as two"); print("  ".join(f"{a}>{b} {v}/{n_chars[a]}" for (a, b), v in two.most_common(90)))
print("one as another:"); print("  ".join(f"{a}>{b} {v}/{n_chars[a]}" for (a, b), v in one.most_common(110)))
