"""Compare Windows OCR settings on ONE screenshot of your screen.

Usage (from the repo root, venv active):
    python tools/ocr_compare.py Calibri Insert Adobe CMAU1234567
    python tools/ocr_compare.py --id 16 铁床 玻璃       # re-test a saved screenshot
    python tools/ocr_compare.py --image D:\\some.png 铁床

It tries each engine x original / 2x / 3x upscaled,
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


def load_image(args: list[str]) -> tuple[Image.Image, list[str]]:
    """Return (image, probe words) based on --id / --image / live screen."""
    cfg = Config()
    if args[:1] == ["--id"]:
        from screenmemory.store import Store
        store = Store(cfg.db_path)
        row = store.get(int(args[1]))
        store.close()
        if not row:
            sys.exit(f"No capture with id {args[1]}")
        path = cfg.data_dir / row[1]
        print(f"Using saved screenshot #{args[1]}: {path}")
        return Image.open(path).convert("RGB"), args[2:]
    if args[:1] == ["--image"]:
        print(f"Using image file: {args[1]}")
        return Image.open(args[1]).convert("RGB"), args[2:]
    print("Taking a screenshot in 3 seconds... (switch to the window you want)")
    time.sleep(3)
    return grab(1), args


def main() -> None:
    img, probes = load_image(sys.argv[1:])
    out_dir = Config().data_dir / "ocr_compare"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Image size: {img.size[0]}x{img.size[1]}\n")

    for lang in ("en-US", "zh-Hans-CN", "zh-Hant-TW"):
        engine = WindowsOcr(lang)
        if engine.language.lower() != lang.lower():
            print(f"[{lang}] not installed (got {engine.language}), skipping")
            continue
        engine.recognize(Image.new("RGB", (64, 64), "white"))  # warm-up, not timed
        for scale in (1, 2, 3):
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
