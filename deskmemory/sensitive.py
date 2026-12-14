"""Private things that must never end up in an AI summary or weekly report (12-14).

A weekly report gets copied to a boss; a daily summary gets read with someone looking
over your shoulder. So windows that look like adult sites, dating apps or gore are kept
OUT of everything the diary sends to the AI, and out of the lists on Today and Week:
their time still counts, folded into "other". Search and your own screenshots are
untouched: that's your memory, on your PC.

A simple local word list, on purpose: it costs nothing, works offline and never sends
the title anywhere to be judged. It errs on the side of hiding (a false hit only means
one window is left out of a summary).
"""
from __future__ import annotations

import re

# Matched against "program + window title", case-insensitive.
# Latin words: as whole words (so "Essex" is not "sex"); site names may be glued to .com.
_WORDS = [
    # adult
    "porn", "porno", "pornhub", "xvideos", "xnxx", "xhamster", "redtube", "youporn", "spankbang",
    "onlyfans", "fansly", "chaturbate", "stripchat", "bongacams", "livejasmin", "camsoda",
    "brazzers", "nhentai", "hentai", "e-hentai", "rule34", "motherless", "eporner", "tnaflix",
    "javbus", "javlibrary", "missav", "jable", "91porn", "xxx", "nsfw", "erotic", "erotica",
    "nude", "nudes", "sex", "sexy", "milf", "camgirl", "escort", "escorts",
    # dating
    "tinder", "bumble", "grindr", "hinge", "okcupid", "ashley madison", "ashleymadison", "feeld",
    # gore / violence
    "bestgore", "theync", "goregrish", "liveleak", "gore",
]
# CJK words: no word boundaries in Chinese, matched as substrings.
_CJK = ["色情", "成人视频", "成人影片", "成人網站", "成人网站", "黄片", "黃片", "无码", "無碼", "情色",
        "裸聊", "约炮", "約炮", "里番", "裏番", "av女优", "av女優", "探探", "陌陌", "血腥", "斩首", "斬首"]

_LATIN = re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w) for w in sorted(_WORDS, key=len, reverse=True))
                    + r")(?![a-z0-9])", re.I)


def is_private(app: str, title: str) -> bool:
    """Does this window look like something that must stay out of summaries and reports?"""
    text = f"{app or ''} {title or ''}"
    if not text.strip():
        return False
    if _LATIN.search(text.replace(".com", " ").replace(".tv", " ").replace(".net", " ")):
        return True
    low = text.lower()
    return any(w.lower() in low for w in _CJK)
