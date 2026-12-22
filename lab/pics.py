"""TEMPORARY. A picture with text on it, shown to the engine in different ways."""
import sys, asyncio, time
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / "benchmarks/small-letters")]
import measure as M, pages
from PIL import Image, ImageOps, ImageFilter
from deskmemory import textlines as X
from deskmemory.ocr import MultiOcr
page = pages.all_pages()["video"]; M.all_pages = lambda: {"video": page}
ocr = MultiOcr(); zh = next(e for e in ocr.engines if e.by_lines)
def read(img):
    t = time.process_time(); lines = asyncio.run(zh.read_image_async(img)); return "\n".join("".join(t for t, _ in l) for l in lines), len(lines), 1000 * (time.process_time() - t)
for screen in sys.argv[1:]:
    w, h = map(int, screen.split("@")[0].split("x")); k = float(screen.split("@")[1])
    with TemporaryDirectory() as f: texts = M.draw(Path(f), w, h, k)["video"]; img = Image.open(Path(f) / "0.png").convert("RGB")
    area = (round(0 * k), round(31 * k), round(1400 * k), round(819 * k)); want = M.Counter()
    for t, boxes in texts:
        if all(b[0] + b[2] < 1400 and b[1] > 31 for b in boxes): want += M.searched(t)[0]
    p = img.crop(area); n = sum(want.values()); say = lambda name, im: print(f"   {name:<34}{im.size!s:<14}" + "{:5.0f}%  {} lines, {:.0f} ms".format(*(lambda r: (100 * M.share(want, M.searched(r[0])[0]) / n, r[1], r[2]))(read(im))), flush=True)
    print(f"\n== {screen}: {n} words on the picture"); say("the whole screenshot", img); say("the picture", p)
    for m in (4, 40, 120): say(f"with {m} px of white around", ImageOps.expand(p, m, "white"))
    say("with 40 px of its own around", img.crop((0, 0, min(img.width, area[2] + 60), min(img.height, area[3] + 60))))
    for s in (.75, .9, 1.1, 1.25, 1.5, 2): say(f"x{s}", p.resize((round(p.width * s), round(p.height * s)), Image.Resampling.LANCZOS))
    say("gray", p.convert("L").convert("RGB")); say("brightest channel only", Image.merge("RGB", [__import__("functools").reduce(__import__("PIL.ImageChops", fromlist=["x"]).darker, p.split())] * 3))
    half = (p.width // 2, p.height // 2); print("   quarters:", [read(p.crop((x, y, x + half[0], y + half[1])))[1] for x in (0, half[0]) for y in (0, half[1])])
