"""How much of a chat goes along with the next question, what its summary covers, and looking back in it."""
import json
import time
from datetime import datetime, timezone

import pytest

from deskmemory import ask, conversation, learn, merge, past_chats
from deskmemory.ask import Asker, ProviderError
from deskmemory.store import Store
from server import memory_scope as scope

ANSWER = "答案的一句话。" * 60                                  # about 420 tokens


def turn(i, **more):
    return {"q": f"问题 {i}", "answer": f"第 {i} 个答案。{ANSWER}", "ts": 1000.0 + i, **more}


def chat(n, **special):
    """n exchanges; special: {"t3": {"recap": "..."}} adds to exchange number 3."""
    return [turn(i, **special.get(f"t{i}", {})) for i in range(1, n + 1)]


def text(messages):
    return "\n".join(p.get("text", "") for m in messages for p in m["parts"])


def read(messages, version, model="opus", at=5000.0, keep=300):
    """The note a turn gets after `model` answered with this version."""
    return {"window": {**version["window"], "model": model, "at": at, "keep": keep, "as": "s1", "memory": False}}


# ---- what goes along
def test_a_short_chat_goes_along_whole():
    messages, found = conversation.versions(chat(5), 24_000, 4_000)
    assert [m["role"] for m in messages] == ["user", "model"] * 5 and "问题 1" in text(messages)
    assert found == [{"skip": 0, "head": "", "reads": {}, "window": {"from": None, "recap": None, "text": found[0]["window"]["text"]}}]
    messages, found = conversation.versions([], 24_000, 4_000)              # the first question
    assert messages == [] and [v["skip"] for v in found] == [0]


def test_unfinished_questions_are_left_out():
    turns = chat(3) + [{"q": "没答完", "ts": 1.0, "error": "x"}, {"q": "现在问的", "ts": 2.0, "pending": True}]
    messages, _ = conversation.versions(turns, 24_000, 4_000)
    assert len(messages) == 6 and "没答完" not in text(messages)


def test_a_longer_chat_is_offered_whole_and_short():
    messages, found = conversation.versions(chat(30), 24_000, 4_000)
    assert [v["skip"] for v in found] == sorted({v["skip"] for v in found}) and found[0]["skip"] == 0 and len(found) == 2
    short = scope.shortened(messages + [{"role": "user", "parts": [{"text": "?"}]}], found[-1])
    assert 6_000 < scope.tokens(text(short)) <= 8_300 and conversation.NOT_HERE in text(short[:1])
    assert scope.chat_lengths(messages + [{"role": "user", "parts": [{"text": "?"}]}], found)      # as the server checks them


def test_with_a_summary_nothing_is_missing():
    turns = chat(30, t18={"recap": "说好了周五去。"})
    messages, found = conversation.versions(turns, 24_000, 4_000)
    assert [v["head"] for v in found] == ["", "说好了周五去。"] and found[1]["skip"] == 36
    assert found[1]["window"] | {"text": ""} == {"from": 1019.0, "recap": 1018.0, "text": ""}


def test_longer_than_the_plan_allows_it_goes_on_from_a_summary():
    turns = chat(100, t40={"recap": "一"}, t80={"recap": "二"})
    messages, found = conversation.versions(turns, 30_000, 4_000)
    assert [v["head"] for v in found] == ["一", "二"] and "问题 41\n" in text(messages) and "问题 40\n" not in text(messages)
    assert scope.tokens(text(messages)) <= 30_000
    # Without one: the latest exchanges, and a word about the rest.
    messages, found = conversation.versions(chat(100), 30_000, 4_000)
    assert [v["head"] for v in found] == [conversation.NOT_HERE] and scope.tokens(text(messages)) < 8_300


def test_the_question_takes_part_of_the_room():
    turns = chat(60, t40={"recap": "一"})
    assert conversation.versions(turns, 28_000, 4_000)[1][0]["skip"] == 0
    assert conversation.versions(turns, 28_000, 4_000, asked=12_000)[1][0]["head"] == "一"


def test_the_same_words_every_time():
    """The AI service knows a chat again only if not one letter differs."""
    turns = chat(12, t3={"file": "[Attached file: a.txt]\n合同全文"}, t5={"memory": {"searches": [{"tool": "search_screen", "query": "发票", "returned": 2}]}})
    first, _ = conversation.versions(turns[:6], 24_000, 4_000)
    later, _ = conversation.versions(json.loads(json.dumps(turns)), 24_000, 4_000)
    assert later[:12] == first and "合同全文" in first[4]["parts"][1]["text"] and "发票" in text(first[9:10])


def test_one_very_long_exchange_keeps_its_beginning_and_end():
    long = turn(1, q="开头" + "字" * 50_000 + "结尾", answer="第一句" + "长" * 100_000 + "最后一句")
    messages, found = conversation.versions([long, turn(2)], 24_000, 4_000)
    assert scope.tokens(text(messages[:2])) <= 20_100
    for m, a, b in ((messages[0], "开头", "结尾"), (messages[1], "第一句", "最后一句")):
        assert m["parts"][0]["text"].startswith(a) and m["parts"][0]["text"].endswith(b)
    assert found[-1]["skip"] <= 2                                        # and the one after it goes along in any case


def test_private_numbers_are_masked_but_not_in_code():
    card = "4111 1111 1111 1111"
    messages, _ = conversation.versions([turn(1, q=card, answer=card), turn(2, answer=card, memory={"general": True})], 24_000, 4_000)
    assert card not in text(messages[:3]) and card in text(messages[3:])


# ---- what the AI service still has in its cache
def test_it_goes_on_with_what_was_read_last():
    turns = chat(60, t20={"recap": "一"}, t45={"recap": "二"})
    messages, found = conversation.versions(turns[:50], 24_000, 4_000, now=5000)
    turns[50] |= read(messages, found[0])                                # question 51 went with the longest one
    messages, now = conversation.versions(turns[:51], 24_000, 4_000, now=5200)
    assert now[0]["window"]["from"] == found[0]["window"]["from"] and now[0]["reads"] == {"opus": {"at": 5000.0, "keep": 300, "as": "s1"}}
    assert not any(v["reads"] for v in now[1:])
    # Too long ago: nothing is there any more. The last version says when it was read, for how long to keep it next.
    _, late = conversation.versions(turns[:51], 24_000, 4_000, now=5301)
    assert [bool(v["reads"]) for v in late] == [False] * (len(late) - 1) + [True]


def test_it_is_not_in_the_cache_when_the_words_changed():
    turns = chat(30)
    messages, found = conversation.versions(turns[:28], 24_000, 4_000, now=5000)
    turns[28] |= read(messages, found[0])
    assert conversation.versions(turns[:29], 24_000, 4_000, now=5010)[1][0]["reads"]
    turns[4]["answer"] = "改过的答案"                                     # another copy of the chat was merged into it
    _, changed = conversation.versions(turns[:29], 24_000, 4_000, now=5010)
    assert not changed[0]["reads"] and changed[-1]["reads"]


def test_two_models_each_go_on_with_their_own():
    turns = chat(60, t30={"recap": "一"}, t50={"recap": "二"})
    messages, found = conversation.versions(turns[:54], 30_000, 4_000, now=5000)
    turns[54] |= read(messages, found[0], "opus")
    turns[55] |= read(messages, conversation.versions(turns[:55], 30_000, 4_000, now=5000)[1][-1], "gemini", at=5100.0)
    _, now = conversation.versions(turns[:56], 30_000, 4_000, now=5200)
    assert [list(v["reads"]) for v in now if v["reads"]] == [["opus"], ["gemini"]]


def test_a_deleted_or_broken_note_does_no_harm():
    turns = chat(20, t19={"window": {"from": 77.0, "recap": 78.0, "text": "x", "model": "opus", "at": 4999.0, "keep": 300, "as": "s"}},
                 t18={"window": None}, t17={"window": "?"})
    assert conversation.versions(turns, 24_000, 4_000, now=5000)[1]


# ---- the summary
def test_what_is_to_be_summarized():
    assert conversation.to_summarize(chat(12), 4_000) is None                      # little enough to go along
    before, rows, ts = conversation.to_summarize(chat(30), 4_000)
    assert before == "" and rows[0]["q"] == "问题 1" and ts == 1000.0 + len(rows)
    left = [t for t in chat(30) if t["ts"] > ts]
    assert 2_500 < sum(scope.tokens(t["q"] + t["answer"]) for t in left) <= 4_000    # the latest stay out
    turns = chat(60, t21={"recap": "之前说的"})
    before, rows, ts = conversation.to_summarize(turns, 4_000)
    assert before == "之前说的" and rows[0]["q"] == "问题 22"
    assert conversation.to_summarize(chat(30, t28={"recap": "x"}), 4_000) is None


def test_a_very_long_chat_is_summarized_in_parts():
    turns, parts = chat(400, t2={"file": "[Attached file: a.txt]\n" + "文" * 20_000}), 0
    while part := conversation.to_summarize(turns, 4_000):
        before, rows, ts = part
        assert scope.learning({"task": "recap", "today": "2026-12-23 Wednesday", "before": before, "exchanges": rows})
        next(t for t in turns if t["ts"] == ts)["recap"] = f"摘要到 {ts}"
        parts += 1
    assert 4 < parts < 12
    assert "Attached file" in conversation.to_summarize(chat(30, t2={"file": "[Attached file: a.txt]\n合同"}), 4_000)[1][1]["q"]


class Recaps:
    def __init__(self):
        self.asked, self.error = [], None

    def remember(self, body):
        self.asked.append(body)
        if self.error:
            raise self.error
        scope.learning(body)
        return {"recap": f"到「{body['exchanges'][-1]['q']}」为止。卡号 4111 1111 1111 1111"}


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db", bytes(range(32)), threads=True)
    yield s
    s.close()


def save(store, turns, id="c1"):
    with store.lock, store.conn:
        store.conn.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?, ?, ?)", (id, "t", 1.0, 2.0, json.dumps(turns, ensure_ascii=False)))


def load(store, id="c1"):
    return json.loads(store.conn.execute("SELECT turns FROM chats WHERE id = ?", (id,)).fetchone()[0])


@pytest.fixture
def learner(store):
    made = learn.Learner(store, lambda asked: (made.ai, {"assistant"}))
    made.ai, made._thread = Recaps(), object()                          # the tests run it themselves
    return made


def test_the_summary_is_written_after_the_answer(store, learner):
    save(store, chat(130))
    learner.summarize("c1", 4_000)
    learner.summaries()
    done = [t for t in load(store) if t.get("recap")]
    assert len(done) == len(learner.ai.asked) > 1 and "[CARD]" in done[0]["recap"] and learner.ai.asked[0]["brief"]
    assert learner.ai.asked[1]["before"] == done[0]["recap"]
    assert conversation.to_summarize(load(store), 4_000) is None
    learner.summaries()                                                 # nothing left to do
    assert len(done) == len(learner.ai.asked)
    assert store.conn.execute("SELECT updated FROM chats").fetchone()[0] == 2.0      # the chat keeps its place in the list


def test_without_a_summary_the_chat_goes_on(store, learner):
    save(store, chat(40))
    save(store, chat(40), "c2")
    learner.ai.error = ProviderError("Relay 502", 502)
    learner.summarize("c1", 4_000)
    learner.summarize("c2", 4_000)
    learner.summaries()
    assert len(learner.ai.asked) == 2 and not any(t.get("recap") for t in load(store))      # each had its try
    learner.ai.error = ProviderError("Relay 429 (busy): memory limit reached", 429)
    for _ in range(2):
        learner.summarize("c1", 4_000)
        learner.summaries()
    assert len(learner.ai.asked) == 3 and learner.full == datetime.now(timezone.utc).strftime("%Y-%m")
    learner.summarize("gone", 4_000)
    learner.summaries()


# ---- looking back
def test_looking_back_in_a_long_chat(store):
    turns = chat(30, t4={"q": "车牌多少", "answer": "车牌是 沪A 12345，停在 B2。"}, t9={"file": "[Attached file: 合同.txt]\n押金两个月"})
    save(store, turns)
    found = past_chats.within(store, "c1", 1020.0, query="车牌 停车")
    assert found["results"][0]["number"] == 4 and "B2" in found["results"][0]["you"]
    assert past_chats.within(store, "c1", 1020.0, query="押金")["results"][0]["number"] == 9        # in the attached file
    assert not past_chats.within(store, "c1", 1003.0, query="车牌")["results"]                       # still in front of the AI
    assert "in front of you" in past_chats.within(store, "c1", None, query="车牌")["hint"]
    whole = past_chats.within(store, "c1", 1020.0, number=4)
    assert whole["text"] == "User: 车牌多少\n\nYou: 车牌是 沪A 12345，停在 B2。" and "part" not in whole
    long = "一二三四五六七八九十" * 1000
    save(store, chat(3, t1={"answer": long}))
    pages = [past_chats.within(store, "c1", 1003.0, number="1", part=n) for n in (1, 2, 3)]
    assert pages[0]["of_parts"] == 3 and "".join(p["text"] for p in pages).endswith(long)
    for wrong in (0, 31, "x", -1):
        assert "error" in past_chats.within(store, "c1", 1003.0, number=wrong)


# ---- a question
class Own:
    """The user's own AI key: no server in between that could choose how much of the chat goes along."""
    model, timeout = "gemini-3.8-flash", 45

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def step(self, system, contents, tools, retries=1):
        self.seen.append((json.loads(json.dumps(contents)), tools))
        reply = "好" if not tools else self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return {"role": "model", "parts": [{"text": reply} if isinstance(reply, str) else {"functionCall": reply}]}


def asker(store, provider, turns):
    save(store, turns)
    made = Asker(store, provider)
    made.assistant, made.chat = True, "c1"
    made.earlier = conversation.versions(turns, 24_000, 4_000)
    return made


def test_a_long_chat_with_the_users_own_key(store):
    turns = chat(60, t40={"recap": "一"})
    provider = Own({"name": "search_this_chat", "args": {"query": "第 3 个答案"}}, "好")
    made = asker(store, provider, turns)
    answer = made.ask("再说说第三个", history=[(t["q"], t["answer"]) for t in turns])
    first, second = (text(contents) for contents, _ in provider.seen)
    assert first.startswith(scope.EARLIER + "一") and "问题 41\n" in first and "问题 40\n" not in first
    assert "第 3 个答案" in json.dumps(provider.seen[1][0][-1], ensure_ascii=False) and second.startswith(first)
    assert answer.memory["searches"] == [{"tool": "search_this_chat", "query": "第 3 个答案", "returned": answer.memory["searches"][0]["returned"]}]
    assert answer.window["from"] == 1041.0 and answer.window["model"] == "gemini-3.8-flash" and answer.window["keep"] == 300
    assert [s["what"] for s in answer.sent[:3]] == ["summary of this chat", "earlier in this chat", "earlier in this chat"]
    # Asked again right away it goes on with the same ones.
    turns.append(turn(61, window=answer.window))
    again = conversation.versions(turns, 24_000, 4_000)[1]
    assert [v for v in again if v["reads"]][0]["window"]["from"] == 1041.0


def test_a_question_may_take_long_and_keeps_its_tools(store, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    provider = Own({"name": "search_notes", "args": {"query": "x"}})
    answer = asker(store, provider, chat(3)).ask("找找看")
    tools = [bool(tools) for _, tools in provider.seen]
    assert tools == [True] * ask.LONG_STEPS + [False] and provider.timeout == ask.LONG_WAIT       # then once without
    assert [scope.FINAL_ROUND in text(c[-1:]) for c, _ in provider.seen] == [False] * (ask.LONG_STEPS - 1) + [True, True]
    assert answer.text == "好" and answer.steps == ask.LONG_STEPS + 1


def test_after_ten_minutes_it_answers_with_what_it_has(store, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(ask.time, "monotonic", lambda: clock[0])
    provider = Own({"name": "search_notes", "args": {"query": "x"}}, {"name": "search_notes", "args": {"query": "y"}}, "找到这些")
    step = provider.step

    def slow(*args, **more):
        clock[0] += 350
        return step(*args, **more)
    provider.step = slow
    answer = asker(store, provider, chat(3)).ask("找找看")
    assert answer.text == "找到这些" and len(provider.seen) == 3
    assert provider.seen[2][0][-1]["parts"] == [{"text": scope.FINAL_ROUND}] and provider.seen[2][1]


def test_merging_two_computers_goes_by_what_was_said():
    a, b = chat(3), chat(3, t2={"recap": "x", "window": {"from": None}, "mem": {"used": []}})
    assert merge._said(a) == merge._said(b) != merge._said(chat(2))
