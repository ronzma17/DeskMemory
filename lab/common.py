"""TEMPORARY (branch lab/windows-ocr only)."""
import asyncio, re, sys, time
from collections import Counter
from pathlib import Path
HERE = Path(__file__).resolve().parent; sys.path[:0] = [str(HERE.parent), str(HERE)]
from PIL import Image
from deskmemory.ocr import MultiOcr, encode_for_ocr
from deskmemory.textnorm import normalize
SHOTS = Path("D:/shots") if Path("D:/").exists() else HERE / "shots_"; SHOTS.mkdir(exist_ok=True)
CONFIGS = {"FHD 100": (1920, 1080, 1), "QHD 100": (2560, 1440, 1), "FHD 125": (1536, 864, 1.25), "QHD 125": (2048, 1152, 1.25), "UHD 150": (2560, 1440, 1.5), "UHD 200": (1920, 1080, 2)}
JS = """() => { const out = []; const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const n = w.currentNode, t = n.textContent.trim(); if (!t) continue; const r = document.createRange(); r.selectNodeContents(n); const size = parseFloat(getComputedStyle(n.parentElement).fontSize);
    const all = [...r.getClientRects()]; if (!all.length) continue; const seen = all.every(b => [[b.left + 3, b.top + b.height / 2], [b.left + b.width / 2, b.top + b.height / 2], [b.right - 3, b.top + b.height / 2], [b.left + b.width / 2, b.top + 3], [b.left + b.width / 2, b.bottom - 3]].every(([x, y]) => {
      const e = document.elementFromPoint(x, y); return e && (e === n.parentElement || n.parentElement.contains(e)); })); if (seen) out.push([size, t, all.map(b => [b.left, b.top, b.width, b.height])]); } return out; }"""
def bits(text):
    """Two Chinese characters in a row, or an English word or number: what people type into a search."""
    t = normalize(text).lower(); han = [m[i:i + 2] for m in re.findall(r"[\u3400-\u9fff]{2,}", t) for i in range(len(m) - 1)]
    return Counter(han), Counter(re.findall(r"[a-z]{3,}|\d{3,}", t))
_ocr = None
def engines():
    global _ocr
    if _ocr is None: _ocr = MultiOcr()
    en = next((x for x in _ocr.engines if x.language.lower().startswith("en")), _ocr.engines[0]); zh = next((x for x in _ocr.engines if x.language.lower().startswith("zh")), None)
    return _ocr, en, zh
def read(engine, img):
    async def one(): return await engine.read_bytes_async(encode_for_ocr(engine.fit(img)))
    return asyncio.run(one())
class Timer:
    def __enter__(self): self.t, self.c = time.perf_counter(), time.process_time(); return self
    def __exit__(self, *a): self.wall, self.cpu = 1000 * (time.perf_counter() - self.t), 1000 * (time.process_time() - self.c)
def browser(p, lcd=False):
    return p.chromium.launch(channel="msedge", args=["--enable-lcd-text"] if lcd else [])
