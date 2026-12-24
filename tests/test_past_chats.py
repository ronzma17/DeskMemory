"""Searching earlier chats: finds the right exchange, stays quick, leaves the open chat alone."""
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from deskmemory import past_chats
from deskmemory.ask import Asker, _activity, _tool_json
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


def test_one_exchange_can_be_read_in_full(chats):
    plan = "\n".join(f'{i}. "第 {i} 步"：\t做这个，然后做那个。' for i in range(1, 400))
    chat(chats, "plan", "搬家计划", ("帮我列搬家计划", plan), ("第三步改成周六", "好，改好了。"), days=20)
    found = past_chats.search(chats, "搬家 计划")
    first = next(r for r in found if r["id"] == "plan#1")
    assert len(first["you"]) < 300 and first["chat"] == "搬家计划"
    asker = Asker(chats, SimpleNamespace(model="m"))
    asker.past_chats = True
    pages, n = [], 1
    while True:
        result = json.loads(_tool_json(asker._run_tool(scope.CHATS_TOOL, {"id": "plan#1", "part": n})))
        pages.append(result["text"])
        if n == result["of_parts"]:
            break
        n += 1
    assert "".join(pages) == f"User: 帮我列搬家计划\n\nYou: {plan}" and n > 2       # nothing was cut away in between
    after = asker._run_tool(scope.CHATS_TOOL, {"id": "plan#2"})
    assert after["text"].endswith("好，改好了。") and after["exchanges_in_this_chat"] == 2 and "part" not in after
    for wrong in ("plan#3", "plan#0", "plan", "#1", "gone#1", "plan#x", ""):
        assert "error" in past_chats.read(chats, wrong)
    assert _activity(scope.CHATS_TOOL, {"id": "plan#1"}, result) == {"tool": scope.CHATS_TOOL, "query": "搬家计划", "returned": 1}


def test_files_that_were_attached_are_found_again(store):
    ts = time.time() - 9 * 86400
    turns = [{"q": "看看这份合同", "file": "[Attached file: 租房合同.txt]\n押金为两个月房租，提前三十天通知", "answer": "看完了，没有大问题。", "ts": ts}]
    store.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, ?)", ("rent", "看看这份合同", ts, ts, json.dumps(turns, ensure_ascii=False)))
    found = past_chats.search(store, "合同 押金")
    assert "押金为两个月房租" in found[0]["user"] and found[0]["id"] == "rent#1"


def test_the_chats_of_some_days(chats):
    day = lambda n: (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    found = past_chats.search(chats, "我们聊了什么", since=day(100))
    assert [r["chat"] for r in found] == ["報稅要準備什麼", "成都三天怎么玩", "给咖啡店起名"]
    assert found[1]["about"] == "成都三天怎么玩 / 住哪里方便" and found[1]["exchanges"] == 2 and found[1]["id"] == "trip#1"
    turns = json.loads(chats.conn.execute("SELECT turns FROM chats WHERE id = 'trip'").fetchone()[0])
    turns[0]["recap"] = "五月去成都三天，住春熙路。"
    chats.conn.execute("UPDATE chats SET turns = ? WHERE id = 'trip'", (json.dumps(turns, ensure_ascii=False),))
    assert past_chats.search(chats, "", since=day(100))[1]["about"] == "五月去成都三天，住春熙路。"


def test_private_numbers_are_masked_wherever_an_old_chat_is_shown(store):
    said = ("付款失败，卡号 4111 1111 1111 1111 对吗", "4111 1111 1111 1111 这张卡过期了，换一张试试。")
    chat(store, "pay", said[0], said, said, days=3)
    second = json.loads(store.conn.execute("SELECT turns FROM chats").fetchone()[0])[1]["ts"]
    shown = [past_chats.search(store, "付款 卡号"), past_chats.search(store, "", since="2020-01-01"), past_chats.read(store, "pay#1"),
             past_chats.within(store, "pay", second, query="付款 卡号"), past_chats.within(store, "pay", second, number=1)]
    assert all("付款失败" in str(x) and "[CARD]" in str(x) and "4111" not in str(x) for x in shown)
