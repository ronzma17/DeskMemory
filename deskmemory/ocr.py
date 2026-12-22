"""Text recognition with the OCR engine built into Windows (Windows.Media.Ocr).

The winrt imports are inside functions so this module can still be imported
(and `clean_text` tested) on machines that are not Windows.
"""
from __future__ import annotations

import asyncio
import io
import math
import re
import sys
import threading

from PIL import Image

from . import textlines
from .redact import join_words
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
        # Chinese letters are too small for it on many screens: line by line and enlarged, see textlines.py.
        self.by_lines = lang_kind(self.language) != "other"
        self._busy = threading.Lock()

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
        # An engine refuses a second picture while it reads one. Imports and selecting text share theirs.
        while not self._busy.acquire(blocking=False):
            await asyncio.sleep(.005)
        try:
            result = await self.engine.recognize_async(bitmap)
        finally:
            self._busy.release()
        lines = [[(w.text, (w.bounding_rect.x, w.bounding_rect.y,
                            w.bounding_rect.width, w.bounding_rect.height))
                  for w in line.words] for line in result.lines]
        lines = turned_back(lines, result.text_angle, (bitmap.pixel_width, bitmap.pixel_height))
        # One line of screen text per line of output (result.text joins with spaces).
        return clean_text("\n".join(line.text for line in result.lines)), lines


    async def read_image_async(self, img: Image.Image) -> list:
        """The lines of words on a picture, with their places on it."""
        fitted = self.fit(img)
        k = img.width / fitted.width
        lines = (await self.read_bytes_async(encode_for_ocr(fitted)))[1]
        return lines if k == 1 else [[(t, tuple(v * k for v in place)) for t, place in line] for line in lines]


def turned_back(lines: list, degrees: float | None, size: tuple[int, int]) -> list:
    """Where the words are in the picture. Windows levels a tilted picture before it reads, turning it
    around its middle, and gives the places on the levelled one. Nearly empty screens (a login page, a
    chat of two words) look tilted to it by some degrees when they aren't: the places were up to 33
    pixels off, and so was the black box over a password (12-21)."""
    if not degrees or abs(degrees) < .02:
        return lines
    a, cx, cy = math.radians(degrees), size[0] / 2, size[1] / 2
    cos, sin = math.cos(a), math.sin(a)

    def place(x, y, w, h):
        dx, dy = x + w / 2 - cx, y + h / 2 - cy
        left, top = cx + dx * cos - dy * sin - w / 2, cy + dx * sin + dy * cos - h / 2
        return max(0.0, min(left, size[0] - w)), max(0.0, min(top, size[1] - h)), w, h
    return [[(t, place(*box)) for t, box in line] for line in lines]


def encode_for_ocr(img: Image.Image) -> bytes:
    """Image -> bytes Windows can decode.

    BMP, not PNG: PNG spends CPU compressing (~0.1-0.3 s for a 1080p screen),
    which is wasted because Windows decompresses it again a moment later.
    BMP is just the raw pixels with a small header, so it's almost free.
    """
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


CJK = re.compile(r"[\u3400-\u9fff]")
# Common characters that exist only in Traditional writing: none of them is in GB2312, the
# Simplified character set (tests/test_ocr_langs.py checks).
TRAD_ONLY = set(
    "們個這說來時會對為與學國開關還點發電話經動見長問間實書東車門馬業現體頭讀寫買賣錢網頁檔"
    "視線過進種從無機當應該讓將兩嗎陽雲風義壓專術處區號單歷樂臺灣衛權產務師數據隊際華認識辦議"
    "記設計請謝總聽覺員層歡係觀邊遠連運選錯鐘銀醫驗雙難類顯響飛餘養館鳥龍廣場氣變間題傳們價"
    "條紅綠藍黃態檢測試練習歲顏護療藥購優訊聯絡資軟儲")


# The most common characters, without those that an icon can look like (口 一 日 回 中 十). A Chinese engine
# reads such characters into every English screen with a few icons on it: 16 in a chat, 95 in a spreadsheet.
COMMON = set(
    "的是不了在人有我他这个们来大为和国地到以说时要就出会可也你对生能而子那得于着自之年过发后作里用道行所然家种事成方多经么去法学如都同现当没"
    "动面起看定天分还进好小部其些主样理心本前开但因只从想实者意无力它与长把机民第公此使情明性知全又关点正业外将两高间由问很最重并物手应向头文"
    "体政美相见被利什等产或新制身果加西月话合特代内信表化老给世位次度任常先海通教原东声提及比员解水名真论处走义各入几认条平系气题活更别打女变"
    "神总何电数安少报才结反受太量再感建务做接必场件计管期市直资命金指许统区保至形社便空决治展科司基眼书非则听白却界达光放强即像难且权思完设式"
    "色路记南品住告类求据程北边该交规万取格望觉术领共确传师观清今切院让识候带导运请谢吗您号单货价客户付款收订议录")


def chinese_in(text: str) -> int:
    """How many characters of real Chinese: common ones, in words where they are more than a third."""
    known = [(sum(ch in COMMON for ch in run), len(run)) for run in re.findall(r"[\u3400-\u9fff]{2,}", text)]
    return sum(n for n, all_ in known if 3 * n > all_)


def lang_kind(tag: str) -> str:
    t = tag.lower()
    if t.startswith(("zh-hant", "zh-tw", "zh-hk", "zh-mo")):
        return "hant"
    if t.startswith(("zh-hans", "zh-cn", "zh-sg", "zh")):
        return "hans"
    return "other"


class LangPlan:
    """12-10: which text-recognition languages to run on a new screenshot.

    Each language is a whole extra pass over the picture, and most people never see one of
    them (an English-only user paid three passes for one). So:
      * English (and any non-Chinese language) always runs: IDs, links, code;
      * Simplified Chinese only while Chinese was seen in the last KEEP days, Traditional only
        while Traditional-only characters were;
      * a window whose title has Chinese (Traditional) in it gets that language anyway;
      * all of them on the first WARMUP screenshots, every SPOT_EVERY-th one and the first
        one after switching apps, so a language that shows up again is back at once.
    seen: {"hans": ts, "hant": ts}, kept in the database (save(seen)) across restarts."""

    SPOT_EVERY = 10
    WARMUP = 30
    KEEP = 3 * 86400

    def __init__(self, languages, seen: dict | None = None, save=None, clock=None):
        import time
        self.languages = list(languages)
        self.seen = dict(seen or {})
        self.fresh = not seen
        self.save, self.clock = save, clock or time.time
        self.n = 0
        self.switched = False
        self.runs = self.saved = 0
        self._saved_at = 0.0
        self.auto = True              # Settings > Smooth: False = every language, every time

    def switch(self) -> None:
        self.switched = True

    def pick(self, title: str = "") -> list[str]:
        self.n += 1
        langs = self.languages
        every = (not self.auto or (self.fresh and self.n <= self.WARMUP) or self.n % self.SPOT_EVERY == 1
                 or self.switched)
        self.switched = False
        if not every:
            now = self.clock()
            want = {"other"}
            for kind in ("hans", "hant"):
                if now - float(self.seen.get(kind, 0)) < self.KEEP:
                    want.add(kind)
            if CJK.search(title or ""):
                want.add("hans")
            if any(ch in TRAD_ONLY for ch in title or ""):
                want.add("hant")
            langs = [lg for lg in langs if lang_kind(lg) in want] or langs[:1]
        self.runs += len(langs)
        self.saved += len(self.languages) - len(langs)
        return langs

    def learn(self, by_lang: dict) -> None:
        """What each language read on this screenshot."""
        now = self.clock()
        before = dict(self.seen)
        text = "\n".join(by_lang.values())
        if chinese_in(text) >= 4:
            self.seen["hans"] = now
        trad = "".join(t for lg, t in by_lang.items() if lang_kind(lg) == "hant")
        if len({ch for ch in trad if ch in TRAD_ONLY}) >= 3:
            self.seen["hant"] = now
        turned_on = any(k not in before or now - float(before[k]) >= self.KEEP for k in self.seen)
        if self.save and (turned_on or now - self._saved_at > 600):
            self._saved_at = now
            try:
                self.save(self.seen)
            except Exception:
                pass


class MultiOcr:
    """Run several OCR engines on the same image and join their text.

    Each engine is good at a different script (English engine for Latin
    letters and IDs, Chinese engine for Chinese), so indexing both means a
    search can match whichever engine read that word correctly.
    """

    def __init__(self, languages: tuple[str, ...] = ("en-US", "zh-Hans-CN", "zh-Hant-TW")) -> None:
        if sys.platform == "darwin":
            from .mac_native import VisionOcr
            self.engines = [VisionOcr()]
            self.languages = [self.engines[0].language]
            return
        self.engines: list[WindowsOcr] = []
        for lang in languages:
            engine = WindowsOcr(lang)
            # If a language pack is missing, WindowsOcr falls back to the
            # profile language; don't run the same engine twice.
            if engine.language not in [e.language for e in self.engines]:
                self.engines.append(engine)
        self.languages = [e.language for e in self.engines]

    def recognize(self, img: Image.Image) -> str:
        """The text of a picture somebody chose. That can be a photo of a page: then all engines also see it as it is."""
        text = self.recognize_full(img)[0]
        self.forget()
        lined = [e for e in self.engines if getattr(e, "by_lines", False)]
        if lined and textlines.is_photo(img):
            text = "\n".join([text, *(r[0] for r in asyncio.run(self._at_once(img, lined)))])
        return text

    def recognize_full(self, img: Image.Image, only: list[str] | None = None) -> tuple[str, list]:
        """(all engines' text, all engines' words with positions in `img` pixels).
        only (12-10): just these languages (LangPlan); self.last_by_lang = what each one read."""
        engines, results = asyncio.run(self._recognize_all(img, only))
        self.last_by_lang = {e.language: r[0] for e, r in zip(engines, results)}
        self.last_lines = self._one_of(results)
        return "\n".join(r[0] for r in results), [line for r in results for line in r[1]]

    @staticmethod
    def _one_of(results: list) -> list:
        """The reading of one engine, for whoever needs each line once: the one that saw the most
        Chinese on a Chinese screen (it reads English and numbers too), else the first."""
        han = [chinese_in(r[0]) for r in results]
        return results[han.index(max(han))][2] if max(han, default=0) >= 4 else results[0][2] if results else []

    def best_words(self, img: Image.Image) -> list:
        """12-10: words with positions from ONE engine, for selecting text in a screenshot:
        [[(word, (x, y, w, h)), ...] per line], in `img` pixels."""
        lines = self._one_of(asyncio.run(self._recognize_all(img))[1])
        self.forget()
        return lines

    def words_at_once(self, img: Image.Image, chinese: bool | None = None) -> list:
        """12-21: the same for a small picture made to be read (talks.py), as it is.
        chinese: known to be so (or not), then the other engines don't have to run."""
        engines = [e for e in self.engines if chinese is None or (lang_kind(e.language) != "other") == chinese] or self.engines
        results = asyncio.run(self._at_once(img, engines))
        size = lambda r: len("".join(r[0].split()))
        han = max(results, key=lambda r: len(CJK.findall(r[0])), default=("", [], []))
        n, most = len(CJK.findall(han[0])), max(map(size, results), default=0)
        # Chinese wins: the English engine makes "ilJ" of 刘芳, which is longer. Without Chinese the first engine
        # that read (nearly) everything: English comes first.
        return (han if n >= 6 or 2 * n > size(han) else next((r for r in results if size(r) >= .8 * most), ("", [], [])))[2]

    def forget(self, places: list | None = None) -> None:
        """What was read doesn't stay in memory: nothing of it, or not what stood at these places of the last screen."""
        for reader in self.__dict__.get("readers", {}).values():
            reader.forget(places)

    async def _recognize_all(self, img: Image.Image, only: list[str] | None = None) -> tuple[list, list]:
        """(the engines that ran, what each one read: (text, lines, lines without second readings))"""
        engines = [e for e in self.engines if only is None or e.language in only] or self.engines
        img = img if img.mode == "RGB" else img.convert("RGB")
        lined = [e for e in engines if getattr(e, "by_lines", False) and img.width * img.height <= 40_000_000]
        found = textlines.find(img) if lined else ([], [])
        if not any(found):                             # a blank screen, or a tiny picture
            lined = []
        at_once = [e for e in engines if e not in lined]
        cuts: dict = {}
        # gather() starts all engines at once; Windows runs them on its own
        # thread pool, so total time is close to the SLOWEST engine, not the sum.
        first, *rest = await asyncio.gather(self._at_once(img, at_once), *(self._by_lines(e, img, found, cuts) for e in lined))
        read = dict(zip(map(id, [*at_once, *lined]), [*first, *rest]))
        return engines, [read[id(e)] for e in engines]

    async def _at_once(self, img: Image.Image, engines: list) -> list:
        """The whole picture as it is, by each of these engines."""
        if not engines:
            return []
        # Encode ONCE and share the bytes (previously each engine encoded its own copy).
        fitted = min(engines, key=lambda e: e.max_dim).fit(img)
        scale = img.width / fitted.width  # if we had to shrink it, positions scale back
        data = encode_for_ocr(fitted)
        results = await asyncio.gather(*(e.read_bytes_async(data) for e in engines))
        lines = [[[(t, (x * scale, y * scale, w * scale, h * scale)) for t, (x, y, w, h) in line] for line in r[1]] for r in results]
        return [(r[0], found, found) for r, found in zip(results, lines)]

    async def _by_lines(self, engine, img: Image.Image, found, cuts: dict) -> tuple:
        """Line by line and enlarged (textlines.py). If that fails, the screen as it is, as it was until 12-22."""
        readers = self.__dict__.setdefault("readers", {})
        reader = readers.get(id(engine)) or readers.setdefault(id(engine), textlines.Reader(engine))
        try:
            best, other = await reader.read(img, found, cuts)
        except Exception as e:                         # noqa: BLE001 (a screen read less well is better than none)
            print(f"[ocr] line by line didn't work, read at once instead: {type(e).__name__}")
            return (await self._at_once(img, [engine]))[0]
        return clean_text("\n".join(join_words(line)[0] for line in best + other)), best + other, best
