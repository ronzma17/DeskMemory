"""Reading a web page for the assistant: what it costs, what is refused, and how Claude's reply is read."""
import io
import json

import pytest

from server import anthropic
from server import memory_scope as scope
from server.tests.claude_stream import lines
from server.tests.test_assistant import USER, msg, paid  # noqa: F401
from server.tests.test_relay import auth, relay  # noqa: F401

ADDRESS = "https://example.org/report.pdf"


def used(prompt=9000, answer=400):
    return {"promptTokenCount": prompt, "cachedContentTokenCount": 0, "cacheWriteTokenCount": 0,
            "candidatesTokenCount": answer}


@pytest.fixture
def pages(paid, monkeypatch):  # noqa: F811
    r, c = paid
    asked, page = [], {"text": "It opens at nine.", "sources": [{"title": "Report", "url": ADDRESS}],
                       "searches": 0, "usage": used()}

    def read(model, url, question, key, timeout=90, today="", cut=None):
        assert today.startswith("20") and not cut
        asked.append((model, url, question))
        return 200, dict(page)
    monkeypatch.setattr(r._anthropic(), "read_page", read)

    def open_page(url=ADDRESS, look_for=" opening   hours ", **extra):
        return c.post("/v1/open-page", json={"url": url, "look_for": look_for}, **extra)
    return r, c, open_page, asked, page


def test_a_page_costs_five_credits(pages):
    r, c, open_page, asked, _ = pages
    d = open_page().json()
    assert d["text"] == "It opens at nine." and d["sources"] == [{"title": "Report", "url": ADDRESS}]
    assert d["points"] == d["points_used"] == 5 and 0 < d["usd"] < 5 * r.point_usd()
    assert asked == [(r.HAIKU, ADDRESS, "opening hours")]


def test_a_long_document_is_charged_what_it_cost(pages):
    r, _, open_page, _, page = pages
    page["usage"] = used(300_000)                    # past 100,000 tokens Haiku costs five times as much
    d = open_page().json()
    assert d["usd"] == pytest.approx(.151) and d["points"] == 151


def test_a_page_that_could_not_be_read_costs_only_the_ai_and_has_no_daily_limit(pages, monkeypatch):
    r, _, open_page, asked, page = pages
    monkeypatch.setattr(r, "EMPTY_SEARCHES_DAILY", 1)
    page.update(text="", usage=used(600, 20))
    for _ in range(3):
        d = open_page().json()
        assert (d["text"], d["sources"], d["points"]) == ("", [], 1)
    assert len(asked) == 3


def test_only_public_addresses_and_short_questions(pages):
    r, c, open_page, asked, _ = pages
    for url in ("", None, 7, "example.org/a", "ftp://example.org/a", "javascript:alert(1)", "http://localhost/a",
                "http://192.168.1.1/a", "https://router.lan/a", "https://[::1]/a", "https://user:pw@example.org/a",
                "https://example.org:123456/", "https://example.org/a b", "https://example.org/人",
                "https://example.org/" + "a" * 240):
        assert open_page(url).status_code == 400, url
    for words in ("", " ", "x" * 301, None, 5):
        assert open_page(look_for=words).status_code == 400
    assert open_page(headers=auth(r, "free@example.com")).status_code == 402
    plan = r.plan_of(USER, r.account(USER))
    r.usage.charge(USER, plan["points"] - 4, r._points_period(plan))
    refused = open_page()
    assert refused.status_code == 429 and refused.json()["required_points"] == 5 and not asked


def test_our_own_failure_costs_nothing(pages, monkeypatch):
    r, c, open_page, _, _ = pages
    for status, told in ((400, 502), (401, 502), (504, 504)):
        monkeypatch.setattr(r._anthropic(), "read_page", lambda *a, **k: (status, {}))
        assert open_page().status_code == told
    assert c.get("/v1/me").json()["points_used"] == 0


def test_the_plan_says_how_much_one_question_may_look_up(paid):  # noqa: F811
    r, c = paid
    tools = [{"functionDeclarations": scope.TOOLS + scope.WEB_TOOLS + scope.PAGE_TOOLS}]

    def told(tools=tools):
        res = c.post("/v1/step", json={"contents": [msg("user", "Which phone should I buy?")], "tools": tools,
                                       "model": "claude-haiku-5-5", "assistant": True})
        assert res.status_code == 200, res.text
        return r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    assert c.get("/v1/me").json()["web"] == {"searches": 5, "pages": 5}
    assert "At most 5\nsearches for one question" in told() and "At most 5 pages for one question" in told()
    r.usage.set_account(USER, {"plan": "max", "why": "paid", "until": r.time.time() + 9e6})
    assert c.get("/v1/me").json()["web"] == {"searches": 10, "pages": 10}
    assert "At most 10\nsearches for one question" in told() and "At most 10 pages for one question" in told()
    only_search = told([{"functionDeclarations": scope.TOOLS + scope.WEB_TOOLS}])
    assert "At most 10\nsearches" in only_search and "Web pages:" not in only_search and "{" not in only_search
    assert c.get("/v1/me", headers=auth(r, "free@example.com")).json().get("web") is None


def test_lookups_leave_the_answers_their_places(paid):  # noqa: F811
    r, _ = paid
    for i in range(r.WEB_AT_ONCE):
        r.usage.lease(USER, f"web{i}", ("m", 9000, 20), web=True)
    with pytest.raises(r.HTTPException) as busy:
        r.usage.lease(USER, "one more", ("m", 9000, 20), web=True)
    assert busy.value.status_code == 503
    r.usage.lease(USER, "answer 1", ("m", 9000, 50))
    r.usage.lease(USER, "answer 2", ("m", 9000, 50))
    with pytest.raises(r.HTTPException):
        r.usage.lease(USER, "answer 3", ("m", 9000, 50))
    r.usage.lease(USER, "web0")
    r.usage.lease(USER, "one more", ("m", 9000, 20), web=True)
    with pytest.raises(r.HTTPException):                # together they never hold more than there is
        r.usage.lease(USER, "answer 1", ("m", 200, 100))


# ---- Claude's streamed reply ----

def start(block):
    return {"type": "content_block_start", "index": 1, "content_block": block}


WRITES = start({"type": "text", "text": ""})


def said(text):
    return {"type": "content_block_delta", "index": 2, "delta": {"type": "text_delta", "text": text}}


STOP = {"type": "message_stop"}
BEGIN = {"type": "message_start", "message": {"id": "m", "usage": {"input_tokens": 700, "output_tokens": 1}}}


def end(prompt, answer, reason="end_turn"):
    return {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None},
            "usage": {"input_tokens": prompt, "output_tokens": answer, "cache_read_input_tokens": None,
                      "server_tool_use": {"web_fetch_requests": 1}}}


def fetched(data, media="text/plain", kind="text"):
    return start({"type": "web_fetch_tool_result", "tool_use_id": "s", "content": {
        "type": "web_fetch_result", "url": ADDRESS, "retrieved_at": "2026-12-23T10:00:00Z", "content": {
            "type": "document", "title": "Annual report", "source": {"type": kind, "media_type": media, "data": data}}}})


@pytest.fixture
def claude(monkeypatch):
    sent = []

    def reply(*events):
        def urlopen(req, timeout):
            sent.append(json.loads(req.data))
            return io.BytesIO(lines(*events))
        monkeypatch.setattr(anthropic.urllib.request, "urlopen", urlopen)
        return anthropic.read_page("claude-haiku-5-5", ADDRESS, "opening hours", "key", today="2026-12-23 Wednesday")
    return reply, sent


def test_what_is_sent_and_read_for_a_page(claude):
    reply, sent = claude
    status, d = reply(BEGIN, WRITES, said("I'll open the page."), fetched("Open from nine."), WRITES, said("It opens "),
                      said("at nine."), end(9_100, 42), STOP)
    assert (status, d["text"], d["searches"]) == (200, "It opens at nine.", 0)
    assert d["sources"] == [{"title": "Annual report", "url": ADDRESS}]
    assert d["usage"]["promptTokenCount"] == 9_100 and d["usage"]["candidatesTokenCount"] == 42
    body = sent[0]
    assert body["messages"] == [{"role": "user", "content": f"Address: {ADDRESS}\nQuestion: opening hours"}]
    assert body["tools"][0]["max_uses"] == 1 and body["tools"][0]["max_content_tokens"] == anthropic.PAGE_TOKENS
    assert body["stream"] is True and "Today is 2026-12-23 Wednesday." in body["system"]


def test_a_large_pdf_is_never_held_in_memory(claude, monkeypatch):
    reply, _ = claude
    monkeypatch.setattr(anthropic, "LONG_LINE", 5_000)
    status, d = reply(BEGIN, fetched("JVBERi0x" * 50_000, "application/pdf", "base64"), WRITES, said("Revenue grew."),
                      end(150_000, 60), STOP)
    assert (status, d["text"]) == (200, "Revenue grew.") and d["usage"]["promptTokenCount"] == 150_000
    assert d["sources"] == [{"title": "example.org", "url": ADDRESS}]


def failed(code):
    return start({"type": "web_fetch_tool_result", "tool_use_id": "s",
                  "content": {"type": "web_fetch_tool_result_error", "error_code": code}})


@pytest.mark.parametrize("events", [
    (failed("url_not_accessible"), WRITES, said("I could not open it, but it probably says nine.")),
    (WRITES, said("It probably opens at nine.")),                                  # never opened it
    (fetched("Please enable JavaScript"), WRITES, said("UNREADABLE")),
    (fetched("Open from nine."), WRITES, said("It op"), "refusal")])
def test_no_answer_is_made_up_for_a_page_that_was_not_read(claude, events):
    reply, _ = claude
    reason = events[-1] if events[-1] == "refusal" else "end_turn"
    status, d = reply(BEGIN, *(e for e in events if e != "refusal"), end(800, 20, reason), STOP)
    assert (status, d["text"]) == (200, "") and d["usage"]["promptTokenCount"] == 800


def test_an_error_in_the_middle_is_a_failure(claude):
    reply, _ = claude
    assert reply(BEGIN, {"type": "error", "error": {"type": "overloaded_error"}})[0] == 503
    assert reply(BEGIN, {"type": "error", "error": {"type": "api_error"}})[0] == 503
    assert reply(BEGIN, {"type": "error", "error": {"type": "something_new"}})[0] == 502
    assert reply(BEGIN, fetched("Open from nine."), WRITES, said("It op"))[0] == 504              # the line went dead
