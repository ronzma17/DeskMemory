"""Normalize text so OCR output and search queries look the same.

OCR adds or drops spaces unpredictably ("铁 + 玻璃" vs "铁+玻璃", "海 运"),
and mixes full-width and half-width characters ("：" vs ":", "５％" vs "5%").
We run the SAME function on stored text and on the user's query, so both
sides end up in the same shape and substring search works.
"""
from __future__ import annotations

import re
import unicodedata

# CJK characters and CJK punctuation.
_CJK = r"⺀-鿿　-〿豈-﫿"
# ASCII punctuation (after NFKC, full-width ones like ：％（ become these).
_PUNCT = re.escape("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")

_SPACE_AROUND_PUNCT = re.compile(rf"[ \t]*([{_PUNCT}])[ \t]*")
_SPACE_NEXT_TO_CJK = re.compile(rf"(?<=[{_CJK}])[ \t]+|[ \t]+(?=[{_CJK}])")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")


def normalize(text: str) -> str:
    # 1) Full-width -> half-width: "：" -> ":", "５" -> "5", "（" -> "(".
    text = unicodedata.normalize("NFKC", text)
    # 2) No spaces around punctuation: "铁 + 玻璃" -> "铁+玻璃", "562 - 951" -> "562-951".
    text = _SPACE_AROUND_PUNCT.sub(r"\1", text)
    # 3) No spaces next to Chinese: "海 运 提 单" -> "海运提单".
    text = _SPACE_NEXT_TO_CJK.sub("", text)
    # 4) Collapse leftover runs of spaces (English keeps single spaces: "Wood bed").
    return _MULTI_SPACE.sub(" ", text)
