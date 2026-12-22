"""12-10: text recognition runs only the languages that are actually on the user's screen."""
from deskmemory.ocr import TRAD_ONLY, LangPlan, MultiOcr, lang_kind

ALL = ["en-US", "zh-Hans-CN", "zh-Hant-TW"]


class Clock:
    t = 1_800_000_000.0

    def __call__(self):
        return self.t


def plan(seen=None, clock=None, save=None):
    return LangPlan(ALL, seen, save=save, clock=clock or Clock())


def warm(p, n=LangPlan.WARMUP):
    for _ in range(n):
        p.pick("Book1 - Excel")
        p.learn({"en-US": "Revenue 2026", "zh-Hans-CN": "Revenue", "zh-Hant-TW": "Revenue"})


def test_the_traditional_list_has_no_simplified_characters():
    for ch in TRAD_ONLY:
        try:
            ch.encode("gb2312")
            raise AssertionError(f"{ch} is also Simplified")
        except UnicodeEncodeError:
            pass
    assert len(TRAD_ONLY) > 100


def test_english_only_user_runs_english_only_after_warming_up():
    p = plan()
    warm(p)
    runs, saved = p.runs, p.saved
    picks = [p.pick("Book1 - Excel") for _ in range(20)]
    assert sum(x == ["en-US"] for x in picks) == 18        # all three on the 10th-ish spot checks only
    assert sum(x == ALL for x in picks) == 2
    assert p.saved - saved == 36 and p.runs - runs == 24          # 60 passes became 24


def test_chinese_on_screen_brings_simplified_back_at_once():
    p = plan()
    warm(p)
    while p.pick("x") != ALL:                               # the next spot check
        pass
    p.learn({"en-US": "ji", "zh-Hans-CN": "今天的会议记录", "zh-Hant-TW": "今天的会议记录"})
    assert p.pick("x") == ["en-US", "zh-Hans-CN"]           # simplified stays; no traditional-only seen yet
    p.learn({"zh-Hant-TW": "們這說來時會"})
    assert p.pick("x") == ALL


def test_a_chinese_window_title_gets_chinese_even_before_it_was_seen():
    p = plan()
    warm(p)
    for _ in range(3):
        p.pick("x")
    assert p.pick("微信") == ["en-US", "zh-Hans-CN"]
    assert p.pick("臺灣新聞 - Chrome") == ALL


def test_switching_apps_checks_every_language():
    p = plan()
    warm(p)
    p.pick("x"); p.pick("x")
    p.switch()
    assert p.pick("x") == ALL and p.pick("x") == ["en-US"]


def test_it_forgets_a_language_not_seen_for_3_days_and_remembers_across_restarts():
    c = Clock()
    saved = {}
    p = plan(clock=c, save=saved.update)
    p.pick("x")
    p.learn({"zh-Hans-CN": "今天的会议记录"})
    assert "hans" in saved
    q = plan(seen=dict(saved), clock=c)                     # the app started again
    q.pick("x")
    assert q.pick("x") == ["en-US", "zh-Hans-CN"]           # no warm-up: it already knows
    c.t += 3 * 86400 + 1
    q.pick("x")
    assert q.pick("x") == ["en-US"]


def test_kinds_of_language_tags():
    assert [lang_kind(t) for t in ("en-US", "zh-Hans-CN", "zh-CN", "zh-Hant-TW", "zh-HK", "ja")] == \
        ["other", "hans", "hans", "hant", "hant", "other"]


def test_only_the_picked_engines_run():
    import asyncio

    class E:
        max_dim = 5000

        def __init__(self, lang):
            self.language, self.ran = lang, 0

        def fit(self, img):
            return img

        async def read_bytes_async(self, data):
            self.ran += 1
            return self.language, [[("w", (0, 0, 1, 1))]]
    from PIL import Image
    m = MultiOcr.__new__(MultiOcr)
    m.engines = [E(lg) for lg in ALL]
    m.languages = ALL
    text, lines = m.recognize_full(Image.new("RGB", (4, 4)), ["en-US"])
    assert [e.ran for e in m.engines] == [1, 0, 0] and text == "en-US" and m.last_by_lang == {"en-US": "en-US"}
    m.recognize_full(Image.new("RGB", (4, 4)))
    assert [e.ran for e in m.engines] == [2, 1, 1]
    # One engine's lines, each line once: English unless another one saw a good deal of Chinese.
    assert m.last_lines == [[("w", (0, 0, 1, 1))]] and len(lines) == 1

    class C(E):
        async def read_bytes_async(self, data):
            return "合同改好了吗下午要签", [[("合同", (1, 2, 3, 4))]]
    m.engines[1] = C("zh-Hans-CN")
    assert len(m.recognize_full(Image.new("RGB", (4, 4)))[1]) == 3 and m.last_lines == [[("合同", (1, 2, 3, 4))]]


def test_a_short_chinese_name_is_not_read_as_english():
    """12-21, on a real PC: the English engine makes "ilJ" of 刘芳. More characters, but wrong."""
    from types import SimpleNamespace as NS

    from PIL import Image
    m = MultiOcr.__new__(MultiOcr)

    def reads(*texts):
        def engine(text):
            async def read(data):
                return text, [[(w, (0, 0, 9, 9)) for w in text.split()]] if text else []
            return NS(max_dim=2600, fit=lambda img: img, read_bytes_async=read)
        m.engines = [engine(t) for t in texts]
        return "".join(w for line in m.words_at_once(Image.new("RGB", (40, 20))) for w, _ in line)
    assert reads("ilJ", "刘 芳", "") == "刘芳" and reads("BJjj", "孙 丽") == "孙丽"
    assert reads("Dana Li", "Dana L i") == "DanaLi"
    assert reads("", "") == "" and reads("BL 774201", "") == "BL774201"


def test_places_are_where_the_words_are():
    """12-21: on a chat of two messages Windows saw a tilt of 6 degrees that wasn't there. The places it gave
    on the enlarged picture were 56 pixels beside the words. On a login page the black box over a password was beside it too."""
    from deskmemory.ocr import turned_back
    given = [[("柜", (1451, 1385, 38, 34)), ("行", (1696, 1412, 36, 33))], [("好", (152, 1530, 37, 33)), ("谢", (259, 1542, 36, 33))]]      # as Windows said
    turned = turned_back(given, -6.35, (1975, 2150))
    for line in turned:
        assert abs(line[0][1][1] - line[1][1][1]) < 3                      # level again
        assert [t for t, _ in line] in (["柜", "行"], ["好", "谢"])
    (x, y, w, h) = turned[0][0][1]
    assert abs(x - 1485) < 4 and abs(y - 1329) < 4 and (w, h) == (38, 34)    # where the bubble is in the picture
    assert turned_back(given, 0.0, (10, 10)) is given and turned_back(given, None, (10, 10)) is given
    assert turned_back([[("x", (0, 0, 40, 20))]], 3, (400, 300))[0][0][1][1] == 0            # never outside the picture
    # Turned there and back: the same.
    there = turned_back(given, 2.5, (1975, 2150))
    assert all(abs(p - q) < 1e-6 for a, b in zip(turned_back(there, -2.5, (1975, 2150)), given) for (_, c), (_, d) in zip(a, b) for p, q in zip(c, d))
