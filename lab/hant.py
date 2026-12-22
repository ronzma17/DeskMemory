"""TEMPORARY. With Traditional Chinese recognition too."""
import re, subprocess, sys
from pathlib import Path
src = Path("tools/chinese_recognition.py").read_text("utf8").replace("OCR-zh-cn-Package", "OCR-zh-tw-Package").replace(r"C:\Windows\OCR\zh-cn", r"C:\Windows\OCR\zh-tw").replace('/ "chinese"', '/ "chinese-tw"')
Path("lab/tw_tool.py").write_text(src, "utf8"); print(subprocess.run([sys.executable, "-X", "utf8", "lab/tw_tool.py"], capture_output=True, text=True).stdout[-300:], flush=True)
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
c = "FHD 100"; truth = draw([c]); m = MultiOcr(); print("languages:", m.languages, flush=True)
def recall(text, n):
    want = Counter(); [want.update(bits(l)[0]) for _, l, _ in truth[n, c]]; have = bits(text)[0]; return 100 * sum(v for w, v in want.items() if have[w]) / max(1, sum(want.values()))
for n in ("trad", "news", "admin"):
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); before = "\n".join(read(e, img)[0] for e in m.engines); print(f"{n}: before, all three {recall(before, n):.1f}%")
    for only in (None, ["en-US", "zh-Hans-CN"], ["en-US", "zh-Hant-TW"]):
        m.forget()
        with Timer() as t: text, _ = m.recognize_full(img, only)
        print(f"   now {only or 'all three'}: {recall(text, n):.1f}%, {t.cpu:.0f} ms of processor, {t.wall:.0f} ms")
print(m.recognize_full(Image.open(SHOTS / f"trad@{c}.png").convert("RGB"), ["zh-Hant-TW"])[0][:300])
