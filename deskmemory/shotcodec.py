"""Encode approved, already masked RGB screenshots without writing plaintext."""
from __future__ import annotations

from functools import cache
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


# The short side of a kept screenshot in the long run: 83% of a full HD screen, 63% of a 1440p one.
READABLE = 900


def readable(img: Image.Image) -> bytes | None:
    """A smaller copy for the years after the first week. Text can still be read, small grey print
    included (at quality 30 it couldn't), and photos are a little softer. About 40 KB, where the
    original takes 75 to 170 KB. None: this installation can't make one."""
    scale = min(1, READABLE / min(img.size))
    if scale < 1:
        img = img.resize(tuple(max(1, round(n * scale)) for n in img.size), Image.Resampling.LANCZOS)
    return _optional(img, "AVIF", quality=36, subsampling="4:4:4", codec="aom", speed=7, max_threads=1,
                     autotiling=False, icc_profile=None)


# Bytes per screen pixel. Lossless pictures larger than this are worth a lossy trial.
EXACT_LIMIT = 0.15
# With a text layer up to this size, a layered picture was at least 19% smaller than the
# native-size AVIF on every test screen, so don't encode that one just to compare.
SMALL_TEXT_LAYER = 0.03


def _flat(img: Image.Image) -> bool:
    """Flat UI, where lossless compresses well: few colors in a coarse sample."""
    return img.resize((160, 90), Image.Resampling.NEAREST).getcolors(1100) is not None


def _standard(img: Image.Image, *, fast: bool = False, exact=None) -> tuple[str, bytes]:
    """Return a filename extension and a complete, independently readable image.

    Keep every pixel for flat UI where lossless WebP compresses well. When
    detail is expensive, preserve native dimensions and full chroma resolution.
    exact: the (extension, data) of a lossless copy the caller already has.
    """
    if img.mode != "RGB" or not img.width or not img.height:
        raise ValueError("Expected a non-empty RGB screenshot")
    pixels = img.width * img.height
    # Bound the extra work on unusually large combined desktops or a busy PC.
    if not fast and pixels <= 40_000_000:
        if exact is None and _flat(img):
            # In lossless mode, quality controls effort, not fidelity.
            data = _optional(img, "WEBP", lossless=True, method=4, quality=90)
            exact = data and (".webp", data)
        if exact and len(exact[1]) <= pixels * EXACT_LIMIT:
            return exact
        other = _optional(img, "AVIF", quality=58, subsampling="4:4:4",
                          codec="aom", speed=8, max_threads=1, icc_profile=None)
        # Only sacrifice an available lossless copy for substantial savings.
        if exact and (other is None or len(other) >= len(exact[1]) * 0.80):
            return exact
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


def _flat_row(row):
    """240 samples of one row: mostly one color, all the way across."""
    colors = row.getcolors(121)
    if not colors:
        return False
    count, color = max(colors)
    if count < 120:
        return False
    pixels = list(row.get_flattened_data() if hasattr(row, "get_flattened_data") else row.getdata())
    return all(color in pixels[x:x+20] for x in range(0, 240, 20))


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
    flat = [_flat_row(strips.crop((0, y, 240, y+1))) for y in range(strips.height)]
    for y in range(strips.height):
        near = flat[max(0, y-1):y+2]
        top, bottom = y*img.height//strips.height, (y+1)*img.height//strips.height
        if all(near):
            draw.rectangle((0, top, img.width-1, bottom-1), fill=255)
        elif any(near):
            # Where a strip meets a photo, go row by row. One row of noise in the lossless
            # layer would make it several times slower to encode.
            for n in range(top, bottom):
                if _flat_row(img.crop((0, n, img.width, n+1)).resize((240, 1), Image.Resampling.NEAREST)):
                    draw.line((0, n, img.width-1, n), fill=255)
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


def _expected(layer):
    """About how many bytes a lossless layer will take, from eight slices of it."""
    if layer.height < 512:
        return 0
    slices = Image.new(layer.mode, (layer.width, 256))
    for i in range(8):
        y = (2*i + 1) * layer.height // 16 - 16
        slices.paste(layer.crop((0, y, layer.width, y + 32)), (0, 32*i))
    data = _optional(slices, "WEBP", lossless=True, method=1, quality=60, exact=True)
    return len(data or b"") * layer.height // 256


def _mixed(img, native, limit, motion, small=0):
    """One exact foreground and one photographic background. Never resize the foreground.

    limit(): the most bytes worth saving. Finding out takes another encode, so it
    is not asked when the foreground takes no more than `small` bytes.
    """
    from . import regions
    from PIL import ImageFilter, ImageChops
    # Eliminate transparent RGB explicitly, including on platforms whose
    # lossless WebP encoders preserve hidden color.
    front = Image.new("RGBA", img.size)
    front.paste(img, mask=native)
    if small and (expected := _expected(front)) > 1.5 * small and expected > 1.2 * limit():
        return None  # A gradient or a photo without texture. Seconds of work on a 4K screen.
    # The RGB under transparent pixels is already zero. Keep it instead
    # of letting the encoder synthesize and compress replacement colors.
    fg = _optional(front, "WEBP", lossless=True, method=4, quality=90, exact=True)
    del front
    if not fg:
        return None
    most = None if len(fg) <= small else limit()
    if most is not None and len(fg) >= most:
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
    if most is not None and len(data) > most:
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
    pixels = img.width * img.height
    usable = img.mode == "RGB" and 0 < pixels <= 12_000_000
    if (fast and boxes is not None and usable and
            img.resize((160, 90), Image.Resampling.NEAREST).getcolors(600) is not None):
        # Bound work on battery. The fast lossless preset still keeps tiny
        # UI strokes and often costs much less than full-size 4:4:4 JPEG.
        exact = _optional(img, "WEBP", lossless=True, method=1, quality=60)
        if exact is not None and len(exact) <= pixels * EXACT_LIMIT:
            return ".webp", exact
    flat = usable and not fast and _flat(img)
    exact = None
    if flat and not motion:
        # A lossless encode is most of what a picture costs. Packed text rows are the
        # smaller layout on nearly every settled UI frame, so try them first, and
        # don't spend a second encode on the other one.
        from . import bands
        packed = bands.encode(img)
        exact = packed and (".dmr", packed)
        if exact and len(packed) <= pixels * EXACT_LIMIT:
            return exact

    @cache
    def original():
        return _standard(img, fast=fast, exact=exact)

    def limit():
        ext, payload = original()
        return len(payload) * 4 // 5 if ext == ".avif" and len(payload) >= 32_000 else 0

    if (fast or boxes is None or not usable or max(img.size) > 16383
            or (flat and not exact and original()[0] != ".avif")):
        return original()
    try:
        small = int(pixels * SMALL_TEXT_LAYER)
        native = _coverage(img, boxes, small)
        if native is None and limit():
            # No photo at all, or a lot of text over one. The second may still pay off.
            native = _coverage(img, boxes, limit())
        mixed = native and _mixed(img, native, limit, motion, small)
        if mixed:
            return ".dmr", mixed
    except (ValueError, OSError, ImportError, RuntimeError, KeyError, MemoryError):
        pass
    return original()
