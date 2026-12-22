"""TEMPORARY. Which texts are lost, what was cut out there, what was read; and the pictures themselves (made-up content), as text in the log."""
import base64, io, statistics
from common import *
import site_pages as site, textlines as T, way2 as W
names, c, times = sys.argv[1].split(","), sys.argv[2].replace("_", " "), 1.75
W.PAGES = {n: W.PAGES[n] for n in names}; truth = W.draw([c]); _, en, zh = engines(); k = CONFIGS[c][2]
for n in names:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); lines, once, flat, rough, tall = W.look(img, {}); have = bits(W.text_of(lines))[0]; whole = bits(read(zh, img.resize((round(img.width * times), round(img.height * times)), Image.Resampling.LANCZOS))[0])[0]
    print(f"\n-- {n}: {len(flat)} lines, {len(rough)} rough, {len(tall)} tall")
    for size, line, rects in truth[n, c]:
        w = bits(line)[0]; lost = sum(v for x, v in w.items() if not have[x]); could = sum(v for x, v in w.items() if whole[x])
        if lost > .5 * sum(w.values()) and could > sum(w.values()) - lost:
            r = [round(v * k) for v in (rects[0][0], rects[0][1], rects[0][0] + rects[0][2], rects[0][1] + rects[0][3])]; b = [f"{'x'.join(map(str, x))}" for x in flat + rough + tall if x[0] < r[2] and x[2] > r[0] and x[1] < r[3] and x[3] > r[1]]
            got = " / ".join("".join(t for t, _ in l) for l in lines if any(q[0] < r[2] and q[0] + q[2] > r[0] and r[1] < q[1] + q[3] / 2 < r[3] for _, q in l))
            print(f"   {size}px {line[:24]} at {r}: pieces {b[:4]}; read {got[:80]!r}")
    b = io.BytesIO(); img.save(b, "WEBP", lossless=True, quality=60); s = base64.b64encode(b.getvalue()).decode(); print(f"PICTURE {n}@{c} {len(s)}")
    for i in range(0, len(s), 3000): print("P:" + s[i:i + 3000])
    print("END", flush=True)
