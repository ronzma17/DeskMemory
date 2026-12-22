"""TEMPORARY. One page of the repo's own measurement: what is lost, and which pictures were read as what."""
import sys, asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / "benchmarks/small-letters")]
import measure as M, pages
from PIL import Image
from deskmemory import textlines as X
from deskmemory.ocr import MultiOcr
name, screen = sys.argv[1], sys.argv[2]; w, h = map(int, screen.split("@")[0].split("x")); k = float(screen.split("@")[1]); page = pages.all_pages()[name]; M.all_pages = lambda: {name: page}
ocr = MultiOcr(); real = X.Reader._picture
async def picture(self, img, box, larger):
    r = await real(self, img, box, larger); print("   picture", box, (box[2] - box[0], box[3] - box[1]), larger, " / ".join("".join(t for t, _ in l) for l in r)[:150]); return r
X.Reader._picture = picture
with TemporaryDirectory() as f:
    texts = M.draw(Path(f), w, h, k)[name]; img = Image.open(Path(f) / "0.png").convert("RGB")
whole = "\n".join(r[0] for r in asyncio.run(ocr._at_once(img, ocr.engines))); lined, lines = ocr.recognize_full(img); a, b = M.searched(whole)[0], M.searched(lined)[0]
for t, boxes in texts:
    want = M.searched(t)[0]; n = sum(want.values()); x, y = M.share(want, a), M.share(want, b)
    if y < n:
        r = [v * k for v in (min(q[0] for q in boxes), boxes[0][1], max(q[0] + q[2] for q in boxes), boxes[-1][1] + boxes[-1][3])]
        print(f"   {n} words, at once {x}, by lines {y}: {t!r} at {[round(v) for v in r]} read", " / ".join("".join(t for t, _ in l) for l in lines if any(q[0] < r[2] and q[0] + q[2] > r[0] and r[1] < q[1] + q[3] / 2 < r[3] for _, q in l))[:140])
