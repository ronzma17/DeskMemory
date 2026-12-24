"""Which memories go along with a question: measured on made-up people (memory_cases.py)."""
import random

import memory_cases as cases
import pytest

from deskmemory import recall


def rows(person, cues=True):
    return [{"id": i, "text": m[1], "kind": m[0], "pinned": 0, "cues": m[2] if cues and len(m) > 2 else ""}
            for i, m in person["memories"].items()]


def measure(people, cues=True, others=()):
    """(share of the needed memories that were picked, unneeded ones per personal question, share of the
    questions about nobody that got none)"""
    needed = found = noise = personal = general = clean = 0
    for person in people:
        have = rows(person, cues) + list(others)
        for question, must, fine in person["questions"]:
            got = {r["id"] for r in recall.pick(question, have)} - person["style"]
            needed, found = needed + len(must), found + len(must & got)
            if must:
                personal, noise = personal + 1, noise + len(got - must - fine)
            else:
                general, clean = general + 1, clean + (not got - fine)
    return found / needed, noise / personal, clean / general


@pytest.mark.parametrize("group", ["DEV", "TEST", "NEW", "CUED"])
def test_the_needed_ones_are_picked_and_little_else(group):
    found, noise, clean = measure(getattr(cases, group).values())
    assert found >= .97 and noise <= 1.3 and clean >= .94, (found, noise, clean)


def test_the_words_an_ai_adds_help():
    people = list(cases.CUED.values())
    assert measure(people)[0] >= measure(people, cues=False)[0] + .15


def test_a_few_years_of_memories_do_not_bury_the_ones_that_matter():
    r = random.Random(3)
    say = ["2025 年 {} 月去{}玩过几天", "2024 年 {} 月和{}吃过饭", "2026 年 {} 月买过{}", "2025 年 {} 月帮{}改过一份合同"]
    what = ["苏州", "老吴", "台灯", "小冯", "厦门", "行李箱", "王姐", "保温杯"]
    old = [{"id": 1000 + i, "text": say[i % 4].format(r.randint(1, 12), r.choice(what)), "kind": "other", "pinned": 0}
           for i in range(2000)]
    assert measure([cases.LAN, cases.YUN], others=old)[0] >= .93


def one(i, text, **more):
    return {"id": i, "text": text, "kind": "me", "pinned": 0, "cues": "", **more}


def ids(question, have, **more):
    return [r["id"] for r in recall.pick(question, have, **more)]


def test_how_to_answer_and_pinned_ones_always_go_along():
    have = [one(1, "回答先说结论", kind="preference"), one(2, "住在杭州"), one(3, "在写一本小说", pinned=1),
            one(4, "Prefers short answers", kind="preference"), one(5, "护士长姓郑，换班要提前说", kind="person")]
    assert ids("法国的首都是哪里", have) == [1, 3, 4]


def test_someone_is_known_by_name_and_by_what_they_are():
    have = [one(1, "Wife is named Priya, birthday March 14"), one(2, "Priya works nights at the hospital"),
            one(3, "Has two kids, Mira (9) and Theo (6)"), one(4, "Theo loves dinosaurs"), one(5, "Mira plays violin")]
    assert set(ids("What can I give my wife?", have)) >= {1, 2}
    assert set(ids("Something fun for Theo on Sunday", have)) >= {4} and 5 not in ids("Something fun for Theo on Sunday", have)
    zh = [one(1, "女儿叫朵朵，上三年级"), one(2, "朵朵对牛奶过敏"), one(3, "老板姓高，喜欢看数据")]
    assert set(ids("给女儿带什么午饭", zh)) == {1, 2} and ids("高总明天要看什么", zh) == [3]


def test_everything_when_asked_what_it_knows():
    have = [one(i, f"fact number {i} about cooking") for i in range(40)]
    for question in ("What do you know about me?", "你都记得我什么", "你對我了解多少"):
        assert len(ids(question, have)) == 40
    long = [one(i, "x" * 280) for i in range(400)]
    assert sum(recall.tokens(r["text"]) for r in recall.pick("你都记得我什么", long)) <= recall.ALL_TOKENS


def test_the_text_to_translate_is_not_a_question_about_you():
    have = [one(1, "对花生过敏"), one(2, "每周三下午开例会")]
    assert ids("把这句话翻译成英文：周三下午的例会取消了，请带上花生酱", have) == []


def test_one_that_went_along_earlier_in_the_chat_stays():
    have = [one(1, "对花生过敏"), one(2, "住在厦门"), one(3, "穿 42 码的鞋")]
    assert ids("那第二个呢", have, keep={1}) == [1] and ids("那第二个呢", have) == []


def test_traditional_characters_find_simplified_ones():
    have = [one(1, "对虾过敏"), one(2, "養了一隻貓，叫豆花")]
    assert ids("晚餐吃什麼", have) == [1] and ids("猫粮买哪种", have) == [2]
