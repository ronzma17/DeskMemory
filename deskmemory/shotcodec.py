"""Encode approved, already masked RGB screenshots without writing plaintext."""
from __future__ import annotations

from io import BytesIO
from math import floor, ceil, isfinite

from PIL import Image, features


def image_type(data: bytes) -> tuple[str, str]:
    """Identify decrypted media by content. Legacy callers assume JPEG."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return ".avif", "image/avif"
    return ".jpg", "image/jpeg"


def _pack(img: Image.Image, fmt: str, **options) -> bytes:
    buf = BytesIO()
    img.save(buf, fmt, **options)
    data = buf.getvalue()
    # A local build can have an encoder but no working decoder. Check the
    # entire stream while the source can still be saved in another format.
    with Image.open(BytesIO(data), formats=(fmt,)) as check:
        if check.size != img.size or check.format != fmt:
            raise ValueError("Unexpected screenshot format or dimensions")
        check.load()
    return data


def _optional(img: Image.Image, fmt: str, **options) -> bytes | None:
    try:
        if features.check_module(fmt.lower()):
            return _pack(img, fmt, **options)
    except (ImportError, KeyError, OSError, RuntimeError, ValueError):
        # Missing plugin, unsupported image size or native codec failure.
        pass
    return None


# Lossless pictures larger than this many bytes per pixel are worth a lossy trial.
EXACT_LIMIT = 0.15


def _flat(img: Image.Image) -> bool:
    """Flat UI, where lossless compresses well: few colors in a coarse sample."""
    return img.resize((160, 90), Image.Resampling.NEAREST).getcolors(1100) is not None


def _standard(img: Image.Image, *, fast: bool = False) -> tuple[str, bytes]:
    """Return a filename extension and a complete, independently readable image.

    Keep every pixel for flat UI where lossless WebP compresses well. When
    detail is expensive, preserve native dimensions and full chroma resolution.
    """
    if img.mode != "RGB" or not img.width or not img.height:
        raise ValueError("Expected a non-empty RGB screenshot")
    pixels = img.width * img.height
    # Bound the extra work on unusually large combined desktops or a busy PC.
    if not fast and pixels <= 40_000_000:
        exact = None
        if _flat(img):
            # In lossless mode, quality controls effort, not fidelity.
            exact = _optional(img, "WEBP", lossless=True, method=4, quality=90)
            if exact is not None and len(exact) <= pixels * EXACT_LIMIT:
                return ".webp", exact
        other = _optional(img, "AVIF", quality=58, subsampling="4:4:4",
                          codec="aom", speed=8, max_threads=1, icc_profile=None)
        # Only sacrifice an available lossless copy for substantial savings.
        if exact is not None and (other is None or len(other) >= len(exact) * 0.80):
            return ".webp", exact
        if other is not None:
            return ".avif", other
    return ".jpg", _pack(img, "JPEG", quality=80, subsampling=0, optimize=True)


def text_regions(lines, size):
    """Turn screen-pixel OCR positions into padded half-open rectangles only.

    Do not pass words or their content to any image encoder. Unreliable
    geometry disables the region candidate, never the privacy checks.
    """
    result = set()
    width, height = size
    try:
        for line in lines:
            for _, (x, y, w, h) in line:
                if (not all(map(isfinite, (x, y, w, h))) or w <= 0 or h <= 0
                        or x < -1 or x + w > width + 1 or y < -1 or y + h > height + 1):
                    return None
                # Round outwards plus a one-pixel guard for antialiasing.
                # Large margins let false positives in photos dominate the
                # lossless stream. Never trim the actual OCR rectangle.
                pad = 1
                result.add((max(0, floor(x) - pad), max(0, floor(y) - pad),
                            min(width, ceil(x + w) + pad), min(height, ceil(y + h) + pad)))
                if len(result) > 8192:
                    return None
    except (TypeError, ValueError, OverflowError):
        return None
    return result


def _coverage(img, boxes, limit=None):
    """Native UI by default. Only high-color, non-flat tiles may use the background.

    OCR rectangles are applied last, including over photographs and video.
    Working at tile resolution keeps this inexpensive on large screens.
    """
    from PIL import ImageDraw, ImageFilter, ImageChops
    cols, rows = (img.width + 47) // 48, (img.height + 47) // 48
    small = img.resize((cols * 12, rows * 12), Image.Resampling.NEAREST)
    texture = Image.new("L", (cols, rows))

    for y in range(rows):
        for x in range(cols):
            colors = small.crop((x*12, y*12, x*12+12, y*12+12)).getcolors(144)
            common = max(c for c, _ in colors)
            if common <= 56 and len(colors) >= 28:
                texture.putpixel((x, y), 255)

    # Fill small holes inside photographs, including their smoother edges.
    # Protect word boxes after this dilation, even when they cross a tile.
    area = texture.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(5))
    if area.histogram()[255] < 0.04 * cols * rows:
        return None
    native = ImageChops.invert(area).resize(img.size, Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(native)
    # A photograph may touch the toolbar or a row of small-print captions.
    # Restore flat, full-width strips even if local OCR missed that language.
    # Require the same dominant color across the width, so a white sidebar
    # alone doesn't cause an adjacent photo to be kept losslessly.
    strips = img.resize((240, (img.height + 3) // 4), Image.Resampling.NEAREST)
    for y in range(strips.height):
        row = strips.crop((0, y, 240, y+1))
        colors = row.getcolors(121)
        if not colors:
            continue
        count, color = max(colors)
        if count >= 120:
            pixels = list(row.get_flattened_data() if hasattr(row, "get_flattened_data") else row.getdata())
            if all(color in pixels[x:x+20] for x in range(0, 240, 20)):
                draw.rectangle((0, y*img.height//strips.height, img.width-1,
                                (y+1)*img.height//strips.height-1), fill=255)
    for x0, y0, x1, y1 in boxes:
        draw.rectangle((x0, y0, x1-1, y1-1), fill=255)
    if native.histogram()[0] < 0.04 * img.width * img.height:
        return None
    if limit:
        # Noisy OCR on photos can yield thousands of incidental "words".
        # If protected photo pixels alone would need to compress below half
        # a byte per pixel, skip the costly trial and keep the native file.
        overlap = ImageChops.multiply(texture, native.resize(texture.size, Image.Resampling.BOX))
        covered = sum(k * n for k, n in enumerate(overlap.histogram()))
        if covered * img.width * img.height > 2 * limit * 255 * cols * rows:
            return None
    return native


def _mixed(img, native, limit, motion):
    """One exact foreground and one photographic background. Never resize the foreground."""
    from . import regions
    from PIL import ImageFilter, ImageChops
    # Eliminate transparent RGB explicitly, including on platforms whose
    # lossless WebP encoders preserve hidden color.
    front = Image.new("RGBA", img.size)
    front.paste(img, mask=native)
    # The RGB under transparent pixels is already zero. Keep it instead
    # of letting the encoder synthesize and compress replacement colors.
    fg = _optional(front, "WEBP", lossless=True, method=4, quality=90, exact=True)
    del front
    if not fg or len(fg) >= limit:
        return None
    # Omit the covered areas from the background bitstream. Leave overlap
    # for the resampling filter to prevent outlines at the layer boundaries.
    scale = min(1.0, 1920 / max(img.size), 1080 / min(img.size))
    size = tuple(max(1, round(n * scale)) for n in img.size)
    base = img.resize(size, Image.Resampling.BILINEAR)
    inner = native.resize(((img.width + 7)//8, (img.height + 7)//8), Image.Resampling.BOX)
    inner = inner.point(lambda p: 255 if p == 255 else 0).filter(ImageFilter.MinFilter(3))
    base.paste((255, 255, 255), mask=inner.resize(size, Image.Resampling.NEAREST), box=(0, 0, *size))
    bg = _optional(base, "AVIF", quality=36 if motion else 40, subsampling="4:2:0",
                   codec="aom", speed=8, max_threads=1, icc_profile=None)
    if not bg:
        return None
    data = regions.pack(fg, bg)
    if len(data) > limit:
        return None
    # Verify the *combined* picture on this machine. All protected RGB
    # samples, including those touching a tile boundary, must match exactly.
    with regions.decode(data) as result:
        diff = ImageChops.difference(img, result)
        diff.paste((0, 0, 0), box=(0, 0, *img.size), mask=ImageChops.invert(native))
        if diff.getbbox() is not None:
            return None
    return data


def encode(img: Image.Image, *, fast: bool = False, boxes=None, motion=False) -> tuple[str, bytes]:
    """Protect approved text geometry, including when mixed with a video.

    Omitting geometry disables mixed layers. A fully lossless layout
    needs no text positions. Empty boxes permit visual detection alone.
    A failed trial retains the checked original-size file.
    """
    if (fast and boxes is not None and img.mode == "RGB" and
            0 < img.width * img.height <= 12_000_000 and
            img.resize((160, 90), Image.Resampling.NEAREST).getcolors(600) is not None):
        # Bound work on battery. The fast lossless preset still keeps tiny
        # UI strokes and often costs much less than full-size 4:4:4 JPEG.
        exact = _optional(img, "WEBP", lossless=True, method=1, quality=60)
        if exact is not None and len(exact) <= img.width * img.height * EXACT_LIMIT:
            return ".webp", exact
    if (not fast and not motion and img.mode == "RGB"
            and 0 < img.width * img.height <= 12_000_000 and _flat(img)):
        # A lossless encode is most of what a picture costs. Packed text rows are the
        # smaller layout on nearly every settled UI frame, so try them first, and
        # don't spend a second encode on the other one.
        from . import bands
        packed = bands.encode(img)
        if packed and len(packed) <= img.width * img.height * EXACT_LIMIT:
            return ".dmr", packed
    original = _standard(img, fast=fast)
    ext, payload = original
    if (fast or boxes is None or ext != ".avif" or len(payload) < 32_000
            or img.width * img.height > 12_000_000 or max(img.size) > 16383):
        return original
    try:
        limit = len(payload) * 4 // 5
        native = _coverage(img, boxes, limit)
        if native is None:
            return original
        mixed = _mixed(img, native, limit, motion)
        if mixed:
            return ".dmr", mixed
    except (ValueError, OSError, ImportError, RuntimeError, KeyError, MemoryError):
        pass
    return original
