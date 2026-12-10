"""Text recognition with the OCR engine built into Windows (Windows.Media.Ocr).

The winrt imports are inside functions so this module can still be imported
(and `clean_text` tested) on machines that are not Windows.
"""
from __future__ import annotations

import asyncio
import io

from PIL import Image

from .textnorm import normalize

# Kept as a name so older code/tests still work; see textnorm.py for the rules.
clean_text = normalize


class WindowsOcr:
    def __init__(self, language: str = "zh-Hans-CN") -> None:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        engine = None
        if language and OcrEngine.is_language_supported(Language(language)):
            engine = OcrEngine.try_create_from_language(Language(language))
        if engine is None:
            engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise RuntimeError(
                "No Windows OCR language installed. "
                "See README: Add-WindowsCapability -Online -Name 'Language.OCR~~~zh-CN~0.0.1.0'"
            )
        self.engine = engine
        self.language = engine.recognizer_language.language_tag
        self.max_dim = OcrEngine.max_image_dimension

    def recognize(self, img: Image.Image) -> str:
        return asyncio.run(self.recognize_async(img))

    def fit(self, img: Image.Image) -> Image.Image:
        """Windows OCR refuses images bigger than max_dim on either side."""
        if max(img.size) > self.max_dim:
            img = img.copy()
            img.thumbnail((self.max_dim, self.max_dim))
        return img

    async def recognize_async(self, img: Image.Image) -> str:
        return await self.recognize_bytes_async(encode_for_ocr(self.fit(img)))

    async def recognize_bytes_async(self, data: bytes) -> str:
        return (await self.read_bytes_async(data))[0]

    async def read_bytes_async(self, data: bytes) -> tuple[str, list]:
        """Text AND where each word is: (text, [[(word, (x, y, w, h)), ...] per line])."""
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        try:
            writer.write_bytes(data)
        except TypeError:  # some pywinrt versions want a list of ints
            writer.write_bytes(list(data))
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)

        decoder = await BitmapDecoder.create_async(stream)
        bitmap = await decoder.get_software_bitmap_async()
        result = await self.engine.recognize_async(bitmap)
        lines = [[(w.text, (w.bounding_rect.x, w.bounding_rect.y,
                            w.bounding_rect.width, w.bounding_rect.height))
                  for w in line.words] for line in result.lines]
        # One line of screen text per line of output (result.text joins with spaces).
        return clean_text("\n".join(line.text for line in result.lines)), lines


def encode_for_ocr(img: Image.Image) -> bytes:
    """Image -> bytes Windows can decode.

    BMP, not PNG: PNG spends CPU compressing (~0.1-0.3 s for a 1080p screen),
    which is wasted because Windows decompresses it again a moment later.
    BMP is just the raw pixels with a small header, so it's almost free.
    """
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


class MultiOcr:
    """Run several OCR engines on the same image and join their text.

    Each engine is good at a different script (English engine for Latin
    letters and IDs, Chinese engine for Chinese), so indexing both means a
    search can match whichever engine read that word correctly.
    """

    def __init__(self, languages: tuple[str, ...] = ("en-US", "zh-Hans-CN", "zh-Hant-TW")) -> None:
        self.engines: list[WindowsOcr] = []
        for lang in languages:
            engine = WindowsOcr(lang)
            # If a language pack is missing, WindowsOcr falls back to the
            # profile language; don't run the same engine twice.
            if engine.language not in [e.language for e in self.engines]:
                self.engines.append(engine)
        self.languages = [e.language for e in self.engines]

    def recognize(self, img: Image.Image) -> str:
        return self.recognize_full(img)[0]

    def recognize_full(self, img: Image.Image) -> tuple[str, list]:
        """(all engines' text, all engines' words with positions in `img` pixels)."""
        return asyncio.run(self._recognize_all(img))

    def best_words(self, img: Image.Image) -> list:
        """12-10: words with positions from ONE engine (the one that read the most), for
        selecting text in a screenshot: [[(word, (x, y, w, h)), ...] per line], in `img` pixels."""
        return asyncio.run(self._best(img))

    async def _best(self, img: Image.Image) -> list:
        fitted = min(self.engines, key=lambda e: e.max_dim).fit(img)
        scale = img.width / fitted.width
        data = encode_for_ocr(fitted)
        results = await asyncio.gather(*(e.read_bytes_async(data) for e in self.engines))
        best = max(results, key=lambda r: len("".join(r[0].split())), default=("", []))
        return [[(t, (x * scale, y * scale, w * scale, h * scale)) for t, (x, y, w, h) in line] for line in best[1]]

    async def _recognize_all(self, img: Image.Image) -> tuple[str, list]:
        # Encode ONCE and share the bytes (previously each engine encoded its own copy).
        fitted = min(self.engines, key=lambda e: e.max_dim).fit(img)
        scale = img.width / fitted.width  # if we had to shrink it, positions scale back
        data = encode_for_ocr(fitted)
        # gather() starts all engines at once; Windows runs them on its own
        # thread pool, so total time is close to the SLOWEST engine, not the sum.
        results = await asyncio.gather(*(e.read_bytes_async(data) for e in self.engines))
        text = "\n".join(r[0] for r in results)
        lines = [[(t, (x * scale, y * scale, w * scale, h * scale)) for t, (x, y, w, h) in line]
                 for r in results for line in r[1]]
        return text, lines
