"""Run a local macOS smoke test. No automatic recording, network or real account."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory


def roundtrip(root, text):
    from .store import Store
    path = root / "preview.db"
    db = Store(path)
    try:
        db.add(ts=time.time(), image_path="", dhash="0", app="Preview",
               window_title="Test", size=(900, 180), text=text)
    finally:
        db.close()
    db = Store(path)
    try:
        return bool(db.search("DeskMemory"))
    finally:
        db.close()


def main():
    import argparse
    import platform
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-once", action="store_true", help="Read the main display once in memory")
    args = parser.parse_args()
    if sys.platform != "darwin" or int(platform.mac_ver()[0].split(".")[0]) < 14:
        parser.error("Requires macOS 14 or later")
    from PIL import Image, ImageDraw
    from .ocr import MultiOcr
    from .mac_native import capture_once
    ocr = MultiOcr()
    sample = Image.new("RGB", (900, 180), "white")
    ImageDraw.Draw(sample).text((40, 40), "DeskMemory 2026", fill="black", font_size=64)
    text = ocr.recognize(sample)
    with TemporaryDirectory() as folder:
        if not roundtrip(Path(folder), text):
            raise RuntimeError("Synthetic OCR and encrypted search check failed")
    print("Vision, Keychain and encrypted search passed.")
    if args.capture_once:
        try:
            image = capture_once()
        except PermissionError as e:
            raise SystemExit(str(e)) from e
        _, lines = ocr.recognize_full(image)
        print(f"One frame {image.width} x {image.height}, {len(lines)} lines. Nothing saved.")


if __name__ == "__main__":
    main()
