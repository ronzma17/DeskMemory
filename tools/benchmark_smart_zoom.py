"""Measure native text fidelity in the six synthetic UHD storage-lab scenes.

Run with a generated lab directory containing fixtures/UHD-*.png and tokens.txt.
Requires local Tesseract with English data. Only aggregate results are printed.
The OCR probe is independent of Windows OCR, macOS Vision and browser rendering.
"""
from __future__ import annotations

import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from PIL import Image, ImageChops

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskmemory import bands, budget, regions, shotcodec

SAMPLES = ("mixed", "photo", "grid", "mail", "code", "paper")
PANELS = {"digits": (12, 1866, 921, 2042), "cjk": (996, 1866, 1905, 2043),
          "color": (24, 2055, 990, 2133)}


def ocr(img, *args):
    buf = BytesIO()
    img.save(buf, "PNG", compress_level=1)
    answer = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", *args],
                            input=buf.getvalue(), capture_output=True, check=True,
                            timeout=90, env=dict(os.environ, OMP_THREAD_LIMIT="1"))
    return answer.stdout.decode("utf-8")


def distance(target, observed):
    row = list(range(len(observed) + 1))
    for i, a in enumerate(target, 1):
        new = [i]
        for j, b in enumerate(observed, 1):
            new.append(min(new[-1] + 1, row[j] + 1, row[j-1] + int(a != b)))
        row = new
    return row[-1]


def errors(img, target):
    out = []
    digits = img.crop(PANELS["digits"])
    for scale in (1, 2, 3):
        scaled = digits.resize((digits.width * scale, digits.height * scale), Image.Resampling.LANCZOS)
        result = ocr(scaled, "--psm", "6", "-c", "tessedit_char_whitelist=0123456789")
        out.append(distance(target, "".join(re.findall(r"[0-9]", result))))
    return out


def measure(folder, name, target):
    with Image.open(folder / "fixtures" / f"UHD-{name}.png") as src:
        if src.size != (3840, 2160):
            raise ValueError("Expected native UHD fixtures")
        img = src.convert("RGB")
    words = []
    for line in ocr(img, "--psm", "11", "tsv").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 12 and parts[0] == "5" and parts[11].strip():
            words.append((parts[11], tuple(map(int, parts[6:10]))))
    boxes = shotcodec.text_regions([words], img.size)
    if not boxes:
        raise ValueError("No usable OCR coordinates")
    t = time.perf_counter()
    before, baseline = shotcodec._standard(img)
    elapsed = time.perf_counter() - t
    t = time.perf_counter()
    after, payload = shotcodec.encode(img, boxes=boxes)
    cost = time.perf_counter() - t
    pic = regions.decode(payload) if after == ".dmr" else Image.open(BytesIO(payload)).convert("RGB")
    if img.size != pic.size:
        raise ValueError("Resolution changed")
    diff = ImageChops.difference(img, pic)
    changed = sum(diff.crop(box).getbbox() is not None for box in boxes)
    if payload.startswith(bands.MAGIC):
        if diff.getbbox() or budget._round(len(payload) + 32) >= budget._round(len(baseline) + 32):
            raise ValueError("Band gate failed")
        after = ".bands.dmr"
    elif after == ".dmr" and (changed or len(payload) > .8 * len(baseline)):
        raise ValueError("Region gate failed")
    peaks = {k: max(v for _, v in diff.crop(rect).getextrema()) for k, rect in PANELS.items()}
    return dict(scene=name, before=before, after=after, original_bytes=len(baseline),
                encoded_bytes=len(payload), original_seconds=round(elapsed, 3), seconds=round(cost, 3),
                ocr_boxes=len(boxes), changed_boxes=changed, peak_rgb_error=peaks, digits=len(target),
                source_digit_errors_1x_2x_3x=errors(img, target),
                encoded_digit_errors_1x_2x_3x=errors(pic, target))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    truth = "".join((args.lab / "tokens.txt").read_text("utf-8").split())
    if not re.fullmatch("[0-9]{240}", truth):
        parser.error("Expected 240 reference digits from the synthetic lab")
    print(json.dumps([measure(args.lab, name, truth) for name in SAMPLES], indent=2))
