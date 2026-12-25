"""What the assistant remembers: which tools an account gets, and /v1/remember, with a fake AI."""
import json

import pytest

from server import memory_scope as scope
from server.tests.test_assistant import USER, msg, paid  # noqa: F401
from server.tests.test_relay import auth, relay  # noqa: F401

ALL = scope.TOOLS + scope.WEB_TOOLS + scope.MEMORY_TOOLS + scope.CHAT_TOOLS
FACT = "Memories: mem1 (2026-11-20) 妈妈不吃辣"


@pytest.fixture
def maxed(paid):  # noqa: F811
    r, c = paid
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": r.time.time() + 9e6})
    return r, c


def step(c, *parts, tools=ALL, **extra):
    body = {"contents": [msg("user", *parts)], "tools": [{"functionDeclarations": tools}] if tools else [],
            "model": "claude-haiku-5-5", "assistant": True, **extra}
    return c.post("/v1/step", json=body)


def reply(r, value):
    r.test.reply["text"] = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def change(**more):
    return {"op": "add", "text": "妈妈不吃辣", "kind": "person", "quote": "我妈不吃辣", "when": ["火锅", "川菜"], **more}


def learn(c, said="周末带爸妈吃什么？我妈不吃辣", **more):
    return c.post("/v1/remember", json={"task": "chat", "said": said, "today": "2026-12-23 Wednesday", **more})


def test_each_plan_gets_its_own_tools(paid):  # noqa: F811
    r, c = paid
    assert "auto_memory" not in c.get("/v1/me").json()["features"]
    assert step(c, "晚上吃什么").status_code == 200
    names = {t["name"] for t in r.test.calls[-1][1]["tools"][0]["functionDeclarations"]}
    assert scope.MEMORY_NAMES < names and scope.CHATS_TOOL not in names       # not in Pro: left out, not an error
    assert scope._ASSISTANT_CHATS not in str(r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"])
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": r.time.time() + 9e6})
    assert c.get("/v1/me").json()["features"][-6:] == ["memory", "choices", "projects", "team", "auto_memory", "past_chats"]
    assert step(c, "晚上吃什么").status_code == 200
    sent = r.test.calls[-1][1]
    assert scope.CHATS_TOOL in str(sent["tools"]) and scope._ASSISTANT_CHATS in sent["systemInstruction"]["parts"][0]["text"]
    # Installed apps declare none of them and get the record-only policy.
    assert step(c, "晚上吃什么", assistant=False).status_code == 400
    assert c.get("/v1/me", headers=auth(r, "free@example.com")).json()["features"] == []


def test_memories_are_neither_the_question_nor_a_record(paid):  # noqa: F811
    r, c = paid
    turn = scope.inspect_turn([msg("user", "晚上吃什么", FACT)], assistant=True)
    assert turn.question == "晚上吃什么" and turn.remembers and not turn.supplied and not turn.evidence
    for tools, memory in ((ALL, True), (scope.TOOLS, True), (None, True)):            # the last round has no tools
        assert step(c, "晚上吃什么", FACT, tools=tools).status_code == 200
        system = r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
        assert (scope._ASSISTANT_MEMORY in system) is memory and scope._ASSISTANT_FORGETS not in system
    assert step(c, "记住我住杭州", tools=scope.TOOLS).status_code == 200                 # memory is turned off
    assert scope._ASSISTANT_FORGETS in r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    assert step(c, "记住我住杭州", tools=None).status_code == 200
    system = r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    assert scope._ASSISTANT_FORGETS not in system and scope._ASSISTANT_MEMORY not in system


def test_automatic_model_reads_the_question_only(maxed):
    r, _ = maxed
    plan = r.plan_of(USER, r.account(USER))
    choices = r.selectable(plan)

    def model(*parts, choose=r.auto_model):
        return choose(plan, {"contents": [msg("user", *parts)]}, choices)
    assert model("早上好", "Memories: mem1 (2026-01-01) 喜欢写报告，找资料") == model("早上好") == r.CARBON

    def assistant(*parts):
        return model(*parts, choose=r.assistant_model)
    note = "记住我妈不吃辣"
    assert assistant(note) == assistant("please remember I'm vegetarian") == assistant("忘掉我以前的地址") == r.HAIKU
    assert assistant(scope.EARLIER + "聊过旅行", note, "Memories: mem1 (2026-01-01) 怎么找资料") == r.HAIKU
    for question in ("记住我妈不吃辣，然后分析一下这家店的菜单", "你记住我妈不吃什么了吗", "早上好", "x", note * 20):
        assert assistant(question) == "claude-opus-5-6"


def test_remember_costs_the_member_nothing_and_counts_for_us(maxed):
    r, c = maxed
    reply(r, {"changes": [change()]})
    found = learn(c)
    assert found.status_code == 200
    assert found.json() == {"changes": [{"op": "add", "id": "", "text": "妈妈不吃辣", "kind": "person",
                                         "when": ["火锅", "川菜"], "private": False}]}
    model, sent = r.test.calls[-1]
    assert model == r.HAIKU and sent["systemInstruction"]["parts"][0]["text"] == scope.LEARN.replace("{most}", "10") and "tools" not in sent
    assert json.loads(sent["contents"][0]["parts"][0]["text"])["said"] == "周末带爸妈吃什么？我妈不吃辣"
    me = c.get("/v1/me").json()
    assert me["points_used"] == 0


def test_remember_belongs_to_max_and_cues_to_every_plan_with_ai(paid):  # noqa: F811
    r, c = paid
    cues = {"task": "cues", "memories": ["有糖尿病", "回答短一点"]}
    assert learn(c).status_code == 402
    reply(r, {"1": ["甜品", "奶茶", 5], "2": []})
    assert c.post("/v1/remember", json=cues).json() == {"cues": [["甜品", "奶茶"], []]}
    assert c.post("/v1/remember", json=cues, headers=auth(r, "free@example.com")).status_code == 402
    assert c.post("/v1/remember", json=cues, headers={"Authorization": "Bearer x"}).status_code == 401
    assert len(r.test.calls) == 1


def test_titles_come_with_every_plan_with_ai_and_cost_the_member_nothing(paid):  # noqa: F811
    r, c = paid
    body = {"task": "titles", "chats": [[{"q": "mia、north07、leo这三个邮箱"}], [{"q": "hi", "a": "Hi! " * 80, "x": "no"},
                                        {"q": "what do I still have to pack?"}], [{"q": "你好", "a": ""}]]}
    reply(r, {"1": "“Mia 等三人的邮箱”", "2": "Packing [CARD] list.", "3": "", "4": "one too many"})
    assert c.post("/v1/remember", json=body).json() == {"titles": ["Mia 等三人的邮箱", "Packing list", ""]}
    model, sent = r.test.calls[-1]
    assert model == r.HAIKU and sent["systemInstruction"]["parts"][0]["text"] == scope.TITLES and "tools" not in sent
    told = json.loads(sent["contents"][0]["parts"][0]["text"])
    assert told["2"] == [{"user": "hi", "answer": ("Hi! " * 80)[:200]}, {"user": "what do I still have to pack?"}]
    assert told["3"] == [{"user": "你好"}]
    assert c.get("/v1/me").json()["points_used"] == 0
    reply(r, "Sorry, I can't do that.")
    assert c.post("/v1/remember", json=body).json() == {"titles": ["", "", ""]}
    assert c.post("/v1/remember", json=body, headers=auth(r, "free@example.com")).status_code == 402


def test_remember_stops_at_the_monthly_limit(maxed, monkeypatch):
    r, c = maxed
    usage = {"promptTokenCount": 1000, "candidatesTokenCount": 100}
    calls = []

    def forward(model, body):
        calls.append(model)
        return 200, {"candidates": [{"content": {"parts": [{"text": "{\"changes\": []}"}]}}], "usageMetadata": usage}
    monkeypatch.setattr(r, "forward", forward)
    month = "memory-" + r.period_key("month")
    assert learn(c).status_code == 200
    usd = r.request_cost(r.HAIKU, usage)[0]
    assert r.usage.used(USER, month) == r.math.ceil(usd * 1e6) and usd < .0005      # what was held came back
    assert r._memory_cap(r.plan_of(USER, r.account(USER))) == 2_000_000
    r.usage.charge(USER, 2_000_000, month)
    assert learn(c).status_code == 429 and len(calls) == 1
    assert step(c, "你好").status_code == 200                                        # questions go on
    monkeypatch.setenv("RELAY_MEMORY_USD", "0")
    r.usage.charge(USER, -r.usage.used(USER, month), month)
    assert learn(c).status_code == 429 and len(calls) == 2


def test_a_failed_request_holds_nothing(maxed, monkeypatch):
    r, c = maxed
    monkeypatch.setattr(r, "forward", lambda model, body: (401, {"error": {"message": "bad key"}}))
    assert learn(c).status_code == 502
    assert r.usage.used(USER, "memory-" + r.period_key("month")) == 0


@pytest.mark.parametrize("body", [
    {}, {"task": "chat"}, {"task": "chat", "said": " ", "today": "x"}, {"task": "other", "said": "x", "today": "x"},
    {"task": "chat", "said": "x", "today": "x", "known": "x"}, {"task": "chat", "said": "x", "today": "x", "known": ["x"]},
    {"task": "cues", "memories": []}, {"task": "cues", "memories": ["x"] * 31}, {"task": "cues", "memories": [1]},
    {"task": "titles"}, {"task": "titles", "chats": []}, {"task": "titles", "chats": ["x"]}, {"task": "titles", "chats": [[]]},
    {"task": "titles", "chats": [["x"]]}, {"task": "titles", "chats": [[{"q": "x"}]] * 21}, {"task": "titles", "chats": [[{"q": "x"}] * 5]},
    {"task": "titles", "chats": [[{"q": " "}]]}, {"task": "titles", "chats": [[{"a": "x"}]]},
    {"task": "chats", "said": "x", "today": "x"}, {"task": "chats", "said": [], "today": "x"}, {"task": "chats", "said": ["x"], "today": "x"},
    {"task": "chats", "said": [{"day": "2026-01-02", "text": "x"}] * 41, "today": "x"}, {"task": "chats", "said": [{"text": "x"}], "today": "x"}])
def test_remember_refuses_what_it_does_not_know(maxed, body):
    r, c = maxed
    assert c.post("/v1/remember", json=body).status_code == 400
    assert not r.test.calls


def kept(*changes, said="周末带爸妈吃什么？我妈不吃辣", known=()):
    body = {"said": said, "known": [{"id": k} for k in known]}
    return scope.learned(body, json.dumps({"changes": list(changes)}, ensure_ascii=False))["changes"]


def test_only_what_the_user_said_is_kept():
    assert kept(change()) and kept(change(quote="我妈 不吃辣。"))
    assert not kept(change(quote="我妈不吃鱼"))                      # not their words
    assert not kept(change(quote="")) and not kept(change(quote="辣")) and not kept(change(quote=None))
    assert not kept(change(text="")) and not kept(change(text="很" * 301)) and not kept(change(op="delete"))
    assert not kept(change(op="change", id="mem9"), known=["mem1"])    # a memory it was never shown
    assert kept(change(op="change", id="mem1"), known=["mem1"])[0]["id"] == "mem1"
    gone = kept({"op": "forget", "id": "mem1", "quote": "我妈不吃辣", "text": "x"}, known=["mem1"])
    assert gone[0]["op"] == "forget" and gone[0]["text"] == ""
    assert len(kept(*[change()] * 19)) == 10
    assert kept(change(kind="boss", when="火锅", private="yes"))[0] == {
        "op": "add", "id": "", "text": "妈妈不吃辣", "kind": "other", "when": [], "private": False}


@pytest.mark.parametrize("reply, count", [
    ("", 0), ("nothing", 0), ("[]", 0), ('{"changes": {}}', 0), ('{"changes": ["x", 1, null]}', 0), ("{" * 5000, 0),
    ('```json\n{"changes": [{"op": "add", "text": "Has a cat", "quote": "my cat"},]}\n```', 1)])
def test_a_reply_that_is_not_json_changes_nothing(reply, count):  # noqa: F811
    assert len(scope.learned({"said": "Feeding my cat"}, reply)["changes"]) == count


def test_messages_of_earlier_chats_are_read_together(paid):  # noqa: F811
    r, c = paid
    body = {"task": "chats", "today": "2026-12-23 Wednesday", "known": [{"id": "mem1", "day": "2026-05-01", "text": "住在杭州"}],
            "said": [{"day": "2026-01-02", "text": "我妈不吃辣，去哪吃"}, {"day": "2026-08-15", "text": "我在苏州上班，" + "很" * 700}]}
    assert c.post("/v1/remember", json=body).status_code == 402                       # Max only, like the rest of it
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": r.time.time() + 9e6})
    reply(r, {"changes": [change(), change(op="change", id="mem1", text="住在苏州", quote="我在苏州上班"), change(quote="辣，去哪吃我在苏州")]})
    found = c.post("/v1/remember", json=body).json()["changes"]
    assert [(x["op"], x["at"]) for x in found] == [("add", 0), ("change", 1)]            # a quote is from one message
    model, sent = r.test.calls[-1]
    facts = json.loads(sent["contents"][0]["parts"][0]["text"])
    assert model == r.HAIKU and facts["said"][0] == body["said"][0] and len(facts["said"][1]["text"]) == 600
    assert "at most 20" in sent["systemInstruction"]["parts"][0]["text"]
    assert c.get("/v1/me").json()["points_used"] == 0
