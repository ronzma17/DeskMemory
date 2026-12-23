"""Searching earlier chats: finds the right exchange, stays quick, leaves the open chat alone."""
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from deskmemory import past_chats
from deskmemory.ask import Asker
from deskmemory.store import Store
from server import memory_scope as scope


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db", bytes(range(32)))
    yield s
    s.close()


def chat(store, id, title, *turns, days=0):
    ts = (datetime.now() - timedelta(days=days)).timestamp()
    data = [{"q": q, "answer": a, "ts": ts + i} for i, (q, a) in enumerate(turns)]
    store.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, ?)", (id, title, ts, ts + len(data), json.dumps(data, ensure_ascii=False)))
    store.conn.commit()


@pytest.fixture
def chats(store):
    chat(store, "trip", "成都三天怎么玩", ("成都三天怎么玩", "第一天武侯祠和锦里，第二天去都江堰，第三天熊猫基地。"),
         ("住哪里方便", "住春熙路附近，坐地铁去哪都近。"), days=40)
    chat(store, "sofa", "Which sofa fits", ("Which sofa fits a 3 m wall?", "A 230 cm sofa leaves room for a lamp. Look at the Oslo in grey."), days=300)
    chat(store, "name", "给咖啡店起名", ("给咖啡店起个名字", "拾光、半亩、慢煮。"), ("我最喜欢半亩", "“半亩”好记，也有画面。"), days=90)
    chat(store, "tax", "報稅要準備什麼", ("報稅要準備什麼文件", "扣繳憑單、保費收據和房貸利息單據。"), days=10)
    return store


@pytest.mark.parametrize("query, words", [
    ("成都 住 酒店", "春熙路"), ("sofa wall", "Oslo"), ("sofas", "Oslo"), ("咖啡店 名字", "拾光"), ("報稅 文件", "扣繳憑單"), ("都江堰", "熊猫基地")])
def test_finds_the_exchange(chats, query, words):
    found = past_chats.search(chats, query)
    assert words in json.dumps(found[:2], ensure_ascii=False) and all(r["day"] for r in found)


def test_nothing_fits(chats):
    assert past_chats.search(chats, "submarine") == [] and past_chats.search(chats, "我们之前聊过什么") == []


def test_days_limit_the_search(chats):
    day = lambda n: (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    assert [r["chat"] for r in past_chats.search(chats, "之前聊了什么", since=day(12), until=day(5))] == ["報稅要準備什麼"]
    assert past_chats.search(chats, "成都", since=day(12)) == []
    assert past_chats.search(chats, "成都", since="last month")                 # not a date: ignored


def test_what_the_ai_already_sees_is_left_out(store):
    chat(store, "open", "长聊天", *[(f"问题 {i}", f"第 {i} 个答案，关于帆船") for i in range(12)])
    found = past_chats.search(store, "帆船", chat="open")
    assert found and all(int(r["user"].split()[1]) < 4 for r in found) and len(found) == past_chats.PER_CHAT
    assert len(past_chats.search(store, "帆船")) == past_chats.PER_CHAT


def test_long_answers_are_cut_around_the_words(store):
    chat(store, "long", "长文", ("写一篇长文", "开头。" * 400 + "关键是帆船要逆风。" + "结尾。" * 400))
    row, = past_chats.search(store, "帆船 逆风")
    assert "帆船要逆风" in row["you"] and len(row["you"]) < 300


def test_three_thousand_chats_are_quick(store):
    filler = "这里是很普通的一段回答，讲讲天气、做饭和路线。" * 40
    ts = time.time()
    store.conn.executemany("INSERT INTO chats VALUES (?, ?, ?, ?, ?)", [
        (f"c{i}", f"聊天 {i}", ts - i * 9000, ts - i * 9000, json.dumps([{"q": f"第 {i} 个问题", "answer": filler, "ts": ts - i * 9000}] * 6, ensure_ascii=False))
        for i in range(3000)])
    chat(store, "old", "船", ("帆船怎么逆风走", "走之字形。"), days=900)
    t = time.perf_counter()
    assert past_chats.search(store, "帆船 逆风")[0]["chat"] == "船"
    assert time.perf_counter() - t < 4


def test_the_ai_can_search_them(chats):
    seen, rounds = [], [[{"functionCall": {"name": scope.CHATS_TOOL, "args": {"query": "咖啡店 名字"}}}], [{"text": "是“半亩”。"}]]

    def step(system, contents, tools, **kw):
        seen.append(SimpleNamespace(system=system, contents=json.loads(json.dumps(contents)), tools=tools))
        return {"role": "model", "parts": rounds.pop(0)}
    asker = Asker(chats, SimpleNamespace(step=step, model="m"))
    asker.assistant = asker.past_chats = True
    a = asker.ask("我上次给咖啡店选的名字叫什么来着")
    assert "半亩" in str(seen[1].contents[-1]) and a.text == "是“半亩”。" and scope._ASSISTANT_CHATS in seen[0].system
    assert a.memory["searches"] == [{"tool": scope.CHATS_TOOL, "query": "咖啡店 名字", "returned": 2}]
    rounds[:] = [[{"functionCall": {"name": scope.CHATS_TOOL, "args": {"query": "咖啡店"}}}], [{"text": "不知道。"}]]
    asker.past_chats = False                                                       # not in this plan
    asker.ask("我上次给咖啡店选的名字叫什么来着")
    assert scope.CHATS_TOOL not in str(seen[2].tools) and "半亩" not in str(seen[3].contents[-1])
