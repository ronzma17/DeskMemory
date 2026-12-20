"""Optional high-detail previews of *already approved and masked* screenshots.

Use the existing independent DMR1 reader. A small AVIF shows the scene and
only selected screen rectangles retain native RGB. No text or image metadata
is serialized. The caller owns consent, encryption and the final disk budget.
"""
from __future__ import annotations

import re

from PIL import Image, ImageChops

from . import preview, regions, shotcodec
from .keyframes import signal
from .textnorm import normalize

Box = tuple[int, int, int, int]
_MAX_PIXELS = 12_000_000
_MAX_BOXES = 64
_MAX_LINES = 8
_AMOUNT = re.compile(r"[$€¥£]\s*\d|\d[.,]\d\d(?!\d)|\d元|\b(?:USD|EUR|RMB|CNY)\s*\d", re.I)
_REFERENCE = re.compile(
    r"\b[A-Z]{2,10}[- #]?\d{4,}|"
    r"(?:\b(?:invoice|order|reference|tracking|booking|shipment)|发票|订单|单号|柜号|编号|运单)"
    r"[^\d\n]{0,16}\d{2,}", re.I)


def _rank(text: str) -> int:
    kind = signal(text)
    # Prefer completed transactions and their amounts to clock/date labels.
    result = 6 if kind == "result" else 0
    value = 5 if _AMOUNT.search(text) else 4 if _REFERENCE.search(text) else 0
    return result + value or {"incoming": 3, "attachment": 3, "value": 1}.get(kind, 0)


def protected_boxes(lines, size: tuple[int, int], max_bytes: int) -> tuple[Box, ...]:
    """Padded half-open rectangles guaranteed exact if encode succeeds.

    Vision may return one box per line, Windows OCR several boxes per line.
    Rank complete lines so payment labels and decimal separators stay with
    the number. Oversized or malformed inputs decline the optional trial.
    """
    if (not isinstance(size, (list, tuple)) or len(size) != 2
            or not all(isinstance(n, int) for n in size)):
        return ()
    w, h = size
    if (not isinstance(max_bytes, int) or max_bytes < 1024
            or min(size) <= 0 or not preview.EDGE < max(size) <= 16383
            or w * h > _MAX_PIXELS):
        return ()
    # Limit effort in noisy screenshots. Area is an estimate only. Acceptance
    # still requires that the complete encoded file fit the byte allowance.
    room = min(96_000, w * h // 6, max_bytes * 4)
    candidates = []
    words = chars = 0
    try:
        for i, line in enumerate(lines):
            if i >= 1536 or not isinstance(line, (list, tuple)):
                return ()
            words += len(line)
            if words > 8192:
                return ()
            boxes = shotcodec.text_regions([line], size)
            if boxes is None or any(x0 >= x1 or y0 >= y1 for x0, y0, x1, y1 in boxes):
                return ()
            labels = [word for word, _ in line]
            length = sum(len(word) for word in labels)
            chars += length
            if length > 2048 or chars > 100_000:
                return ()
            score = _rank(normalize(" ".join(labels)))
            if score:
                candidates.append((score, boxes))
    except (TypeError, ValueError, OverflowError):
        return ()

    chosen = set()
    count = 0
    for _, boxes in sorted(candidates, key=lambda item: -item[0]):
        extra = boxes - chosen
        if not extra or len(chosen) + len(extra) > _MAX_BOXES:
            continue
        cost = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in extra)
        if cost > room:
            continue
        chosen.update(extra)
        room -= cost
        count += 1
        if count >= _MAX_LINES:
            break
    return tuple(sorted(chosen))


def encode(img: Image.Image, lines, max_bytes: int) -> bytes | None:
    """Try at most one context and one foreground, with no retry or disk I/O.

    max_bytes excludes the encrypted envelope. The ordinary preview can
    still be tried if this returns None. Avoid this trial on busy machines.
    """
    if img.mode != "RGB" or not isinstance(max_bytes, int):
        return None
    try:
        limit = min(max_bytes, preview.MAX_BYTES)
        boxes = protected_boxes(lines, img.size, limit)
        if not boxes:
            return None

        # Compress the cheap component first. Do not allocate a full-size
        # foreground when the scene alone would exhaust the allowance.
        edge = 224 if limit < 8192 else 320 if limit < 16384 else preview.EDGE
        ratio = edge / max(img.size)
        size = tuple(max(1, round(n * ratio)) for n in img.size)
        with img.resize(size, Image.Resampling.BILINEAR, reducing_gap=1.3) as scene:
            scene.info.clear()
            background = shotcodec._optional(scene, "AVIF", quality=32, subsampling="4:2:0",
                                             codec="aom", speed=9, max_threads=1, icc_profile=None)
        if not background or len(background) >= limit:
            return None

        # Start transparent black so even an encoder preserving hidden RGB
        # cannot carry pixels outside the authorized rectangles.
        with Image.new("RGBA", img.size) as front:
            for box in boxes:
                front.paste(img.crop(box), box)
            foreground = shotcodec._optional(front, "WEBP", lossless=True, method=1, quality=50)
        if not foreground or len(foreground) + len(background) > limit:
            return None
        data = regions.pack(foreground, background)
        if len(data) > limit:
            return None
        with regions.decode(data) as actual:
            if actual.size != img.size:
                return None
            for box in boxes:
                if ImageChops.difference(img.crop(box), actual.crop(box)).getbbox() is not None:
                    return None
        return data
    except (ImportError, KeyError, MemoryError, OSError, OverflowError, RuntimeError, TypeError, ValueError):
        return None
