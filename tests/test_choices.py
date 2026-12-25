"""The AI lets the user choose: what it may offer, how the question ends its answer, and how the chat goes on."""
import json
import time
from types import SimpleNamespace

import pytest

from deskmemory import addresses, choices, conversation, memories, paused
from deskmemory.ask import Asker
from deskmemory.notebook import Notebook
from deskmemory.store import Store
from server import memory_scope as scope
from test_live import desk, looks, says  # noqa: F401

TRIP = {"question": "这趟想怎么玩？", "options": [
    {"label": "吃吃逛逛", "note": "下雨也不影响", "recommended": True}, {"label": "看海", "note": "要开车"}]}
AS_TEXT = "**这趟想怎么玩？**\n1. **吃吃逛逛**（推荐）：下雨也不影响\n2. **看海**：要开车"


def asks(args=TRIP):
    return {"functionCall": {"name": scope.ASK_TOOL, "args": args, "id": "a1"}}


def search(query, name=scope.WEB_TOOL):
    return {"functionCall": {"name": name, "args": {"query": query}, "id": "s1"}}


# ---- what it may offer
def test_a_question_that_can_be_shown():
    assert choices.read(TRIP) == {"question": "这趟想怎么玩？", "options": [
        {"label": "吃吃逛逛", "note": "下雨也不影响", "recommended": True}, {"label": "看海", "note": "要开车"}]}
    # Whatever has no place on a button goes, and only one can be the best.
    told = choices.read({"question": " **Which\n one?** [#12] ", "options": [
        {"label": "Train (Recommended)", "note": "Slow [mem2, mem3], cheap [#7]"}, {"label": "Car", "recommended": True}, "train", "Plane", 4]})
    assert told == {"question": "Which one?", "options": [
        {"label": "Train", "note": "Slow, cheap", "recommended": True}, {"label": "Car"}, {"label": "Plane"}, {"label": "4"}]}
    long = choices.read({"question": "q" * 999, "options": [{"label": f"{i}" * 99, "note": "n" * 999} for i in range(9)]})
    assert len(long["options"]) == choices.MOST and len(long["question"]) == 300 and long["question"].endswith("…")
    assert {(len(o["label"]), len(o["note"])) for o in long["options"]} == {(80, 240)}


@pytest.mark.parametrize("args", [None, "x", [], {}, {"question": "?"}, {"question": "?", "options": "a, b"}, {"question": "?", "options": ["a"]},
                                  {"question": "?", "options": ["a", "A "]}, {"question": " ", "options": ["a", "b"]},
                                  {"question": "?", "options": [None, {"note": "x"}, {"label": ["a"]}, "a"]}])
def test_a_question_that_can_not_be_shown(args):
    assert choices.read(args) is None


def test_the_same_as_text():
    assert choices.words(TRIP) == AS_TEXT
    taiwan = {"question": "這趟怎麼走？", "options": [{"label": "搭火車", "recommended": True}, {"label": "開車"}]}
    assert choices.words(taiwan, "zh-Hant") == "**這趟怎麼走？**\n1. **搭火車**（推薦）\n2. **開車**"
    english = {"question": "Which one?", "options": [{"label": "Train", "note": "slow", "recommended": True}, {"label": "Car"}]}
    assert choices.words(english, "zh-Hans") == "**Which one?**\n1. **Train** (recommended): slow\n2. **Car**"


# ---- how it ends the answer
@pytest.fixture
def run(tmp_path):
    store = Store(tmp_path / "t.db", bytes(range(32)))

    def go(*rounds, question="下周末去波特兰", may_ask=True, history=None, notebook=None, **more):
        seen, queries, rounds = [], [], list(rounds)

        def step(system, contents, tools, **kw):
            seen.append(SimpleNamespace(system=system, contents=json.loads(json.dumps(contents)), tools=tools))
            return {"role": "model", "parts": rounds.pop(0)}

        def public_search(query):
            queries.append(query)
            return {"text": "周日转晴。", "sources": [{"title": "天气", "url": "https://example.org"}]}
        asker = Asker(store, SimpleNamespace(step=step, public_search=public_search, model="m"))
        asker.assistant, asker.web, asker.lang, asker.may_ask, asker.notebook = True, "auto", "zh-Hans", may_ask, notebook
        for name, value in more.items():
            setattr(asker, name, value)
        a = asker.ask(question, history=history)
        assert not rounds
        return a, seen, queries
    go.store = store
    yield go
    store.close()


def test_a_question_ends_the_answer(run):
    a, seen, _ = run([{"text": "周日转晴。\n"}, asks()])
    assert a.text == "周日转晴。\n\n" + AS_TEXT and a.choices == TRIP and a.steps == 1
    assert seen[0].tools[-1]["name"] == scope.ASK_TOOL and scope._ASSISTANT_CHOICES in seen[0].system
    a, _, _ = run([asks()])                                     # nothing to say before
    assert a.text == AS_TEXT and a.choices == TRIP
    a, _, _ = run([{"text": "周日转晴。"}])
    assert a.text == "周日转晴。" and not a.choices and "asked" not in a.memory


def test_first_it_looks_things_up_then_it_asks(run):
    a, seen, queries = run([search("波特兰 天气")], [{"text": "周日转晴。"}, asks()])
    assert queries == ["波特兰 天气"] and a.choices == TRIP and a.web and a.steps == 2
    # Both at once: the search runs, and it hears that nobody has seen the question.
    for calls in ([search("波特兰 天气"), asks()], [asks(), search("波特兰 天气")]):
        a, seen, queries = run(calls, [{"text": "周日转晴。"}, asks()])
        heard = {r["name"]: r["response"]["result"] for r in (p["functionResponse"] for p in seen[1].contents[-1]["parts"])}
        assert queries == ["波特兰 天气"] and "周日转晴" in heard[scope.WEB_TOOL] and "has not seen this question" in heard[scope.ASK_TOOL]
        assert a.text == "周日转晴。\n\n" + AS_TEXT
    a, seen, _ = run([asks({"question": "?", "options": ["a"]})], [{"text": "那就坐火车。"}])
    assert "has not seen this question" in str(seen[1].contents[-1]) and a.text == "那就坐火车。" and not a.choices


def test_it_asks_only_where_somebody_can_choose(run):
    a, seen, _ = run([asks()], [{"text": "好"}], may_ask=False)
    assert "ask_user" not in str(seen[0].tools) + seen[0].system and a.text == "好" and not a.choices
    a, seen, _ = run([asks()], [{"text": "没有找到记录。"}], assistant=False, question="发票在哪")         # the policy of an old server
    assert "ask_user" not in str(seen[0].tools) + seen[0].system and not a.choices


def test_its_words_reach_the_user_like_those_of_any_answer(run):
    memories.add(run.store, "妹妹晕车", source="manual")
    link = "https://example.com/t/Ab3dEfGh1jKlMn0pQrStUv"
    hidden = addresses.hide(link)
    assert hidden != link
    a, seen, _ = run([{"text": "你妹妹晕车。\n[mem1]"}, asks({"question": "怎么去？ [mem1]", "options": [
        {"label": "坐火车 [mem1]", "note": f"时刻表：{hidden}"}, {"label": "开车", "note": "密码 password: hunter2hunter2"}]})],
        question=f"和妹妹去波特兰，看看 {link}", notebook=Notebook(run.store))
    assert hidden in str(seen[0].contents) and link not in str(seen[0].contents)
    assert a.choices == {"question": "怎么去？", "options": [{"label": "坐火车", "note": f"时刻表：{link}"},
                                                         {"label": "开车", "note": "密码 password: hunter2hunter2"}]}
    assert a.text.startswith("你妹妹晕车。\n\n**怎么去？**\n1. **坐火车**") and "mem1" not in a.text and len(a.used) == 1
    trip = {"question": "怎么去？", "options": [{"label": "坐火车", "note": "不晕车 [mem1]"}, {"label": "开车"}]}
    a, _, _ = run([asks(trip)], question="和妹妹去波特兰", notebook=Notebook(run.store))        # it may stand only there
    assert "mem1" not in a.text and len(a.used) == 1
    # What comes from the records is masked, in an option, too.
    run.store.add(ts=1.0, image_path="", dhash="0", app="mail.exe", window_title="Wi-Fi", size=(1, 1), text="guest network")
    a, _, _ = run([search("guest", "search_screen")], [asks({"question": "用哪个？", "options": ["password: hunter2hunter2", "没有密码的"]})])
    assert "hunter2" not in a.text + str(a.choices) and len(a.choices["options"]) == 2


def test_the_next_question_knows_what_was_asked_and_how(run):
    a, _, _ = run([{"text": "周日转晴。"}, asks()])
    _, seen, _ = run([{"text": "好，坐火车去。"}], question="吃吃逛逛", history=[("下周末去波特兰", a.text, a.memory)])
    before = seen[0].contents[1]["parts"][0]["text"]
    assert before.startswith("周日转晴。\n\n" + AS_TEXT) and '"asked":"ask_user"' in before
    turn = {"q": "下周末去波特兰", "answer": a.text, "memory": a.memory, "choices": a.choices, "ts": 1.0}
    assert conversation.exchange(turn, 9000)[1]["parts"][0]["text"] == before


# ---- in the app
def reply(*parts, **more):
    out = says("", **more)
    out["response"]["candidates"][0]["content"]["parts"] = list(parts)
    return out


def test_the_app_keeps_the_question_with_the_chat(desk):  # noqa: F811
    desk.relay.me["features"].append("choices")
    desk.relay.replies = [reply({"text": "周日转晴。"}, asks()), says("好，坐火车去。")]
    out = desk.api.ask("下周末去波特兰", "one", interactive=True)
    assert out["choices"] == TRIP and out["answer"] == "周日转晴。\n\n" + AS_TEXT and "error" not in out
    assert desk.turns()[0]["choices"] == TRIP                   # also after a restart
    out = desk.api.ask("吃吃逛逛", "one", interactive=True)
    assert "choices" not in out and "choices" not in desk.turns()[1]
    sent = desk.relay.calls[1][1]["contents"]
    assert AS_TEXT in sent[1]["parts"][0]["text"] and sent[2]["parts"][0]["text"] == "吃吃逛逛"
    assert not [p for m in sent for p in m["parts"] if "functionCall" in p]


@pytest.mark.parametrize("server, asking, may", [(True, {"interactive": True}, True), (False, {"interactive": True}, False),
                                                 (True, {"interactive": True, "chat": ""}, False)])
def test_who_may_be_asked(desk, server, asking, may):  # noqa: F811
    if server:
        desk.relay.me["features"].append("choices")
    desk.relay.replies = [says("好")]
    desk.api.ask("下周末去波特兰", **{"chat": "one", **asking})
    assert (scope.ASK_TOOL in str(desk.relay.calls[0][1]["tools"])) is may


def test_the_last_credits_can_buy_a_question(desk):  # noqa: F811
    desk.relay.me["features"].append("choices")
    desk.relay.replies = [dict(reply({"text": "周日转晴。"}, asks()), quota="points", credits=0, points_used=9000)]
    out = desk.api.ask("下周末去波特兰", "one", interactive=True)
    assert out["choices"] == TRIP and "error" not in out


def test_a_question_that_was_paused_can_still_end_with_one(desk):  # noqa: F811
    desk.relay.me.update(features=desk.relay.me["features"] + ["choices"])
    short = {"detail": "Insufficient points to finish answer", "quota": "points", "paused": True, "required_points": 30, "points": 0,
             "credits_spent": 0, "resume_id": "ticket", "expires_at": time.time() + paused.TTL}
    desk.relay.replies = [looks(query="火车票"), (429, short)]
    out = desk.api.ask("下周末去波特兰", "one", interactive=True)
    assert out["paused"], out
    desk.relay.replies = [reply({"text": "周日转晴。"}, asks())]
    out = desk.api.ask("", "one", interactive=True, resume_id=out["resume_id"])
    assert out["choices"] == TRIP and desk.turns()[0]["choices"] == TRIP


def test_what_was_added_too_late_answers_the_question(desk):  # noqa: F811
    desk.relay.me["features"].append("choices")
    desk.relay.replies = [desk.relay.held(reply({"text": "周日转晴。"}, asks())), says("好，去看海。")]
    asking = desk.begin("下周末去波特兰")
    assert desk.add("我想看海")["ok"]
    desk.relay.go()
    out = asking.result(10)
    assert out["choices"] == TRIP and out["next"]
    turns = desk.settled()
    assert [t["q"] for t in turns] == ["下周末去波特兰", "我想看海"] and turns[1]["answer"] == "好，去看海。"
    assert AS_TEXT in str(desk.relay.calls[1][1]["contents"]).replace("\\n", "\n")
