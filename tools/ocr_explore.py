"""Poke at the Windows OCR API directly, to see what it gives back.

    python tools/ocr_explore.py              # live screenshot in 3 seconds
    python tools/ocr_explore.py --id 16      # a saved screenshot
    python tools/ocr_explore.py --lang zh-Hans-CN --id 16

Prints: which OCR languages Windows has, then the first lines it read, and for
every word its POSITION on screen (x, y, width, height). Our recorder only
keeps the text, but the API returns positions too; week 3's redaction (blacking
out a card number on the screenshot) will need them.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from screenmemory.capture import grab  # noqa: E402
from screenmemory.config import Config  # noqa: E402
from screenmemory.ocr import encode_for_ocr  # noqa: E402


async def read(img: Image.Image, lang: str):
    # The same 5 Windows "buttons" ocr.py presses, written out one by one.
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    engine = OcrEngine.try_create_from_language(Language(lang))        # 1. get an engine
    stream = InMemoryRandomAccessStream()                              # 2. a memory "file"
    writer = DataWriter(stream)
    writer.write_bytes(encode_for_ocr(img))                            # 3. put the picture in
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)
    bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()  # 4. decode
    return await engine.recognize_async(bitmap)                        # 5. recognize


def main() -> None:
    from winrt.windows.media.ocr import OcrEngine

    args = sys.argv[1:]
    lang = "en-US"
    if "--lang" in args:
        i = args.index("--lang")
        lang = args[i + 1]
        del args[i:i + 2]

    print("OCR languages installed on this PC:",
          ", ".join(l.language_tag for l in OcrEngine.available_recognizer_languages))
    print("Largest image side OCR accepts:", OcrEngine.max_image_dimension, "px\n")

    if args[:1] == ["--id"]:
        from screenmemory.crypto import open_image
        from screenmemory.store import Store
        cfg = Config()
        store = Store(cfg.db_path)
        row = store.get(int(args[1]))
        img = open_image(store.key, cfg.data_dir / row[1]).convert("RGB")
        print(f"Using saved screenshot #{args[1]}")
    else:
        print("Taking a screenshot in 3 seconds...")
        time.sleep(3)
        img = grab(1)

    result = asyncio.run(read(img, lang))
    print(f"Engine: {lang} | lines found: {len(result.lines)} | text angle: {result.text_angle}\n")
    for n, line in enumerate(result.lines[:12], 1):
        print(f"line {n}: {line.text}")
        for w in line.words[:6]:
            r = w.bounding_rect
            print(f"    {w.text!r:<22} at x={r.x:.0f} y={r.y:.0f}  size {r.width:.0f}x{r.height:.0f}")
        if len(line.words) > 6:
            print(f"    ... {len(line.words) - 6} more words")


if __name__ == "__main__":
    main()
