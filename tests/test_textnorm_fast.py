"""The converter is skipped only for text it would return unchanged."""
import random

from deskmemory import textnorm
from deskmemory.textnorm import _T2S, _TRADITIONAL, normalize

ENTRIES = {k: v for _, _, words in _T2S.dict_cache.values() for k, v in words.items()}


def test_every_dictionary_entry_that_changes_text_is_noticed():
    assert len(ENTRIES) > 4000
    missed = [k for k, v in ENTRIES.items() if k != v and _TRADITIONAL.isdisjoint(k)]
    assert missed == []
    assert normalize("沈船") == "沉船" and normalize("沈阳") == _T2S.convert("沈阳")


def test_random_mixed_text_is_the_same_with_and_without_the_shortcut(monkeypatch):
    r = random.Random(8)
    keys = list(ENTRIES)
    parts = ["发票", "客户 ", "invoice ", "５％", "　", "，", "-", "Ab1", "ひらがな", "서울", "\n", "é"]
    texts = ["".join(r.choice(keys) if r.random() < .3 else r.choice(parts) if r.random() < .6 else chr(r.randrange(0x2E80, 0x9FFF))
                     for _ in range(r.randint(1, 12))) for _ in range(4000)]
    quick = [normalize(t) for t in texts]

    class OnlyAscii:
        isdisjoint = staticmethod(str.isascii)
    monkeypatch.setattr(textnorm, "_TRADITIONAL", OnlyAscii)
    assert [normalize(t) for t in texts] == quick


def test_simplified_screens_never_reach_the_converter(monkeypatch):
    class Never:
        def convert(self, text):
            raise AssertionError(text)
    monkeypatch.setattr(textnorm, "_T2S", Never())
    assert normalize("海 运 提 单\n发票 金额：１００ 元\nplain") == "海运提单\n发票金额:100元\nplain"


def test_characters_read_in_two_halves_are_put_together():
    """12-21, small text on real Windows: 你 came back as 亻尔 171 times on 99 drawn pages."""
    for read, right in {"亻尔好": "你好", "需 要 我 帮 亻 尔": "需要我帮你", "氵肖息": "消息", "下冫欠约": "下次约", "阝可杰": "阿杰", "告讠斤亻尔": "告诉你",
                        "扌巴报亻介发给亻尔": "把报价发给你", "氵工主任": "江主任", "亻牛 PO-77 已发": "件PO-77已发"}.items():
        assert normalize(read) == right
    assert normalize("亻") == "亻" and normalize("亻龘") == "亻龘" and normalize("你好,消息,PO-77") == "你好,消息,PO-77"
    for left, pairs in textnorm._HALVES.items():
        assert len(pairs) % 2 == 0 and len(set(pairs[::2])) == len(pairs) // 2, left             # no right half twice
        assert _T2S.convert(pairs[1::2]) == pairs[1::2]


def test_halves_that_only_stand_on_the_right():
    """12-22, large letters too: 外 came back as 夕卜 in 15 of 24 places at 200%, 津 as 氵聿 in 18 of 20 at 125%."""
    for read, right in {"窗 夕卜 下起了小雨": "窗外下起了小雨", "天氵聿 港": "天津港", "由阝件已发": "邮件已发", "由阝东说": "由陈说", "交阝区": "郊区", "另刂忘了": "别忘了",
                        "禾刂润": "利润", "娄攵据": "数据", "禾火天": "秋天", "女丿和丿子在四丿": "女儿和儿子在四川", "门囗的快递": "门口的快递",
                        "青松贸易有限/乙司": "青松贸易有限公司", "丿玉": "丿玉"}.items():
        assert normalize(read) == right, read
    same = "除夕晚上,占卜,公斤,弓箭,禾苗,甲/乙双方,1/2,亲自"
    assert normalize(same) == same
    for right, pairs in textnorm._ENDS.items():
        assert len(pairs) % 2 == 0 and len(set(pairs[::2])) == len(pairs) // 2, right
        assert _T2S.convert(pairs[1::2]) == pairs[1::2]
