"""An answer the app can follow while the AI writes it, with a stand-in for Claude and for Gemini."""
import asyncio
import io
import json
import threading

import pytest

from server import anthropic, memory_scope as scope
from server.tests.claude_stream import Connection, events, lines
from server.tests.test_assistant import USER, msg, paid  # noqa: F401
from server.tests.test_long_chats import SONNET
from server.tests.test_relay import relay  # noqa: F401
from server.tests.test_stop import claude, step, used  # noqa: F401

TEXT = "周二上午你在写给 Dana 的报价单，下午和林晓雨通了电话。"
THOUGHT = {"type": "thinking", "thinking": "Looking at Tuesday\n", "signature": "s"}
LOOKUP = {"type": "tool_use", "id": "t", "name": "search_screen", "input": {"query": "Dana"}}
DAY = {"purpose": "diary", "diary_task": "day",
       "contents": [msg("user", json.dumps({"day": "2026-12-22", "activities": [], "promise_candidates": []}))]}


def said(*blocks):
    return list(events({"content": blocks, "usage": {"input_tokens": 3000, "output_tokens": 200}}))


def pieces(*texts):
    """An answer of Gemini, as it arrives."""
    return [{"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}}], "usageMetadata": {"promptTokenCount": 900}}
            for t in texts] + [{"candidates": [{"content": {"role": "model", "parts": [{"text": ""}]}, "finishReason": "STOP"}],
                                "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 60}}]


def told(res):
    """What the app heard on the way, and the reply."""
    assert res.status_code == 200, res.text
    *way, reply = res.text.splitlines()
    return [json.loads(line)["live"] for line in way], json.loads(reply)


def shown(d):
    return "".join(p.get("text", "") for p in d["response"]["candidates"][0]["content"]["parts"])


def words(heard):
    return "".join(event.get("text", "") for event in heard)


@pytest.fixture
def both(claude, monkeypatch):  # noqa: F811
    """The connections to Claude from test_stop, and the ones to Gemini."""
    r, c = claude
    to_claude, r.gemini, r.asked = anthropic.urllib.request.urlopen, [], []

    def urlopen(req, timeout):
        r.asked.append(req)
        return io.BytesIO(lines(*r.gemini.pop(0))) if "googleapis" in req.full_url else to_claude(req, timeout)
    monkeypatch.setattr(anthropic.urllib.request, "urlopen", urlopen)
    return r, c


def test_the_app_hears_what_claude_thinks_about_and_what_it_writes(both, monkeypatch):
    r, c = both
    assert "live" in c.get("/v1/me").json()["features"]
    r.connections += [said(THOUGHT, {"type": "text", "text": TEXT})] * 3
    heard, d = told(step(c, live=True))
    assert heard[:3] == [{"title": "Looking at Tuesday"}, {"now": "writing"}, {"text": TEXT[:9]}]
    assert words(heard) == shown(d) == TEXT and d["points"] == used(r) > 0
    assert json.loads(r.asked[-1].data)["thinking"]["display"] == "titles"
    assert anthropic.TITLES in r.asked[-1].get_header("Anthropic-beta")
    # An app that doesn't ask for it gets what it always got, and so does everybody once it is switched off.
    for off in (False, True):
        if off:
            monkeypatch.setenv("RELAY_LIVE", "0")
            assert "live" not in c.get("/v1/me").json()["features"]
        heard, d = told(step(c, **({"live": True} if off else {})))
        assert not heard and shown(d) == TEXT
        assert "display" not in json.loads(r.asked[-1].data)["thinking"]
        assert anthropic.TITLES not in r.asked[-1].get_header("Anthropic-beta")


def test_words_before_a_search_are_not_the_answer(both):
    r, c = both
    r.connections.append(said({"type": "text", "text": "Let me look."}, LOOKUP))
    heard, d = told(step(c, live=True))
    assert heard == [{"now": "writing"}, {"text": "Let me lo"}, {"text": "ok."}, {"again": True}]
    assert d["response"]["candidates"][0]["content"]["parts"][-1]["functionCall"]["name"] == "search_screen"
    # What it says before it lets the user choose is.
    r.connections.append(said({"type": "text", "text": "Rain."}, dict(LOOKUP, name=scope.ASK_TOOL)))
    assert told(step(c, live=True, tools=[{"functionDeclarations": scope.TOOLS + scope.ASK_TOOLS}]))[0] == [
        {"now": "writing"}, {"text": "Rain."}]


def test_the_stand_in_begins_again(both):
    r, c = both
    r.connections.append([*said({"type": "text", "text": TEXT})[:5], {"type": "error", "error": {"type": "overloaded_error"}}])
    r.gemini.append(pieces("换了", "一个模型来答。"))
    heard, d = told(step(c, live=True))
    assert heard == [{"now": "writing"}, {"text": TEXT[:9]}, {"text": TEXT[9:18]}, {"again": True},
                     {"now": "writing"}, {"text": "换了"}, {"text": "一个模型来答。"}]
    assert shown(d) == "换了一个模型来答。" and d["model"] == r.STAND_IN[SONNET]
    assert r.asked[-1].full_url.endswith(f"/{d['model']}:streamGenerateContent?alt=sse")
    assert not {"live", "options"} & set(json.loads(r.asked[-1].data))


def test_no_words_go_ahead_that_the_points_may_not_cover(both):
    """The answer could still be held back then, and the app shows what it costs instead."""
    r, c = both
    plan = r.plan_of(USER, r.account(USER))
    r.usage.charge(USER, plan["points"] - 3, r._points_period(plan))
    r.connections += [said(THOUGHT, {"type": "text", "text": TEXT})] * 2
    heard, d = told(step(c, live=True))
    assert heard == [{"title": "Looking at Tuesday"}, {"now": "writing"}] and TEXT not in str(d)
    r.usage.charge(USER, 3000, "credits-bought")
    assert words(told(step(c, live=True))[0]) == TEXT


def test_a_summary_comes_word_by_word(both, monkeypatch):
    r, c = both
    day = ('{"day": "2026-12-22", "summary": "You wrote', ' a quote."}')
    r.gemini += [[{"error": {"code": 503, "message": "busy"}}], pieces(*day)[:2], pieces(*day)]
    for status in (503, 504):                                   # it failed, it broke off: neither is a run
        heard, d = told(c.post("/v1/step", json=dict(DAY, live=True)))
        assert d["status"] == status and "response" not in d and r.usage.used(USER, r.diary_day()) == 0
    assert words(heard) == "".join(day)
    heard, d = told(c.post("/v1/step", json=dict(DAY, live=True)))
    assert heard == [{"now": "writing"}, {"text": day[0]}, {"text": day[1]}] and shown(d) == "".join(day)
    assert d["diary_used"] == 1 and d["points"] == 0
    # What can be known before the AI is asked still comes as a status.
    assert c.post("/v1/step", json=dict(DAY, live=True)).status_code == 409

    # The app is gone: the summary is finished all the same, as it always was.
    async def gone(work, user, name):
        cut = anthropic.Cut()
        cut.set()
        return work(cut, lambda event: None)
    monkeypatch.setattr(r, "_kept_alive", gone)
    r.gemini.append(pieces("{}"))
    d = c.post("/v1/step", json=dict(DAY, live=True, diary_task="week")).json()
    assert d["diary_used"] == 2 and shown(d) == "{}"


def test_a_question_that_calls_itself_a_summary_shows_nothing_early(both):
    """The server may still replace that answer."""
    r, c = both
    r.gemini.append(pieces("The capital is Paris."))
    heard, d = told(c.post("/v1/step", json=dict(DAY, live=True, contents=[msg("user", "What is the capital of France?")])))
    assert heard == [{"now": "writing"}] and "Paris" not in shown(d)


def test_geminis_pieces_become_one_answer(relay):  # noqa: F811
    r, heard = relay[0], []

    def whole(*sent, **more):
        heard.clear()
        return r._gemini_live(io.BytesIO(lines(*sent)), 9, heard.append)
    status, d = whole(*pieces("One", " two"))
    assert (status, d["usageMetadata"]) == (200, {"promptTokenCount": 900, "candidatesTokenCount": 60})
    assert d["candidates"] == [{"content": {"role": "model", "parts": [{"text": "One two"}]}, "finishReason": "STOP"}]
    assert heard == [{"again": True}, {"text": "One"}, {"text": " two"}]
    # A signature stays with the part it came with, and Gemini wants it back that way.
    parts = [{"text": "Let me look."}, {"functionCall": {"name": "find_files", "args": {}}, "thoughtSignature": "a"},
             {"text": "", "thoughtSignature": "b"}]
    _, d = whole(*({"candidates": [{"content": {"role": "model", "parts": [p]}, "finishReason": "STOP"}]} for p in parts))
    assert d["candidates"][0]["content"]["parts"] == parts and heard[-1] == {"call": "find_files"}
    assert whole({"promptFeedback": {"blockReason": "SAFETY"}})[1]["promptFeedback"] == {"blockReason": "SAFETY"}
    # It says nothing more, and nobody waits for it for ever.
    silent = Connection(*pieces("One")[:1])
    assert r._gemini_live(silent, .1, heard.append)[0] == 504 and silent.hung_up


def test_the_words_leave_while_the_ai_still_writes(relay):  # noqa: F811
    r, arrived, chunks = relay[0], threading.Event(), []

    def work(cut, tell):
        tell({"text": "One"})
        assert arrived.wait(20)
        return {"points": 1}

    async def app():
        async for chunk in (await r._kept_alive(work, USER, "")).body_iterator:
            chunks.append(json.loads(chunk))
            arrived.set()
    asyncio.run(app())
    assert chunks == [{"live": {"text": "One"}}, {"points": 1}]
