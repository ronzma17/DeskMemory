"""Text recognition with the OCR engine built into Windows (Windows.Media.Ocr).

The winrt imports are inside functions so this module can still be imported
(and `clean_text` tested) on machines that are not Windows.
"""
from __future__ import annotations

import asyncio
import io
import re

from PIL import Image

# Windows OCR returns Chinese with a space between every character
# ("海 运 提 单"). Remove whitespace that sits between two CJK characters.
_CJK = r"　-〿一-鿿＀-￯"
_CJK_GAP = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])")


def clean_text(text: str) -> str:
    return _CJK_GAP.sub("", text)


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
        # Windows OCR refuses images bigger than max_dim on either side.
        if max(img.size) > self.max_dim:
            img = img.copy()
            img.thumbnail((self.max_dim, self.max_dim))
        return asyncio.run(self._recognize(img))

    async def _recognize(self, img: Image.Image) -> str:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

        # Hand the image to Windows as PNG bytes in an in-memory stream.
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()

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
