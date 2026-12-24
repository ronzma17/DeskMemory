"""Letting the user choose, on the server: who may, what the AI is told, and what of its reply reaches the app."""
import pytest

from server import memory_scope as scope
from server.tests.test_assistant import msg, paid  # noqa: F401
from server.tests.test_relay import auth, relay  # noqa: F401

TOOLS = scope.TOOLS + scope.WEB_TOOLS + scope.ASK_TOOLS
TRIP = {"question": "怎么去？", "options": [{"label": "坐火车", "note": "三小时四十分", "recommended": True}, {"label": "开车", "note": "三小时"}]}
ASKED = {"functionCall": {"name": scope.ASK_TOOL, "id": "t1", "args": TRIP}}
LOOKED = {"functionCall": {"name": "search_screen", "id": "t2", "args": {"query": "火车票"}}}


@pytest.fixture
def step(paid, monkeypatch):  # noqa: F811
    r, c = paid

    def step(*parts, tools=TOOLS):
        """(the parts of the AI's reply that reach the app, what the AI got)"""
        sent = {}

        def forward(model, body):
            sent.update(body)
            return 200, {"candidates": [{"content": {"role": "model", "parts": list(parts)}}]}
        monkeypatch.setattr(r, "forward", forward)
        res = c.post("/v1/step", json={"contents": [msg("user", "周末去波特兰")], "model": "claude-haiku-5-5", "assistant": True,
                                       "tools": [{"functionDeclarations": tools}] if tools else []})
        assert res.status_code == 200, res.text
        return res.json()["response"]["candidates"][0]["content"]["parts"], sent
    return step


def test_the_ai_is_told_when_to_ask_only_if_it_can(step):
    _, sent = step({"text": "好"})
    assert scope._ASSISTANT_CHOICES in sent["systemInstruction"]["parts"][0]["text"] and scope.ASK_TOOL in str(sent["tools"])
    for tools in (scope.TOOLS, None):                         # an app from before, and the last round
        assert "ask_user" not in str(step({"text": "好"}, tools=tools)[1])


def test_only_the_assistant_may_ask(paid):  # noqa: F811
    r, c = paid
    body = {"contents": [msg("user", "你好")], "tools": [{"functionDeclarations": TOOLS}], "model": "claude-haiku-5-5"}
    assert c.post("/v1/step", json=body).status_code == 400
    assert "choices" in c.get("/v1/me").json()["features"]
    assert c.get("/v1/me", headers=auth(r, "free@example.com")).json()["features"] == []


def test_what_it_says_before_it_asks_is_part_of_the_answer(step):
    thought = {"text": "他没说怎么去", "thought": True}
    said = {"text": "周日转晴。"}
    assert step(thought, said, ASKED)[0] == [said, ASKED]
    assert step(said, LOOKED)[0] == [LOOKED]                   # what it says before it looks something up is not
    assert step(said, LOOKED, ASKED)[0] == [LOOKED, ASKED]     # nor when it does both: the app tells it to ask later


def test_an_answer_that_breaks_off_while_it_asks_keeps_its_text(paid):  # noqa: F811
    r, _ = paid

    def reply(*parts):
        return {"candidates": [{"content": {"parts": list(parts)}}]}
    assert r._visible(reply({"text": "周日转晴。"}, ASKED)) == "周日转晴。"
    assert r._visible(reply({"text": "我查一下。"}, LOOKED)) == r._visible(reply({"text": "x"}, ASKED, LOOKED)) == ""
