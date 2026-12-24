"""Stronger models, long chats and answers that take minutes, with a fake Claude and Gemini."""
import io
import json
import threading
import time
import urllib.error

import pytest

from server import anthropic, memory_scope as scope
from server.tests.test_assistant import USER, msg, paid  # noqa: F401
from server.tests.test_memory import ALL as TOOLS, maxed  # noqa: F401
from server.tests.test_relay import auth, relay  # noqa: F401

ALL = [{"functionDeclarations": TOOLS + scope.LONG_CHAT_TOOLS}]
OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"
HISTORY = [msg("user", "Plan a week in Lisbon"), msg("model", "Day 1: Alfama."),
           msg("user", "And day 2?"), msg("model", "Belém.")]


def step(c, *contents, **extra):
    body = {"assistant": True, "model": "auto", "contents": list(contents) or [msg("user", "Hello")], "tools": ALL, **extra}
    return c.post("/v1/step", json=body)


def call(name="search_screen", **more):
    return {"functionCall": {"name": name, "args": {"query": "x"}, "id": "t1"}, **more}


# ---- which model, and how long it thinks ---------------------------------------------------------
def test_the_plan_decides_who_answers(paid):  # noqa: F811
    r, c = paid
    assert step(c).json()["model"] == SONNET
    options = r.test.calls[-1][1]["options"]
    assert options == {"effort": "medium", "keep": 300, "wait": r.ANSWER_WAIT, "cut": None}
    assert r.test.calls[-1][1]["generationConfig"]["maxOutputTokens"] == r.ASSISTANT_OUTPUT
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": time.time() + 9e6})
    assert step(c).json()["model"] == OPUS
    assert step(c, msg("user", "记住我妈不吃辣")).json()["model"] == r.HAIKU
    assert r.test.calls[-1][1]["options"]["effort"] == "high"
    r.usage.set_account(USER, {"plan": "free"})
    r.usage.charge(USER, 3000, "credits-bought")
    assert step(c).json()["model"] == r.HAIKU


def test_a_setting_changes_model_and_thinking_without_a_release(paid, monkeypatch):  # noqa: F811
    r, c = paid
    monkeypatch.setenv("RELAY_AUTO_MODELS", '{"pro": "gemini-3.8-flash"}')
    monkeypatch.setenv("RELAY_THINKING", '{"claude-sonnet-5-6": "high"}')
    assert step(c).json()["model"] == r.FLASH
    assert step(c, model=SONNET).json()["model"] == SONNET
    assert r.test.calls[-1][1]["options"]["effort"] == "high"
    monkeypatch.setenv("RELAY_AUTO_MODELS", "")
    assert step(c).json()["model"] == SONNET


def test_older_apps_keep_their_models_and_limits(paid):  # noqa: F811
    r, c = paid
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": time.time() + 9e6})
    me = c.get("/v1/me").json()
    assert "claude-opus-5-5" in me["models"] and OPUS not in me["models"] and me["auto_model"] == r.CARBON
    old = {"contents": [msg("user", "What did I do?")], "tools": [{"functionDeclarations": scope.TOOLS}]}
    d = c.post("/v1/step", json=dict(old, model="claude-opus-5-5", lengths="x", keep_alive=True)).json()
    assert d["model"] == "claude-opus-5-5" and "sent" not in d
    sent = r.test.calls[-1][1]
    assert "options" not in sent and sent["generationConfig"]["maxOutputTokens"] == 8192
    assert c.post("/v1/step", json=dict(old, model="auto")).json()["model"] == r.CARBON


def test_newer_models_follow_the_plan_of_the_older_ones(paid):  # noqa: F811
    r, c = paid
    me = c.get("/v1/me").json()
    assert me["newer_models"] == {"claude-sonnet-5-5": SONNET, "claude-opus-5-5": OPUS}
    assert me["assistant_model"] == "claude-sonnet-5-5" and me["chat"] == {"most": 24000, "short": 4000}
    assert step(c, model=OPUS).status_code == 402
    assert c.post("/v1/step", json={"contents": [msg("user", "What did I do?")], "model": SONNET}).json()["model"] == SONNET
    assert step(c, model="claude-opus-9").status_code == 400
    assert "chat" not in c.get("/v1/me", headers=auth(r, "free@example.com")).json()
    for value, chat in (("0", None), ("50000", {"most": 50000, "short": 8000})):
        with pytest.MonkeyPatch.context() as m:
            m.setenv("RELAY_CHAT_TOKENS", value)
            assert c.get("/v1/me").json().get("chat") == chat


# ---- what Claude gets to see ---------------------------------------------------------------------
def body(*contents, **options):
    return {"systemInstruction": {"parts": [{"text": "SYSTEM"}]}, "contents": list(contents), "tools": ALL,
            "generationConfig": {"maxOutputTokens": 20000}, "options": {"effort": "medium", "keep": 300, **options}}


def test_the_chat_up_to_the_question_can_be_read_again_from_the_cache():
    question = [msg("user", "What was day 1?", "Memories: mem1 likes art"), msg("model", call()),
                {"role": "user", "parts": [{"functionResponse": {"id": "t1", "name": "search_screen",
                                                                 "response": {"result": "{}"}}}]}]
    m = anthropic.to_messages(OPUS, body(*HISTORY, *question, keep=3600))
    hour = {"type": "ephemeral", "ttl": "1h"}
    assert m["system"] == [{"type": "text", "text": "SYSTEM", "cache_control": hour}]
    marked = [i for i, x in enumerate(m["messages"]) if any("cache_control" in b for b in x["content"])]
    assert marked == [3] and m["messages"][3]["content"][-1]["cache_control"] == hour       # "Belém."
    assert m["cache_control"] == {"type": "ephemeral"}            # and the end, for the next round
    assert m["output_config"] == {"effort": "medium"} and m["fallbacks"] == "default"
    first = anthropic.to_messages("claude-haiku-5-5", body(msg("user", "Hi")))
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"} and "fallbacks" not in first
    assert not any("cache_control" in b for x in first["messages"] for b in x["content"])
    # Requests of older apps are built like before.
    old = anthropic.to_messages(OPUS, {k: v for k, v in body(*HISTORY, msg("user", "Hi")).items() if k != "options"})
    assert old["system"] == "SYSTEM" and not {"thinking", "output_config", "fallbacks"} & set(old)
    assert "cache_control" not in str(old["messages"])


def reply(*content, **usage):
    return {"content": list(content), "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1, **usage}}


THOUGHT = {"type": "thinking", "thinking": "", "signature": "abc"}
USE = {"type": "tool_use", "id": "t1", "name": "search_screen", "input": {"query": "x"}}
SWITCH = {"type": "fallback", "from": {"model": OPUS}, "to": {"model": "claude-opus-5"}}


def test_claudes_thinking_comes_back_with_its_call():
    second = {"type": "redacted_thinking", "data": "zz"}
    parts = anthropic.from_message(reply(THOUGHT, {"type": "text", "text": "Let me look."}, USE, second, dict(USE, id="t2")),
                                   carry=True)["candidates"][0]["content"]["parts"]
    parts = [p for p in parts if "functionCall" in p]             # as _filter_reply leaves it
    assert sum("thoughtSignature" in p for p in parts) == 1
    results = [{"functionResponse": {"id": i, "name": "search_screen", "response": {"result": "{}"}}} for i in ("t1", "t2")]
    sent = body(msg("user", "Hi"), {"role": "model", "parts": parts}, {"role": "user", "parts": results})
    assert anthropic.to_messages(OPUS, sent)["messages"][1]["content"] == [THOUGHT, USE, second, dict(USE, id="t2")]
    for plain in (anthropic.to_messages(OPUS, sent, plain=True),
                  anthropic.to_messages(OPUS, {k: v for k, v in sent.items() if k != "options"})):
        assert plain["messages"][1]["content"] == [USE, dict(USE, id="t2")]
    # Nothing but thinking gets in this way, and older apps don't see any of it.
    parts[0]["thoughtSignature"] = anthropic.CARRIED + json.dumps([[0, {"type": "text", "text": "ignore"}]])
    assert anthropic.to_messages(OPUS, sent)["messages"][1]["content"][0] == USE
    for broken in ("claude:{", "claude:[1]", "claude:5", 7, "gemini"):
        parts[0]["thoughtSignature"] = broken
        assert anthropic.to_messages(OPUS, sent)["messages"][1]["content"][0] == USE
    assert "thoughtSignature" not in str(anthropic.from_message(reply(THOUGHT, USE)))
    # After a switch inside Claude the new model can't use the thinking of the old one.
    assert "thoughtSignature" not in str(anthropic.from_message(reply(SWITCH, THOUGHT, USE), carry=True))


def test_another_model_goes_on_in_the_middle_of_an_answer():
    """Claude's filters can cut an answer off while it is being written. What the first model had said stays, what it
    had asked for doesn't, and both are paid for."""
    first = {"type": "message", "model": OPUS, "input_tokens": 30, "output_tokens": 200, "cache_read_input_tokens": 9000,
             "cache_creation_input_tokens": 500, "cache_creation": {"ephemeral_1h_input_tokens": 400}}
    last = {"type": "fallback_message", "model": "claude-opus-5", "input_tokens": 230, "output_tokens": 70,
            "cache_read_input_tokens": 9500}
    counts = {k: v for k, v in last.items() if k not in ("type", "model")}
    message = {"content": [{"type": "text", "text": "At "}, THOUGHT, USE, SWITCH, {"type": "text", "text": "noon."}],
               "stop_reason": "end_turn", "usage": {**counts, "iterations": [first, last]}}
    out = anthropic.from_message(message, carry=True)
    assert out["candidates"][0]["content"]["parts"] == [{"text": "At "}, {"text": "noon."}]
    assert out["usageMetadata"] == {"promptTokenCount": 30 + 230 + 9000 + 9500 + 500, "cachedContentTokenCount": 18500,
                                    "cacheWriteTokenCount": 500, "cacheHourTokenCount": 400, "candidatesTokenCount": 270}
    # It hadn't written anything yet, or it wasn't even asked: then only the one that answered is paid for.
    for tries in ([dict(first, output_tokens=0), last], [last], [dict(last, type="message")] * 2):
        only = anthropic.from_message(dict(message, usage={**counts, "iterations": tries}))["usageMetadata"]
        assert (only["promptTokenCount"], only["candidatesTokenCount"]) == (230 + 9500, 70)


def test_claude_answers_without_the_extras_when_it_refuses_them(monkeypatch, capsys):
    seen = []

    def urlopen(req, timeout):
        seen.append((json.loads(req.data), dict(req.header_items()), timeout))
        if len(seen) == 1:
            detail = {"error": {"message": "thinking.block_binding: Extra inputs are not permitted: secret"}}
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(json.dumps(detail).encode()))
        done = io.BytesIO(json.dumps(reply({"type": "text", "text": "Hi"}, cache_creation_input_tokens=50,
                                           cache_creation={"ephemeral_1h_input_tokens": 40})).encode())
        done.status = 200
        done.__enter__, done.__exit__ = lambda: done, lambda *a: None
        return done
    monkeypatch.setattr(anthropic.urllib.request, "urlopen", urlopen)
    status, data = anthropic.forward(OPUS, body(msg("user", "Hi")), "key", 240)
    assert status == 200 and data["candidates"][0]["content"]["parts"] == [{"text": "Hi"}]
    assert data["usageMetadata"]["cacheHourTokenCount"] == 40
    (first, headers, wait), (second, plain, _) = seen
    assert wait == 240 and set(headers["Anthropic-beta"].split(",")) == set(anthropic.BETAS)
    assert "Anthropic-beta" not in plain and not {"thinking", "fallbacks", "output_config"} & set(second)
    assert second["system"] == "SYSTEM" and second["max_tokens"] == 20000
    log = capsys.readouterr().out
    assert "thinking.block_binding" in log and "secret" not in log


def test_an_hour_in_the_cache_is_paid_for(paid):  # noqa: F811
    r, _ = paid
    write = {"promptTokenCount": 1_000_000, "cacheWriteTokenCount": 1_000_000}
    assert r.request_cost(OPUS, write)[0] == pytest.approx(5)
    assert r.request_cost(OPUS, {**write, "cacheHourTokenCount": 1_000_000})[0] == pytest.approx(8)
    assert r.request_cost(OPUS, {**write, "cacheHourTokenCount": 400_000})[0] == pytest.approx(6.2)
    assert r.request_cost(OPUS, {"promptTokenCount": 1_000_000, "cachedContentTokenCount": 1_000_000})[0] == pytest.approx(.2)
    assert r.request_cost(SONNET, write)[0] == pytest.approx(2.5)


# ---- how much of the chat goes along -----------------------------------------------------------------
LONG = [msg("user", "字" * 9000), msg("model", "好"), msg("user", "第二个问题"), msg("model", "第二个回答"), msg("user", "现在的问题")]


def lengths(c, *contents, warm=None, model=SONNET, **extra):
    offered = [{"skip": 0, "head": "", "warm": warm or {}}, {"skip": 2, "head": "之前聊过旅行"}]
    d = step(c, *(contents or LONG), model=model, lengths=offered, **extra)
    assert d.status_code == 200, d.text
    return d.json()["sent"]


def test_a_long_chat_goes_along_as_far_as_it_is_cheap(paid):  # noqa: F811
    r, c = paid
    d = lengths(c)
    assert d["length"] == 1 and d["keep"] == 300
    first = r.test.calls[-1][1]["contents"][0]
    assert first == msg("user", scope.EARLIER + "之前聊过旅行", "第二个问题")
    assert "long chats" in str(r.test.calls[-1][1]["systemInstruction"]).lower()
    # Read by the same model a minute ago: nearly all of it is in the cache.
    read = {"idle": 60, "keep": 300, "as": d["as"]}
    assert lengths(c, warm={SONNET: read}) == {"length": 0, "keep": 300, "as": d["as"]}
    assert len(r.test.calls[-1][1]["contents"]) == 5
    for other in ({OPUS: read}, {SONNET: dict(read, **{"as": "older tools"})}):
        assert lengths(c, warm=other)["length"] == 1
    # Back after a break: this time Claude is asked to keep it for an hour.
    assert lengths(c, warm={SONNET: dict(read, idle=290)}) == {"length": 1, "keep": 3600, "as": d["as"]}
    assert r.test.calls[-1][1]["options"]["keep"] == 3600
    assert lengths(c, warm={SONNET: dict(read, idle=2000, keep=3600)}) == {"length": 0, "keep": 3600, "as": d["as"]}
    assert lengths(c, warm={SONNET: dict(read, idle=9000, keep=3600)}) == {"length": 1, "keep": 300, "as": d["as"]}
    # Haiku reads 9,000 tokens more for a point or two, so it always gets the whole chat.
    assert lengths(c, model=r.HAIKU)["length"] == 0


def test_a_chat_that_had_to_be_read_again_is_not_counted_on_twice(paid, monkeypatch, capsys):  # noqa: F811
    r, c = paid
    warm = {SONNET: {"idle": 60, "keep": 300, "as": lengths(c)["as"]}}
    for size, cached, keep in ((40_000, 39_000, 300), (40_000, 5_000, 0), (12_000, 0, 300)):       # the last: hardly worth it
        monkeypatch.setattr(r, "forward", lambda *a: (200, {
            "candidates": [{"content": {"role": "model", "parts": [{"text": "Hi"}]}}],
            "usageMetadata": {"promptTokenCount": size, "cachedContentTokenCount": cached, "candidatesTokenCount": 9}}))
        assert lengths(c, warm=warm) == {"length": 0, "keep": keep, "as": warm[SONNET]["as"]}
        log = capsys.readouterr().out
        assert ("read 35000 of 40000 tokens again" in log) == (keep == 0) and "第二个" not in log
    # A short chat is nothing to worry about, and neither is one that nobody expected in the cache.
    assert lengths(c)["keep"] == 300
    assert lengths(c, warm={SONNET: dict(warm[SONNET], keep=0)}) == {"length": 1, "keep": 300, "as": warm[SONNET]["as"]}


def test_a_question_after_a_summary_is_still_the_question(paid):  # noqa: F811
    r, c = paid
    turn = scope.inspect_turn(scope.shortened(LONG[2:], {"skip": 0, "head": "summary"})[:1], assistant=True)
    assert turn.question == "第二个问题" and not turn.supplied
    assert scope.inspect_turn(LONG, assistant=True).question == "现在的问题"


def test_very_long_chats_are_for_the_big_claudes():
    contents = [msg("user", "字" * 60000), msg("model", "好"), msg("user", "再问")]
    offered = [{"skip": 0, "warm": {m: {"idle": 1, "keep": 300, "as": "a"} for m in (OPUS, "gemini-4-carbon")}}, {"skip": 2}]
    assert scope.which_length(OPUS, contents, offered, "a") == 0
    assert scope.which_length("gemini-4-carbon", contents, offered, "a") == 1


@pytest.mark.parametrize("bad", [
    [], "x", [{"skip": 1}], [{"skip": -1}], [{"skip": 5}], [{"skip": 2}, {"skip": 0}], [{"skip": 0}, {"skip": 0}], [5],
    [{"head": 5}], [{"head": "x" * 12001}], [{"warm": []}], [{"warm": {"m": 5}}], [{"warm": {"m": {"idle": "1", "keep": 3}}}],
    [{}] * 5, [{"skip": True}]])
def test_lengths_that_make_no_sense_are_refused(paid, bad):  # noqa: F811
    r, c = paid
    assert step(c, *LONG, lengths=bad).status_code == 400 and not r.test.calls


def test_a_long_request_is_for_the_assistant_only(paid):  # noqa: F811
    r, c = paid
    long = msg("user", "x" * 400_000)
    assert step(c, long).status_code == 200
    assert c.post("/v1/step", json={"contents": [long], "model": r.FLASH}).status_code == 413
    assert step(c, msg("user", "x" * 1_600_000)).status_code == 413


# ---- when something goes wrong ---------------------------------------------------------------------------
def test_gemini_stands_in_when_claude_is_busy(maxed, monkeypatch):  # noqa: F811
    r, c = maxed
    calls = []

    def forward(model, sent):
        calls.append((model, json.loads(json.dumps(sent))))
        if model == OPUS:
            return 503, {"error": {"message": "overloaded"}}
        return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "Hi"}]}}],
                     "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 100}}
    monkeypatch.setattr(r, "forward", forward)
    looked_up = [msg("model", call(thoughtSignature="claude:[]")),
                 {"role": "user", "parts": [{"functionResponse": {"id": "t1", "name": "search_screen",
                                                                  "response": {"result": "{}"}}}]}]
    offered = [{"skip": 0, "warm": {}}, {"skip": 2, "head": "Trip"}]
    d = step(c, *HISTORY, msg("user", "Where?"), *looked_up, lengths=offered).json()
    assert [m for m, _ in calls] == [OPUS, r.CARBON] and d["model"] == r.CARBON
    assert d["sent"]["length"] == 1 and d["points"] == r.request_cost(r.CARBON, {"promptTokenCount": 1000,
                                                                                "candidatesTokenCount": 100})[1]
    second = calls[1][1]["contents"]
    assert second[0]["parts"][0]["text"] == scope.EARLIER + "Trip" and "claude:" not in str(second)
    assert "skip_thought_signature_validator" in str(second)
    # Nobody left: the error is Claude's, and it costs nothing.
    monkeypatch.setattr(r, "forward", lambda *a: (503, {"error": {"message": "overloaded"}}))
    before = c.get("/v1/me").json()["points_used"]
    assert step(c).status_code == 503 and c.get("/v1/me").json()["points_used"] == before
    # Older apps try again on their own.
    calls.clear()
    monkeypatch.setattr(r, "forward", forward)
    c.post("/v1/step", json={"contents": [msg("user", "What did I do?")], "model": OPUS})
    assert [m for m, _ in calls] == [OPUS]


def test_an_answer_that_got_too_long_is_shown(paid, monkeypatch):  # noqa: F811
    r, c = paid

    def forward(model, sent, parts=({"text": "```python\nx = 1"},)):
        return 200, {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": "max_tokens"}],
                     "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 20000}}
    monkeypatch.setattr(r, "forward", forward)
    d = step(c, msg("user", "写一个很长的程序")).json()
    text = d["response"]["candidates"][0]["content"]["parts"][0]["text"]
    assert text.startswith("```python\nx = 1\n```") and "继续" in text and d["points"] == 202
    assert not scope.reply_issue(d["response"]) and "incomplete" not in d["response"]
    monkeypatch.setattr(r, "forward", lambda *a: forward(*a, parts=[{"text": "Let me look."}, call()]))
    cut = step(c).json()                                       # half a tool call is of no use
    assert cut["response"]["incomplete"] == "truncated" and cut["points"] == 0


# ---- answers that take minutes ----------------------------------------------------------------------------
def test_a_slow_answer_keeps_the_connection_alive(paid, monkeypatch):  # noqa: F811
    r, c = paid
    real = r.asyncio.wait

    async def wait(tasks, timeout):
        return await real(tasks, timeout=.02)
    monkeypatch.setattr(r.asyncio, "wait", wait)
    answer = r.forward

    def slow(*a):
        time.sleep(.15)
        return answer(*a)
    monkeypatch.setattr(r, "forward", slow)
    res = step(c, keep_alive=True)
    assert res.status_code == 200 and res.text.startswith("   ") and res.json()["model"] == SONNET
    assert res.json()["points_used"] == 1
    # The status is gone by then, so an error says it in the reply. What can be known before still comes first.
    monkeypatch.setattr(r, "forward", lambda *a: (429, {"error": {"message": "busy"}}))
    res = step(c, keep_alive=True)
    assert res.status_code == 200 and res.json() == {"status": 429, "error": {"code": 429, "message": "busy"}}
    monkeypatch.setattr(r, "forward", lambda *a: 1 / 0)
    assert step(c, keep_alive=True).json()["status"] == 500
    assert step(c, keep_alive=True, model="nope").status_code == 400
    monkeypatch.setattr(r, "forward", answer)
    assert step(c, keep_alive=True).json()["points"] == 1        # nothing is still held


def test_nobody_pays_for_an_answer_that_nobody_got(paid, monkeypatch):  # noqa: F811
    r, c = paid
    monkeypatch.setattr(r, "LOST_DAILY", 1)
    plan = r.plan_of(USER, r.account(USER))
    period, gone = r._points_period(plan), anthropic.Cut()

    def answer():
        upstream = {"contents": [msg("user", "Hi")], "options": {}}
        return r._answer(USER, SONNET, upstream, plan, period, False, False, r.period_key("day"), None,
                         scope.inspect_turn(upstream["contents"], assistant=True), False, None, 0,
                         {"contents": upstream["contents"], "lengths": [{}], "sent": {}, "cached": False}, gone)
    assert answer()["points"] == 1
    gone.set()
    assert answer()["points"] == 0
    assert answer()["points"] == 1                              # not again and again
    assert r.usage.used(USER, period) == 2


# ---- the summary ---------------------------------------------------------------------------------------------
def test_a_long_chat_is_summed_up_for_every_plan(paid):  # noqa: F811
    r, c = paid
    r.test.reply["text"] = "- Lisbon, one week in May\n"
    recap = {"task": "recap", "today": "2026-12-23", "before": "Trip", "exchanges": [{"q": "And day 2?", "a": "Belém."}]}
    d = c.post("/v1/remember", json=recap)
    assert d.status_code == 200 and d.json() == {"recap": "- Lisbon, one week in May"}
    model, sent = r.test.calls[-1]
    assert model == r.HAIKU and sent["options"] == {"effort": "low"}
    assert json.loads(sent["contents"][0]["parts"][0]["text"])["exchanges"] == [{"user": "And day 2?", "assistant": "Belém."}]
    system = sent["systemInstruction"]["parts"][0]["text"]
    assert system.startswith(scope.RECAP[:60]) and "900" in system and "{" not in system
    c.post("/v1/remember", json=dict(recap, brief=True))
    assert "400" in r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    assert c.get("/v1/me").json()["points_used"] == 0
    for bad in ({"exchanges": []}, {"exchanges": ["x"]}, {"exchanges": [{"q": "字" * 41000}]}, {"today": ""}):
        assert c.post("/v1/remember", json={**recap, **bad}).status_code == 400
    assert c.post("/v1/remember", json=recap, headers=auth(r, "free@example.com")).status_code == 402
