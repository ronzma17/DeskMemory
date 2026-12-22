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
