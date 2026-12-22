"""How much of the text on a screen can be found later? The whole screenshot read at once, and line by line.

    python benchmarks/small-letters/measure.py                                # 1080p at 100%
    python benchmarks/small-letters/measure.py 1920x1080@1.25 3840x2160@1.5   # width x height @ display scaling
    python benchmarks/small-letters/measure.py 3840x2160@2 --json out.json

Draws the pages of pages.py in Edge and reads them with the recognition the app uses, so it needs Windows with
Chinese text recognition (Settings > Language, or tools/chinese_recognition.py) and `pip install playwright`.
What counts is what people type into a search: two Chinese characters in a row, an English word, a number.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import json
from pathlib import Path
import re
import statistics
import sys
from tempfile import TemporaryDirectory
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE)]

from PIL import Image  # noqa: E402

from deskmemory.ocr import MultiOcr  # noqa: E402
from deskmemory.textnorm import normalize  # noqa: E402
from pages import all_pages  # noqa: E402

# Every piece of text that is completely visible, with its places: [text, [[left, top, width, height] per line]]
VISIBLE = """() => {
  const out = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walk.nextNode()) {
    const node = walk.currentNode, range = document.createRange()
    range.selectNodeContents(node)
    const boxes = [...range.getClientRects()], text = node.textContent.trim()
    const seen = b => [[b.left + 3, b.top + b.height / 2], [b.right - 3, b.top + b.height / 2], [b.left + b.width / 2, b.top + 3],
                       [b.left + b.width / 2, b.bottom - 3]].every(([x, y]) => { const e = document.elementFromPoint(x, y); return e && node.parentElement.contains(e) })
    if (text && boxes.length && boxes.every(seen)) out.push([text, boxes.map(b => [b.left, b.top, b.width, b.height])])
  }
  return out
}"""


def draw(folder: Path, width: int, height: int, scaling: float) -> dict:
    """The pages as pictures in a folder. Returns what stands on them."""
    from playwright.sync_api import sync_playwright
    texts = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", args=["--enable-lcd-text"])
        view = browser.new_context(viewport={"width": round(width / scaling), "height": round(height / scaling)}, device_scale_factor=scaling).new_page()
        for i, (name, html) in enumerate(all_pages().items()):
            view.set_content(html)
            view.screenshot(path=str(folder / f"{i}.png"))
            texts[name] = view.evaluate(VISIBLE)
        browser.close()
    return texts


def searched(text: str) -> tuple[Counter, Counter]:
    """(all pairs of Chinese characters, all English words and numbers)"""
    text = normalize(text).lower()
    pairs = Counter(run[i:i + 2] for run in re.findall(r"[\u3400-\u9fff]{2,}", text) for i in range(len(run) - 1))
    return pairs, Counter(re.findall(r"[a-z]{3,}|\d{3,}", text))


def share(want: Counter, have: Counter) -> int:
    return sum(n for word, n in want.items() if have[word])


def places_off(texts, lines, scaling: float) -> list[float]:
    """How far the first characters of a line are from where they were drawn, in pixels."""
    off = []
    for text, boxes in texts:
        first = re.sub(r"\s", "", normalize(text))[:4]
        if len(boxes) != 1 or not re.fullmatch(r"[\u3400-\u9fff]{4}", first):
            continue
        left, top, _, height = (v * scaling for v in boxes[0])
        for line in lines:
            if "".join(t for t, _ in line[:4]) == first and abs(line[0][1][0] - left) < 40 and top < line[0][1][1] + line[0][1][3] / 2 < top + height:
                off.append(max(abs(line[0][1][0] - left), abs(line[0][1][1] + line[0][1][3] / 2 - top - height / 2)))
                break
    return off


class Clock:
    """Milliseconds of processor time and of waiting."""
    def __enter__(self):
        self.start = time.process_time(), time.perf_counter()
        return self

    def __exit__(self, *_):
        self.cpu, self.wait = 1000 * (time.process_time() - self.start[0]), 1000 * (time.perf_counter() - self.start[1])


def measure(ocr: MultiOcr, width: int, height: int, scaling: float) -> dict:
    total, found, cost, by_page, off = Counter(), Counter(), Counter(), {}, []
    with TemporaryDirectory() as folder:
        for i, (name, texts) in enumerate(draw(Path(folder), width, height, scaling).items()):
            with Image.open(Path(folder) / f"{i}.png") as f:
                img = f.convert("RGB")
            with Clock() as at_once:
                whole = "\n".join(r[0] for r in asyncio.run(ocr._at_once(img, ocr.engines)))
            ocr.forget()
            with Clock() as first:
                lined = ocr.recognize_full(img)[0]
            off += places_off(texts, ocr.last_lines, scaling)
            with Clock() as again:
                ocr.recognize_full(img)
            cost.update(whole=at_once.cpu, whole_wait=at_once.wait, lines=first.cpu, lines_wait=first.wait, again=again.cpu, again_wait=again.wait)
            for kind, want, a, b in zip(("chinese", "english"), searched("\n".join(t for t, _ in texts)), searched(whole), searched(lined)):
                total[kind] += (n := sum(want.values()))
                found[kind, "whole"] += (one := share(want, a))
                found[kind, "lines"] += (two := share(want, b))
                if n and (kind == "chinese" or name.startswith("English")):
                    by_page[name] = [n, round(100 * one / n, 1), round(100 * two / n, 1)]
    out = {"screen": f"{width}x{height}@{scaling:g}", "pages": len(by_page), "words": dict(total)}
    out |= {f"{kind} found, {way}": round(100 * found[kind, way] / total[kind], 1) for kind in total for way in ("whole", "lines")}
    out |= {f"ms per screen, {k}": round(v / len(by_page)) for k, v in cost.items()}
    return out | {"places off by, median": round(statistics.median(off), 1), "places off by, 95% within": round(sorted(off)[int(.95 * len(off))], 1), "by page [words, whole, lines]": by_page}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("screens", nargs="*", default=["1920x1080@1"])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    ocr = MultiOcr()
    if not any(getattr(e, "by_lines", False) for e in ocr.engines):
        sys.exit("This computer has no Chinese text recognition.")
    ocr.recognize_full(Image.new("RGB", (400, 200), "white"))      # the first picture takes longer
    results = []
    for screen in args.screens:
        width, height, scaling = re.fullmatch(r"(\d+)x(\d+)@([\d.]+)", screen).groups()
        r = measure(ocr, int(width), int(height), float(scaling))
        results.append(r)
        print(f"\n{screen}: {r['words']['chinese']:,} Chinese and {r['words']['english']:,} English words on {r['pages']} pages")
        for kind in ("chinese", "english"):
            print(f"   {kind:<8} found: read at once {r[f'{kind} found, whole']}%, line by line {r[f'{kind} found, lines']}%")
        print("   processor time per screen: " + ", ".join(f"{a} {r[f'ms per screen, {b}']} ms" for a, b in (("at once", "whole"), ("line by line", "lines"), ("the same screen again", "again"))))
        print(f"   places: {r['places off by, median']} px off, 95% within {r['places off by, 95% within']}")
        for name, (n, whole, lines) in r["by page [words, whole, lines]"].items():
            print(f"      {name:<20}{n:>6} words  {whole:>5}% -> {lines}%")
        sys.stdout.flush()
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", "utf8")


if __name__ == "__main__":
    main()
