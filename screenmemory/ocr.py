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
        # One line of screen text per line of output (result.text joins with spaces).
        return clean_text("\n".join(line.text for line in result.lines))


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
        return asyncio.run(self._recognize_all(img))

    async def _recognize_all(self, img: Image.Image) -> str:
        # Encode ONCE and share the bytes (previously each engine encoded its own copy).
        img = min(self.engines, key=lambda e: e.max_dim).fit(img)
        data = encode_for_ocr(img)
        # gather() starts all engines at once; Windows runs them on its own
        # thread pool, so total time is close to the SLOWEST engine, not the sum.
        texts = await asyncio.gather(*(e.recognize_bytes_async(data) for e in self.engines))
        return "\n".join(texts)
