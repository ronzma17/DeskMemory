"""Normalize text so OCR output and search queries look the same.

OCR adds or drops spaces unpredictably ("铁 + 玻璃" vs "铁+玻璃", "海 运"),
mixes full-width and half-width characters ("：" vs ":", "５％" vs "5%"),
and screens mix Traditional and Simplified Chinese ("國際物流" vs "国际物流").
We run the SAME function on stored text and on the user's query, so both
sides end up in the same shape and substring search works.
"""
from __future__ import annotations

import re
import unicodedata

from opencc import OpenCC

# Traditional -> Simplified. Loaded once: building the converter reads its
# dictionaries from disk, which is slow; converting text afterwards is fast.
_T2S = OpenCC("t2s")


def _can_change(converter: OpenCC) -> frozenset[str]:
    """Characters without which the converter returns its input: the ones it lists on their
    own, plus the start of the few phrases without any (such as 沈船 -> 沉船). Most screens are
    Simplified already and never need to go through the converter, which is slow."""
    words = {k: v for _, _, entries in converter.dict_cache.values() for k, v in entries.items()}
    alone = {k for k in words if len(k) == 1}
    return frozenset(alone | {k[0] for k, v in words.items() if k != v and alone.isdisjoint(k)})


_TRADITIONAL = _can_change(_T2S)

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
    # 1b) Traditional -> Simplified: "國際物流" -> "国际物流". Search for either, find both.
    # OpenCC's t2s rules have no ASCII substitutions and the converter
    # splits at whitespace. Skip every line it can't change even on a mixed-
    # language screen, preserving all separators. No OCR text is cached.
    if not text.isascii():
        text = "\n".join(line if _TRADITIONAL.isdisjoint(line) else _T2S.convert(line)
                         for line in text.split("\n"))
    # 2) No spaces around punctuation: "铁 + 玻璃" -> "铁+玻璃", "562 - 951" -> "562-951".
    text = _SPACE_AROUND_PUNCT.sub(r"\1", text)
    # 3) No spaces next to Chinese: "海 运 提 单" -> "海运提单".
    text = _SPACE_NEXT_TO_CJK.sub("", text)
    # 4) Collapse leftover runs of spaces (English keeps single spaces: "Wood bed").
    return _MULTI_SPACE.sub(" ", text)
