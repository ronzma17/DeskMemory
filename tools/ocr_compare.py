"""Compare Windows OCR settings on ONE screenshot of your screen.

Usage (from the repo root, venv active):
    python tools/ocr_compare.py Calibri Insert Adobe CMAU1234567

It tries: Chinese vs English engine x original vs 2x upscaled,
prints the time for each, and which of your probe words were found.
Full text goes to %LOCALAPPDATA%\\ScreenMemory\\ocr_compare\\ (NOT the repo,
because it contains whatever was on your screen).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

# Let "import screenmemory" work when run as `python tools/ocr_compare.py`.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from screenmemory.capture import grab  # noqa: E402
from screenmemory.config import Config  # noqa: E402
from screenmemory.ocr import MultiOcr, WindowsOcr  # noqa: E402


def main() -> None:
    probes = sys.argv[1:]
    out_dir = Config().data_dir / "ocr_compare"
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Taking a screenshot in 3 seconds... (switch to the window you want)")
    time.sleep(3)
    img = grab(1)
    print(f"Screenshot size: {img.size[0]}x{img.size[1]}\n")

    for lang in ("en-US", "zh-Hans-CN", "zh-Hant-TW"):
        engine = WindowsOcr(lang)
        if engine.language.lower() != lang.lower():
            print(f"[{lang}] not installed (got {engine.language}), skipping")
            continue
        engine.recognize(Image.new("RGB", (64, 64), "white"))  # warm-up, not timed
        for scale in (1, 2):
            im = img if scale == 1 else img.resize(
                (img.width * scale, img.height * scale), Image.LANCZOS)
            t0 = time.perf_counter()
            text = engine.recognize(im)
            ms = (time.perf_counter() - t0) * 1000

            name = f"{lang}_x{scale}"
            (out_dir / f"{name}.txt").write_text(text, encoding="utf-8")
            found = [w for w in probes if w.lower() in text.lower()]
            missed = [w for w in probes if w not in found]
            print(f"{name:<14} {ms:6.0f} ms  {len(text):5d} chars  "
                  f"found {len(found)}/{len(probes)}"
                  + (f"  missed: {', '.join(missed)}" if missed else ""))

    # The setting the recorder actually uses: all engines in parallel, original size.
    multi = MultiOcr(Config().ocr_languages)
    multi.recognize(Image.new("RGB", (64, 64), "white"))  # warm-up
    t0 = time.perf_counter()
    text = multi.recognize(img)
    ms = (time.perf_counter() - t0) * 1000
    (out_dir / "combined.txt").write_text(text, encoding="utf-8")
    found = [w for w in probes if w.lower() in text.lower()]
    missed = [w for w in probes if w not in found]
    print(f"\nCOMBINED ({' + '.join(multi.languages)}, parallel)")
    print(f"{'':<14} {ms:6.0f} ms  {len(text):5d} chars  found {len(found)}/{len(probes)}"
          + (f"  missed: {', '.join(missed)}" if missed else ""))

    print(f"\nFull text saved in: {out_dir}")


if __name__ == "__main__":
    main()
