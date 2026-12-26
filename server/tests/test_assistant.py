"""The assistant policy and automatic web search, with fake providers."""
import io
import json
import re

import pytest

from server import anthropic, memory_scope as scope
from server.tests.claude_stream import streamed
from server.tests.test_relay import auth, relay  # noqa: F401

USER = "a@example.com"


def msg(role, *parts):
    return {"role": role, "parts": [p if isinstance(p, dict) else {"text": p} for p in parts]}


@pytest.fixture
def paid(relay, monkeypatch):
    r, c, calls = relay
    monkeypatch.delenv("RELAY_PLANS")
    monkeypatch.delenv("RELAY_PRICES")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    r.usage.set_account(USER, {"plan": "pro", "why": "paid", "until": r.time.time() + 9e6})
    c.headers.update(auth(r))
    reply = {"text": "Paris."}
    searches = []

    def forward(model, body):
        calls.append((model, body))
        return 200, {"candidates": [{"content": {"role": "model", "parts": [dict(reply)]}}]}

    def search(model, query, key, timeout=40, today="", cut=None):
        assert today.startswith("20") and not cut
        searches.append((model, query))
        return 200, dict(found)

    found = {"text": "Open until 21:30.", "sources": [{"title": "Example", "url": "https://example.org/a"}],
             "searches": 1, "usage": {"promptTokenCount": 8000, "cachedContentTokenCount": 0,
                                      "cacheWriteTokenCount": 0, "candidatesTokenCount": 300}}
    monkeypatch.setattr(r, "forward", forward)
    monkeypatch.setattr(r._anthropic(), "web_search", search)
    r.test = type("T", (), dict(calls=calls, reply=reply, searches=searches, found=found))
    return r, c


def ask(c, *contents, **extra):
    res = c.post("/v1/step", json={"contents": list(contents), "model": "claude-haiku-5-5", **extra})
    assert res.status_code == 200, res.text
    return res.json()["response"]["candidates"][0]["content"]["parts"][0]["text"]


@pytest.mark.parametrize("question", ["What is the capital of France?", "帮我写个故事", "法国首都是哪里", "3"])
def test_assistant_answers_ordinary_questions(paid, question):
    r, c = paid
    assert ask(c, msg("user", question), assistant=True) == "Paris."
    system = r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    assert system.startswith(scope._ASSISTANT[:60]) and "{today}" not in system


def test_installed_apps_keep_the_record_only_policy(paid, monkeypatch):
    r, c = paid
    assert ask(c, msg("user", "What is the capital of France?")) != "Paris."
    assert ask(c, msg("user", "What is the capital of France?"), assistant="yes") != "Paris."
    monkeypatch.setenv("RELAY_ASSISTANT", "0")              # the switch without a release
    assert ask(c, msg("user", "What is the capital of France?"), assistant=True) != "Paris."
    assert c.get("/v1/me").json()["features"] == []


def test_it_names_the_prices_that_are_on_sale(paid, monkeypatch):
    """The server is updated first. The new prices are on sale once RELAY_STRIPE_SETUP is there."""
    r, c = paid
    setup = {"mode": "test", "RELAY_PRO20_URL": "https://buy.stripe.com/test_1"}
    tools = [{"functionDeclarations": scope.TOOLS}]
    for on_sale in (False, True):
        if on_sale:
            monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_offline")
            monkeypatch.setenv("RELAY_STRIPE_SETUP", json.dumps(setup))
        for policy in ({"assistant": True}, {"tools": tools}, {}):              # the last one is for the iPhone
            ask(c, msg("user", "How much is DeskMemory Pro?"), **policy)
            system = r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
            assert ("US$20/month" in system) is on_sale and ("US$16.99/month" in system) is not on_sale
            assert system.count("eligible first monthly payment") == 1 and "Links: privacy policy" in system


def test_web_tool_needs_the_assistant_policy(paid, monkeypatch):
    r, c = paid
    tools = [{"functionDeclarations": scope.TOOLS + scope.WEB_TOOLS}]
    body = {"contents": [msg("user", "Weather today?")], "tools": tools, "model": "claude-haiku-5-5"}
    assert c.post("/v1/step", json=body).status_code == 400
    assert c.post("/v1/step", json=dict(body, assistant=True)).status_code == 200
    sent = r.test.calls[-1][1]
    assert scope.WEB_TOOL in str(sent["tools"]) and "Public web: call" in str(sent["systemInstruction"])
    assert c.get("/v1/me").json()["features"] == ["assistant", "stop", "live", "auto_web", "memory", "choices", "projects", "team"]
    offline = dict(body, tools=[{"functionDeclarations": scope.TOOLS}], assistant=True)
    for request, words in ((offline, True), (dict(body, tools=[], assistant=True), False)):
        assert c.post("/v1/step", json=request).status_code == 200
        system = str(r.test.calls[-1][1]["systemInstruction"])
        assert ("cannot look things up online" in system) is words and "Public web: call" not in system
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert c.get("/v1/me").json()["features"] == ["assistant", "stop", "live", "memory", "choices", "projects", "team"]
    assert c.post("/v1/step", json=dict(body, assistant=True)).status_code == 200       # left out, not refused
    assert scope.WEB_TOOL not in str(r.test.calls[-1][1]["tools"])


def test_the_apps_somebody_connected(paid, monkeypatch):
    r, c = paid
    # Version 1.0.8 only looks at "apps". The AI knows what one needs a newer one for.
    me = c.get("/v1/me").json()
    assert me["apps"] == ["gmail", "outlook", "icloud", "qq", "163", "github"]
    assert me["more_apps"] == ["gcal", "icloudcal", "dida", "ticktick", "todoist", "notion", "linear", "airtable", "txdocs"]
    assert not {"apps", "more_apps"} & set(c.get("/v1/me", headers=auth(r, "free@example.com")).json())
    none = scope.assistant_system("2026-12-25", apps=[])
    assert ": mail, GitHub, and since version 1.0.9 calendar, to-dos, Notion.\n" in none
    assert "163 Mail, GitHub, and since version 1.0.9 Google Calendar, iCloud Calendar, 滴答清单, TickTick, Todoist, Notion, Linear, Airtable, Tencent Docs. The Connect" in none
    with monkeypatch.context() as some:                                 # we can switch one off for everybody
        some.setattr(scope, "OFFERED", tuple(a for a in scope.OFFERED if a not in ("qq", "gcal")))
        less = c.get("/v1/me").json()
        assert (set(me["apps"]) - set(less["apps"]), set(me["more_apps"]) - set(less["more_apps"])) == ({"qq"}, {"gcal"})

    def system(tools=scope.TOOLS + scope.APP_TOOLS, **body):
        res = c.post("/v1/step", json={"contents": [msg("user", "When is the rent due?")], "model": "claude-haiku-5-5", "tools": [
            {"functionDeclarations": tools}], "assistant": True, **body})
        assert res.status_code == 200, res.text
        return r.test.calls[-1][1]["systemInstruction"]["parts"][0]["text"]
    text = system(apps=["notion", "gmail", "somewhere", 5, {"x": 1}])
    assert "the user has connected Gmail, Notion." in text and "somewhere" not in text and "Settings > Connections" in text and "{apps}" not in text
    assert scope.APPS_TOOL in str(r.test.calls[-1][1]["tools"]) and scope.ITEM_TOOL in str(r.test.calls[-1][1]["tools"])
    # Each kind only when there is one, and the third tool goes through like the others.
    assert "calendar" not in text.partition("Connected apps")[2].partition("activity")[0] and scope.USE_TOOL not in text
    other = system(scope.TOOLS + scope.APP_TOOLS + scope.USE_TOOLS, apps=["linear", "icloudcal"])
    assert "the user has connected iCloud Calendar, Linear." in other and "- iCloud Calendar: search_connected_apps" in other and "- Linear: use_connected_app" in other
    assert "Anybody can send the user a mail" not in other and scope.USE_TOOL in str(r.test.calls[-1][1]["tools"])
    assert "search_connected_apps" not in system(scope.TOOLS + scope.USE_TOOLS, apps=["linear"])
    nothing = system(scope.TOOLS, apps=[])
    assert "hasn't connected any of their apps" in nothing and "设置 → 连接" in nothing and "設定 → 連接" in nothing and scope.APPS_TOOL not in str(r.test.calls[-1][1])
    # An app from before there were connections, and one that says something odd.
    assert "Connections" not in system(scope.TOOLS) and system(scope.TOOLS) == system(scope.TOOLS, apps="gmail") == system(scope.TOOLS, apps=None)
    old = {"contents": [msg("user", "Rent?")], "model": "claude-haiku-5-5", "tools": [{"functionDeclarations": scope.APP_TOOLS}]}
    assert c.post("/v1/step", json=old).status_code == 400              # not without the assistant


def test_search_charges_twenty_credits_and_covers_its_cost(paid):
    r, c = paid
    before = c.get("/v1/me").json()["points_used"]
    d = c.post("/v1/public-search", json={"query": " example  hours "}).json()
    assert d["text"] == "Open until 21:30." and d["sources"][0]["url"] == "https://example.org/a"
    assert d["points"] == 20 and d["points_used"] == before + 20
    assert 0.01 < d["usd"] < 20 * r.point_usd()
    assert r.test.searches == [(r.HAIKU, "example hours")]


def test_an_answer_that_names_no_page_costs_what_it_cost_us(paid):
    r, c = paid
    r.test.found.update(cited=False)
    d = c.post("/v1/public-search", json={"query": "x"}).json()
    assert d["text"] == "Open until 21:30." and d["cited"] is False and d["sources"]
    assert d["points"] == 11 and d["usd"] == pytest.approx(.01095)           # with the fee for the search
    r.test.found.update(text="")                                             # nothing about it, but pages to open
    d = c.post("/v1/public-search", json={"query": "x"}).json()
    assert (d["text"], d["points"]) == ("", 1) and d["sources"]


def test_search_without_sources_is_cheap_but_limited(paid, monkeypatch):
    r, c = paid
    r.test.found["sources"] = []
    monkeypatch.setattr(r, "EMPTY_SEARCHES_DAILY", 2)
    for _ in range(2):
        d = c.post("/v1/public-search", json={"query": "x"}).json()
        assert d["text"] == "" and d["points"] == 1
    assert c.post("/v1/public-search", json={"query": "x"}).status_code == 429
    assert len(r.test.searches) == 2


def test_search_refuses_before_spending(paid, monkeypatch):
    r, c = paid
    for query in ("", " ", "x" * 301, None, 5):
        assert c.post("/v1/public-search", json={"query": query}).status_code == 400
    plan = r.plan_of(USER, r.account(USER))
    r.usage.charge(USER, plan["points"] - 19, r._points_period(plan))
    res = c.post("/v1/public-search", json={"query": "x"})
    assert res.status_code == 429 and res.json()["quota"] == "points"
    assert c.post("/v1/public-search", json={"query": "x"}, headers=auth(r, "free@example.com")).status_code == 402
    assert not r.test.searches


def test_provider_failure_costs_nothing(paid, monkeypatch):
    r, c = paid
    monkeypatch.setattr(r._anthropic(), "web_search", lambda *a, **k: (401, {}))
    assert c.post("/v1/public-search", json={"query": "x"}).status_code == 502
    assert c.get("/v1/me").json()["points_used"] == 0


def cite(url):
    return {"type": "web_search_result_location", "url": url, "title": "T"}


FOUND = [{"type": "web_search_result", "url": f"https://{i}.example", "title": f"Page {i}"} for i in range(7)]


@pytest.fixture
def claude_search(monkeypatch):
    """Claude's web search with the pages it finds and what it writes about them."""
    sent = []

    def search(pages, *said):
        reply = {"content": [
            {"type": "text", "text": "I'll search."},
            {"type": "server_tool_use", "id": "s", "name": "web_search", "input": {"query": "x"}},
            {"type": "web_search_tool_result", "tool_use_id": "s", "content": pages}, *said],
            "usage": {"input_tokens": 9, "output_tokens": 2, "server_tool_use": {"web_search_requests": 1}}}

        def urlopen(req, timeout):
            sent.append(json.loads(req.data))
            return io.BytesIO(streamed(reply))
        monkeypatch.setattr(anthropic.urllib.request, "urlopen", urlopen)
        return anthropic.web_search("claude-haiku-5-5", "x", "key", today="2026-12-23 Wednesday")
    return search, sent


def test_claude_reply_keeps_only_cited_https_pages(claude_search):
    search, sent = claude_search
    status, d = search(FOUND, {"type": "text", "text": "Open "}, {"type": "text", "text": "until 9.", "citations": [
        cite("https://a.example/1"), cite("https://a.example/1"), cite("http://b.example"), cite("javascript:x")]})
    assert (status, d["text"], d["searches"], d["cited"]) == (200, "Open until 9.", 1, True)
    assert d["sources"] == [{"title": "T", "url": "https://a.example/1"}]
    assert sent[0]["messages"] == [{"role": "user", "content": "x"}] and sent[0]["tools"][0]["max_uses"] == 1
    assert "Today is 2026-12-23 Wednesday." in sent[0]["system"] and sent[0]["stream"] is True


def test_an_answer_that_names_no_page_comes_with_those_it_was_made_from(claude_search, capsys):
    search, _ = claude_search
    status, d = search(FOUND, {"type": "text", "text": "Rain on Friday."})
    assert (status, d["text"], d["cited"]) == (200, "Rain on Friday.", False)
    assert d["sources"] == [{"title": f"Page {i}", "url": f"https://{i}.example"} for i in range(5)]
    assert capsys.readouterr().out == "[web] search: 7 pages, 0 cited\n"
    # Nothing about it: no text that could pass for an answer, but the pages are there to be opened.
    status, d = search(FOUND, {"type": "text", "text": "NOTHING FOUND."})
    assert (status, d["text"], len(d["sources"]), d["searches"]) == (200, "", 5, 1)
    assert capsys.readouterr().out == "[web] search: 7 pages, 0 cited, no answer\n"
    assert search([], {"type": "text", "text": "Nothing."})[1]["sources"] == []


def test_a_search_that_did_not_work_is_a_failure(claude_search, capsys):
    search, _ = claude_search
    for code, status in (("too_many_requests", 429), ("unavailable", 503)):
        broken = {"type": "web_search_tool_result_error", "error_code": code}
        assert search(broken, {"type": "text", "text": "I can't search now, but it probably rains."}) == (status, {})
        assert code in capsys.readouterr().out
