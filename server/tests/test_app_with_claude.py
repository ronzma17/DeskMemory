"""A long chat from the app through the relay to Claude, with a stand-in for Claude that refuses what the real
one refuses, keeps a prompt cache by the documented rules and ties its thinking to what came before it."""
import hashlib
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import pytest
import uvicorn

from deskmemory import addresses, ask, calendars, connect, conversation, mailbox, privacy, web
from deskmemory.store import Store
from server import anthropic, auth, memory_scope as scope  # noqa: F401 (auth keeps the clock it first sees, and that must not be ours)
from server.tests.claude_stream import Connection, events, lines, streamed
from server.tests.test_answer_live import pieces
from server.tests.test_assistant import USER, paid  # noqa: F401
from server.tests.test_relay import relay  # noqa: F401
from tests.fake_calendar import Cloud, event
from tests.fake_mail import Mail, Server, mail
from tests.fake_mcp import App, tool

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"
FIELDS = {"model", "max_tokens", "messages", "system", "tools", "cache_control", "thinking", "output_config", "fallbacks",
          "stream"}
WECHAT, FOUND = "https://mp.weixin.qq.com/s/Ab3dEfGh1jKlMn0pQrStUv", "https://news.example.com/a"


class Refused(Exception):
    pass


class Claude:
    def __init__(self, clock):
        self.clock, self.cache, self.log, self.down, self.titles = clock, {}, [], [], {}
        self.hold, self.held = 0, []           # the next answer pauses after that many events, until it gets the rest

    def __call__(self, body, headers):
        try:
            return 200, self.answer(body, headers)
        except Refused as e:
            return 400, {"error": {"message": str(e)}}

    # ---- what a request must look like
    def check(self, body, headers):
        if unknown := set(body) - FIELDS:
            raise Refused(f"{sorted(unknown)[0]}: Extra inputs are not permitted")
        betas = headers.get("anthropic-beta", "")
        if "fallbacks" in body and ("server-side-fallback" not in betas or "haiku" in body["model"]):
            raise Refused("fallbacks: not available")
        if "block_binding" in body.get("thinking", {}) and "thinking-binding-controls" not in betas:
            raise Refused("thinking.block_binding: Extra inputs are not permitted")
        if body.get("thinking", {}).get("display") == "titles" and not (body.get("stream") and "thinking-display-titles" in betas):
            raise Refused("thinking.display: Input should be 'summarized' or 'omitted'")
        role, calls = "assistant", set()
        for m in body["messages"]:
            if m["role"] == role or not m["content"]:
                raise Refused("messages: roles must alternate")
            role = m["role"]
            results = {b["tool_use_id"] for b in m["content"] if b["type"] == "tool_result"}
            if results != calls:
                raise Refused("messages: tool_use without tool_result")
            calls = {b["id"] for b in m["content"] if b["type"] == "tool_use"}
            if any(b["type"] == "text" and not b["text"].strip() for b in m["content"]):
                raise Refused("messages: text content blocks must be non-empty")
        if role != "user":
            raise Refused("messages: the last one must be the user's")

    @staticmethod
    def name(*prefix):
        return hashlib.sha256(json.dumps(prefix).encode()).hexdigest()

    # ---- the prompt cache
    def read(self, body):
        """(tokens from the cache, written for 5 minutes, written for an hour, neither)"""
        blocks = [("tool", t, None) for t in body.get("tools", [])]
        system = body.get("system", [])
        blocks += [("system", {k: v for k, v in b.items() if k != "cache_control"}, b.get("cache_control"))
                   for b in ([{"type": "text", "text": system}] if isinstance(system, str) else system)]
        blocks += [(b["type"], [m["role"], {k: v for k, v in b.items() if k != "cache_control"}], b.get("cache_control"))
                   for m in body["messages"] for b in m["content"]]
        marks = {i: 3600 if mark.get("ttl") == "1h" else 300 for i, (*_, mark) in enumerate(blocks) if mark}
        if "cache_control" in body:
            if marks.get(len(blocks) - 1, 300) != 300:
                raise Refused("cache_control: another ttl on the last block")
            marks[len(blocks) - 1] = 300
        if len(marks) > 4:
            raise Refused("A maximum of 4 blocks with cache_control may be provided")
        if list(marks.values()) != sorted(marks.values(), reverse=True):
            raise Refused("a ttl='1h' cache_control block must not come after a ttl='5m' cache_control block")
        names, sizes, places, prefix = [], [], [], self.name(body["model"])
        for i, (kind, block, _) in enumerate(blocks):
            prefix = self.name(prefix, block, body.get("output_config") if kind not in ("tool", "system") else None)
            names.append(prefix)
            sizes.append(round(1.55 * scope.tokens(json.dumps(block, ensure_ascii=False))))
            same = i and kind == blocks[i - 1][0] and kind in ("tool_use", "tool_result")
            places.append((places[-1] if places else 0) + (not same))
        now, hour = self.clock.now, max((i for i, ttl in marks.items() if ttl == 3600), default=-1)
        found = -1
        for mark in marks:
            for i in range(mark, -1, -1):
                until, ttl = self.cache.get(names[i], (0, 0))
                if places[mark] - places[i] > 20:
                    break
                if until > now and (ttl == 3600 or i >= hour):
                    found = max(found, i)
                    self.cache[names[i]] = (now + ttl, ttl)
                    break
        for mark, ttl in marks.items():
            if mark > found and sum(sizes[:mark + 1]) >= 512:
                self.cache[names[mark]] = (now + ttl, ttl)
        last = max(marks, default=-1)
        return (sum(sizes[:found + 1]), sum(sizes[max(found, hour) + 1:last + 1]), sum(sizes[found + 1:hour + 1]),
                sum(sizes[max(found, last) + 1:]))

    # ---- its thinking
    def thoughts(self, body):
        """Drop what doesn't belong to this conversation, or refuse it."""
        dropped, before = 0, [body.get("system") and "system", body.get("tools")]
        strict = body.get("thinking", {}).get("block_binding", {}).get("prefix_mismatch_behavior") != "drop_block"
        for m in body["messages"]:
            for b in list(m["content"]):
                if b["type"] == "thinking" and b["thinking"] != self.titles.get(b["signature"], ""):
                    raise Refused("thinking blocks cannot be modified")
                if b["type"] == "thinking" and b["signature"] != self.name(body["model"], before):
                    if strict:
                        raise Refused("thinking: signature does not match")
                    m["content"].remove(b)
                    dropped += 1
                    continue
                before.append({k: v for k, v in b.items() if k != "cache_control"})
        self.before = before
        return dropped

    def answer(self, body, headers):
        self.check(body, headers)
        dropped = self.thoughts(body)
        read, five, hour, plain = self.read(body)
        content = self.say(body)
        if any(b["type"] == "tool_use" for b in content):
            signature = self.name(body["model"], self.before)
            if body["thinking"].get("display") == "titles":
                self.titles[signature] = "Looking for the invoice\n"
            content.insert(0, {"type": "thinking", "thinking": self.titles.get(signature, ""), "signature": signature})
        self.log.append({"model": body["model"], "read": read, "five": five, "hour": hour, "plain": plain, "dropped": dropped,
                         "messages": body["messages"], "tools": [t["name"] for t in body.get("tools", [])],
                         "system": body.get("system")})
        return {"content": content, "stop_reason": "tool_use" if content[0]["type"] == "thinking" else "end_turn",
                "usage": {"input_tokens": plain, "cache_read_input_tokens": read, "cache_creation_input_tokens": five + hour,
                          "cache_creation": {"ephemeral_1h_input_tokens": hour, "ephemeral_5m_input_tokens": five},
                          "output_tokens": 500}}

    def say(self, body):
        system, last = str(body.get("system")), body["messages"][-1]["content"]
        words = "\n".join(b["text"] for b in last if b["type"] == "text")
        if "You keep the summary" in system:
            said = json.loads(words)
            numbers = re.findall(r"第(\d+)题", said["before"] + str(said["exchanges"]))
            return [{"type": "text", "text": "摘要：说到第" + max(numbers, key=int) + "题。"}]
        rounds = sum(b["type"] == "tool_result" for m in body["messages"][-20:] for b in m["content"])
        question = next((b["text"] for m in reversed(body["messages"]) if m["role"] == "user"
                         for b in m["content"] if b["type"] == "text" and "题" in b["text"] and "摘要" not in b["text"]), "")
        wanted = re.search(r"查(\d+)次", question)
        if wanted and rounds < int(wanted[1]) and "Stop searching now" not in words:
            tools = re.findall(r"用(\w+)(?:=(\{.*?\}))?", question)                  # one for each round
            tool, value = tools[min(rounds, len(tools) - 1)] if tools else ("search_screen", "")
            args = json.loads(value) if value else {"query": f"发票 {rounds}"}
            return [{"type": "tool_use", "id": f"t{len(self.log)}", "name": tool, "input": args}]
        return [{"type": "text", "text": "回答：" + "这是一个有内容的回答。" * 60}]


def gemini(body):
    """The stand-in when Claude is busy. It takes a tool call only with the trace of who made it."""
    for m in body["contents"]:
        if calls := [p for p in m["parts"] if "functionCall" in p]:
            if not calls[0].get("thoughtSignature"):
                return 400, {"error": {"message": "Function call is missing a thought_signature"}}
    size = round(1.1 * scope.tokens(json.dumps(body, ensure_ascii=False)))
    return 200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "回答：换了一个模型来答。"}]}, "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": size, "candidatesTokenCount": 300}}


def online(body, log):
    """Claude's web search and its web fetch. It opens only what stands in the message."""
    tool, said = body["tools"][0], body["messages"][0]["content"]
    log.append((tool["name"], said))
    if tool["name"] == "web_search":
        cite = [{"type": "web_search_result_location", "url": u, "title": "搜到的"} for u in (FOUND, WECHAT)]
        return streamed({"content": [{"type": "text", "text": "搜到两篇。", "citations": cite}], "usage": {
            "input_tokens": 9000, "output_tokens": 300, "server_tool_use": {"web_search_requests": 1}}})
    url = re.search(r"https?://\S+", said)[0]
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 700, "output_tokens": 1}}},
              {"type": "content_block_start", "content_block": {"type": "web_fetch_tool_result", "content": {
                  "type": "web_fetch_result", "url": url, "content": {"type": "document", "title": "网页标题"}}}},
              {"type": "content_block_start", "content_block": {"type": "text", "text": ""}},
              {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "网页说九点开始。"}},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"input_tokens": 9000, "output_tokens": 200}},
              {"type": "message_stop"}]
    return lines(*events)


class Clock:
    now = datetime.now().replace(hour=9, minute=0).timestamp()      # the AI is told the date, and no test runs past midnight


@pytest.fixture
def world(paid, tmp_path, monkeypatch):  # noqa: F811
    r, c = paid
    monkeypatch.undo()                                       # the real forward() again, down to the connection
    clock = Clock()
    claude, web_log = Claude(clock), []
    for name, value in {"RELAY_SECRET": "test-secret-test-secret", "ANTHROPIC_API_KEY": "test", "GEMINI_API_KEY": "test",
                        "RELAY_WELCOME_DAYS": "0"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(scope, "OFFERED", tuple(scope.APPS))             # also what nobody has tried with a real account yet
    r.usage = r.Usage(str(tmp_path / "relay.db"))
    token = r.mint(USER)

    def reply(req, status, content, headers=None):
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "", headers or {}, io.BytesIO(content))
        done = io.BytesIO(content)
        done.status = 200
        return done

    def urlopen(req, timeout=0):
        if req.full_url.startswith("http://relay"):
            res = c.request(req.get_method(), req.full_url.removeprefix("http://relay"), headers=dict(req.header_items()),
                            content=req.data)
            return reply(req, res.status_code, res.content, res.headers)
        if "googleapis" in req.full_url:
            status, data = gemini(json.loads(req.data))
            return reply(req, status, lines(data) if ":stream" in req.full_url else json.dumps(data).encode())
        if req.full_url == anthropic.URL + "/count_tokens":
            return reply(req, 200, json.dumps({"input_tokens": scope.tokens(str(json.loads(req.data)["messages"]))}).encode())
        assert req.full_url == anthropic.URL, req.full_url
        if "max_uses" in str(json.loads(req.data).get("tools")):              # its web search and web fetch
            return reply(req, 200, online(json.loads(req.data), web_log))
        if claude.down and claude.down.pop(0):
            return reply(req, 529, b'{"error": {"message": "overloaded"}}')
        body = json.loads(req.data)
        status, data = claude(body, {k.lower(): v for k, v in req.header_items()})
        if claude.hold and body.get("tools") and status == 200:
            sent, claude.hold, n = list(events(data)), 0, claude.hold
            claude.held.append(Connection(*sent[:n]))
            claude.held[-1].more = sent[n:]
            return claude.held[-1]
        return reply(req, status, streamed(data) if status == 200 and body.get("stream") else json.dumps(data).encode())
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(time, "time", lambda: clock.now)
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: token)
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay", ai_relay_url="http://relay"))
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)), threads=True)
    api = web.Api(store, tmp_path)
    monkeypatch.setattr(api.memory, "wake", lambda **kw: None)          # the test says when it works

    def plan(name):
        r.usage.set_account(USER, {"plan": name, "why": "paid", "until": clock.now + 9e6})

    def say(question, wait=40, chat="c", **more):
        clock.now += wait
        claude.log.clear()
        out = api.ask(question, chat, interactive=True, **more)
        out["log"] = [x for x in claude.log]
        api.memory.summaries()
        return out
    api.r, api.c, api.claude, api.clock, api.plan, api.say, api.web_log = r, c, claude, clock, plan, say, web_log
    plan("max")
    yield api
    api.memory.close()
    api.team.close()
    store.close()


def read_again(entry):
    """How many tokens Claude had to read at full price or more."""
    return entry["five"] + entry["hour"] + entry["plain"]


def asked(out):
    """The requests for the answer, without the ones for the summary."""
    return [x for x in out["log"] if x["tools"]]


def words(entry):
    """What one request showed Claude of the chat."""
    return "\n".join(b.get("text", "") for m in entry["messages"] for b in m["content"])


def test_a_long_chat_goes_along_whole_and_is_read_only_once(world):
    points = []
    for i in range(1, 61):
        out = world.say(f"第{i}题，查2次发票" if i % 5 == 0 else f"第{i}题")
        assert "error" not in out and out["model"] == OPUS, out
        points.append(out["points"])
        for round, entry in enumerate(asked(out)):
            assert not entry["dropped"]                                  # its thinking stays valid
            assert "第1题" in words(entry) and f"第{i}题" in words(entry)
            assert i == 1 or read_again(entry) < 1500, (i, round, entry)
        assert len(asked(out)) == (3 if i % 5 == 0 else 1)
    assert max(points) < 90 and sum(points) / 60 < 40                    # 60 exchanges cost hardly more than ten


def test_a_chat_longer_than_the_plan_goes_on_with_a_summary(world):
    world.plan("pro")
    summed, most = [], 0
    for i in range(1, 101):
        out = world.say(f"第{i}题")
        assert "error" not in out and out["model"] == SONNET
        entry, = asked(out)
        text = words(entry)
        most = max(most, scope.tokens(text))
        if "第1题" not in text:
            summed.append(i)
            told, first = (int(n) for n in re.findall(r"第(\d+)题", text)[:2])
            assert text.startswith(scope.EARLIER) and first == told + 1      # nothing is missing in between
    assert 20 < summed[0] < 50 and summed == list(range(summed[0], 101)) and most < 26_000
    # What is no longer in front of it can be looked up, word for word.
    out = world.say('第101题，查1次，用search_this_chat={"query": "第3题"}')
    found = json.dumps(asked(out)[1]["messages"][-1], ensure_ascii=False)
    assert '第3题' in found and "error" not in out


def test_after_a_break_the_short_chat_is_enough(world):
    for i in range(1, 51):
        world.say(f"第{i}题")
    whole = world.say("第51题")
    assert "第1题" in words(asked(whole)[0]) and whole["points"] < 40
    out = world.say("第52题", wait=3 * 3600)                               # nothing of it is in the cache any more
    entry, = asked(out)
    assert "第1题" not in words(entry) and scope.EARLIER in words(entry) and out["points"] < 150
    assert entry["hour"] == 0
    out = world.say("第53题", wait=30 * 60)                                # back after half an hour: worth an hour in the cache
    assert asked(out)[0]["hour"] > 5000
    out = world.say("第54题", wait=50 * 60)
    assert asked(out)[0]["read"] > 5000 and out["points"] < 40


def test_what_was_attached_stays_with_the_chat(world):
    world.say("第1题", attach={"name": "合同.txt", "text": "甲方：林小雨\n房租每月 4200 元\n卡号 4111 1111 1111 1111"})
    for i in range(2, 14):
        out = world.say(f"第{i}题")
    text = words(asked(out)[0])
    assert "[Attached file: 合同.txt]" in text and "4200" in text and "4111" not in text
    assert "4200" not in json.dumps(world.chat_get("c"), ensure_ascii=False)       # the page has no use for it


def test_a_cache_that_forgets_costs_one_dear_question(world, capsys):
    for i in range(1, 61):
        world.say(f"第{i}题")
    world.claude.cache.clear()                                           # Anthropic promises nothing
    dear = world.say("第61题")
    assert dear["points"] > 300 and "prompt cache" in capsys.readouterr().out
    out = world.say("第62题")
    assert "第1题" not in words(asked(out)[0]) and out["points"] < 150
    assert world.say("第63题")["points"] < 40


def test_another_model_answers_while_claude_is_busy(world):
    for i in range(1, 41):
        world.say(f"第{i}题")
    world.claude.down = [True] * 20
    out = world.say("第41题")
    assert "error" not in out and out["model"].startswith("gemini-") and out["points"] < 90
    # Claude gives up in the middle of a question: the other one reads what this question began with.
    world.claude.down = [False] + [True] * 20
    out = world.say("第42题，查2次发票")
    assert "error" not in out and out["model"].startswith("gemini-") and out["points"] < 250
    # Later it goes on where it was, with the whole chat still in its cache.
    world.claude.down = []
    out = world.say("第43题")
    assert out["model"] == OPUS and "第1题" in words(asked(out)[0]) and out["points"] < 60
    assert "换了一个模型来答" in words(asked(out)[0])


def test_with_a_point_pack_the_whole_chat_goes_along_even_after_a_break(world):
    world.r.usage.set_account(USER, {"plan": "free"})
    world.r.add_credits(USER, 5000)
    for i in range(1, 31):
        out = world.say(f"第{i}题", wait=2 * 3600 if i % 10 == 0 else 45)
        assert "error" not in out and out["model"] == "claude-haiku-5-5"
        assert "第1题" in words(asked(out)[0]) and out["points"] <= 8        # reading it again costs hardly anything


def test_a_memory_that_comes_up_later_keeps_its_tools(world):
    from deskmemory import memories
    for i in range(1, 11):
        world.say(f"第{i}题")
    memories.add(world.store, "用户对花生过敏", source="manual")
    out = world.say("第11题，周五和妈妈吃饭订哪家？我对花生过敏")
    assert "花生" in str(asked(out)[0]["messages"][-1]) and "recall_memories" in asked(out)[0]["tools"]
    for i in range(12, 16):                                             # nothing to remember here, but the tools stay
        out = world.say(f"第{i}题")
        assert "recall_memories" in asked(out)[0]["tools"] and read_again(asked(out)[0]) < 1500


def test_a_link_is_read_and_the_chat_goes_on_from_the_cache(world):
    name = addresses.hide(WECHAT)
    call = 'open_web_page={"url": "%s", "look_for": "几点开始"}'
    for i in range(1, 6):
        world.say(f"第{i}题")
    before = world.c.get("/v1/me", headers={"Authorization": f"Bearer {world.r.mint(USER)}"}).json()["points_used"]
    out = world.say(f"第6题，查1次，用{call % name} {WECHAT}", web="auto")
    first, second = asked(out)
    assert "error" not in out and WECHAT not in str(first["messages"]) and name in str(first["messages"])
    assert world.web_log == [("web_fetch", f"Address: {WECHAT}\nQuestion: 几点开始")]          # nothing of the chat
    assert "网页说九点开始" in str(second["messages"][-1]) and read_again(second) < 1500
    assert out["web"] == [{"page": WECHAT, "query": "几点开始", "sites": [{"title": "网页标题", "url": WECHAT}]}]
    after = world.c.get("/v1/me", headers={"Authorization": f"Bearer {world.r.mint(USER)}"}).json()["points_used"]
    assert out["points"] == after - before                                  # with the five Credits for the page
    # The next question finds all of this in the cache, and the page can be read again.
    out = world.say(f"第7题，查1次，用{call.replace('几点', '哪里') % name}", web="auto")
    entry = asked(out)[0]
    assert read_again(entry) < 1500 and name in words(entry) and WECHAT not in words(entry)
    assert world.web_log[-1] == ("web_fetch", f"Address: {WECHAT}\nQuestion: 哪里开始")
    # What a search found in one question can be opened in a later one.
    out = world.say('第8题，查1次，用search_public_web={"query": "发布会"}', web="auto")
    assert [s["url"] for s in out["web"][0]["sites"]] == [FOUND, WECHAT] and FOUND in str(asked(out)[1]["messages"][-1])
    world.say("第9题", web="auto")
    out = world.say(f"第10题，查1次，用{call % FOUND}", web="auto")
    assert out["web"][0]["page"] == FOUND and FOUND in words(asked(out)[0]) and read_again(asked(out)[0]) < 1500


# ---- the user's connected apps -------------------------------------------------------------------------------------
@pytest.fixture
def mailbox_of(world, monkeypatch):
    """Connects a mailbox the way the settings page does. The mails in it, and its id."""
    text = "Mia 你好，房租请在 1 月 5 号之前转给我，一共 1450 元。我的卡号是 4111 1111 1111 1111。\n"
    mails = [Mail(11, mail("房东 陈先生 <chen@example.com>", "一月的房租", text + "详情：https://pay.example.com/r/" + "a1B2" * 30, world.clock.now - 86400)),
             Mail(12, mail("Omar Reyes <omar@example.com>", "Lunch", "Friday?", world.clock.now - 3600))]
    server = Server("gmail", {"INBOX": ("", mails), "[Gmail]/All Mail": ("\\All", mails)})
    monkeypatch.setattr(mailbox, "_open", server.connect)
    out = world.connect({"action": "add", "source": "gmail", "address": "mia@example.com", "password": "secret-key"})
    yield server, out["connected"][0]["id"]
    server.close()


def test_a_question_that_a_mail_answers(world, mailbox_of):
    server, id = mailbox_of
    item, search = connect._name(id, "7.11.[Gmail]/All Mail"), '用search_connected_apps={"query": "房租"}'
    world.say("第1题")
    out = world.say(f'第2题，查2次，{search}，再用read_connected_item={{"id": "{item}"}}')
    first, second, third = asked(out)
    assert "error" not in out and "the user has connected Gmail." in str(first["system"]) and "Settings > Connections" in str(first["system"])
    assert {"search_connected_apps", "read_connected_item"} <= set(first["tools"])
    found, read = (json.loads(x["messages"][-1]["content"][0]["content"]) for x in (second, third))
    assert [x["id"] for x in found["results"]] == [item] and found["results"][0]["from"] == "房东 陈先生 <chen@example.com>"
    assert "1450 元" in read["text"] and "4111" not in str(second) + str(third) and "a1B2a1B2" not in str(third)
    assert out["apps"] == [{"c": id, "source": "gmail", "name": "mia@example.com", "found": 1, "read": [
        {"ref": "7.11.[Gmail]/All Mail", "from": "房东 陈先生", "title": "一月的房租", "day": datetime.fromtimestamp(world.clock.now - 86440).strftime("%Y-%m-%d")}]}]
    assert world.chat_get("c")["turns"][-1]["apps"] == out["apps"] and not third["dropped"] and read_again(third) < 1500
    assert out["did"] == world.chat_get("c")["turns"][-1]["did"] == [
        {"tool": "search_connected_apps", "round": 1, "app": "gmail", "query": "房租", "found": 1},
        {"tool": "read_connected_item", "round": 2, "app": "mail", "query": "一月的房租"}]
    # The mail itself isn't kept. A click on it under the answer gets it again.
    kept = str(world.store.conn.execute("SELECT turns FROM chats").fetchone())
    assert "一月的房租" in kept and "1450" not in kept
    shown = world.connect({"action": "open", "id": id, "ref": out["apps"][0]["read"][0]["ref"]})
    assert "4111 1111 1111 1111" in shown["text"] and shown["title"] == "一月的房租"
    # The next question knows what was read, and can read it again without a search.
    out = world.say(f'第3题，查1次，用read_connected_item={{"id": "{item}"}}')
    before, after = asked(out)
    assert item in words(before) and "1450 元" in str(after["messages"][-1]) and read_again(before) < 1500
    assert out["apps"][0]["read"] and out["apps"][0]["found"] == 0


def test_a_question_that_a_calendar_and_an_app_answer(world, monkeypatch):
    """The third tool goes through the relay, and what is read again stays in the cache."""
    claude, here = urllib.request.urlopen, urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, *a, **kw: (here if "//127.0.0.1" in getattr(req, "full_url", str(req)) else claude)(req, *a, **kw))
    cloud = Cloud()
    monkeypatch.setattr(calendars, "GOOGLE", cloud.site + "calendar/ical/")
    app = App([tool("list_issues", "List issues.", query="Words"), tool("save_issue", "Change an issue.", looks=False)], {"list_issues": {"issues": [
        {"id": "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "identifier": "APP-12", "title": "Login fails", "dueDate": "2026-12-30"}]}})
    monkeypatch.setitem(connect.TOOLS, "linear", {**connect.TOOLS["linear"], "at": f"{app.site}/mcp"})
    try:
        soon = datetime.fromtimestamp(world.clock.now).replace(hour=14, minute=0, second=0, microsecond=0) + timedelta(2)
        address = cloud.google("mia@example.com", event("1", "牙医", soon), name="mia@example.com")
        assert "error" not in world.connect({"action": "add", "source": "gcal", "password": address})
        connect.add_app(world.data_dir, "linear", open_browser=app.browser())
        out = world.say(f'第1题，查3次，用search_connected_apps={{"since": "{soon:%Y-%m-%d}", "until": "{soon:%Y-%m-%d}"}}，再用use_connected_app={{"app": "Linear"}}'
                        '，再用use_connected_app={"app": "Linear", "tool": "list_issues"}')
        first, second, third, fourth = asked(out)
        assert "the user has connected Google Calendar, Linear." in str(first["system"])
        assert {"search_connected_apps", "read_connected_item", "use_connected_app"} <= set(first["tools"])
        said = [json.loads(x["messages"][-1]["content"][0]["content"]) for x in (second, third, fourth)]
        assert f"{soon:%Y-%m-%d} 14:00-15:00: 牙医" in said[0]["results"][0] and said[1]["tools"].startswith("list_issues(query? (Words))") and "save_issue" not in str(said[1])
        assert "APP-12" in said[2]["text"] and "1a2b3c4d" not in str(fourth) and read_again(fourth) < 1500
        assert [(x["source"], x["found"]) for x in out["apps"]] == [("gcal", 1), ("linear", 1)] and "牙医" not in str(out["apps"])
    finally:
        cloud.close()
        app.close()


def test_without_a_connection_only_a_word_about_it(world):
    entry, = asked(world.say("第1题"))
    assert "hasn't connected any of their apps" in entry["system"][0]["text"] and "search_connected_apps" not in entry["tools"]
    assert world.connect({"action": "list"}) == {"offer": list(connect.SOURCES), "connected": [], "job": {}}


def test_the_server_can_take_an_app_out(world, mailbox_of, monkeypatch):
    monkeypatch.setattr(scope, "OFFERED", [a for a in scope.OFFERED if a != "gmail"])
    world._me = None
    entry, = asked(world.say("第1题"))
    assert "hasn't connected" in entry["system"][0]["text"] and "search_connected_apps" not in entry["tools"]
    assert "gmail" not in world.connect({"action": "list"})["offer"]


@pytest.mark.parametrize("disconnected", [False, True])
def test_a_question_that_stops_for_credits_after_a_mail(world, mailbox_of, monkeypatch, disconnected):
    """It goes on from there later, with what it had found. Not when the mailbox was disconnected meanwhile."""
    server, id = mailbox_of
    item, real = connect._name(id, "7.11.[Gmail]/All Mail"), connect.Lookup.read

    def read(self, *args):                                              # meanwhile the Credits were used somewhere else
        world.r.usage.charge(USER, 10 ** 6, world.r._points_period(world.r.plan_of(USER, world.r.account(USER))))
        return real(self, *args)
    monkeypatch.setattr(connect.Lookup, "read", read)
    out = world.say(f'第1题，查3次，用search_connected_apps={{"query": "房租"}}，再用read_connected_item={{"id": "{item}"}}')
    assert out["paused"] and len(asked(out)) == 2
    paused, = (world.data_dir / "paused-ai").iterdir()
    assert "1450".encode() not in paused.read_bytes()                  # encrypted
    monkeypatch.setattr(connect.Lookup, "read", real)
    world.r.add_credits(USER, 5000)
    if disconnected:
        assert world.connect({"action": "disconnect", "id": id})["connected"] == [] and not paused.exists()
    logins = server.logins
    world.claude.log.clear()
    done = world.ask("", "c", interactive=True, resume_id=out["resume_id"])
    if disconnected:
        assert done == {"error": "resume_expired"} and not world.claude.log
        assert world.chat_get("c")["turns"][-1]["error"] == "resume_expired"
        return
    assert done["answer"].startswith("回答：") and [r["title"] for r in done["apps"][0]["read"]] == ["一月的房租"]
    assert "1450 元" in str(world.claude.log[0]["messages"]) and server.logins == logins + 1            # it read once more: the third round
    assert not paused.exists()


def test_stopping_while_a_mailbox_is_slow(world, mailbox_of, monkeypatch):
    server, id = mailbox_of
    begun, go_on, real = threading.Event(), threading.Event(), connect.Lookup.search

    def search(self, *args):
        begun.set()
        go_on.wait(10)
        return real(self, *args)
    monkeypatch.setattr(connect.Lookup, "search", search)
    out = {}
    thread = threading.Thread(target=lambda: out.update(world.say('第1题，查1次，用search_connected_apps={"query": "房租"}')), daemon=True)
    thread.start()
    assert begun.wait(10) and world.chat_progress("c")["stage"] == "search_gmail"
    assert world.ask_stop({"c": "c"}) == {"ok": True}
    thread.join(10)
    go_on.set()
    assert out["stopped"] and "owing" not in out and "error" not in out and out["points"] > 0


# ---- while the AI is still working on it --------------------------------------------------------------------------
@pytest.fixture
def paused(world):
    """paused(question, after): asks, and comes back when Claude has sent that many events of its answer."""
    def ask(question, after):
        out, n = {}, len(world.claude.held)
        world.claude.hold = after
        thread = threading.Thread(target=lambda: out.update(world.say(question)), daemon=True)
        thread.start()
        for _ in range(1000):
            if len(world.claude.held) > n and world.claude.held[-1].rest.empty():
                break
            threading.Event().wait(.01)
        claude = world.claude.held[-1]

        def finish(go_on=False):
            if go_on:
                claude.give(*claude.more)
            thread.join(20)
            assert not thread.is_alive()
            return out
        return claude, finish
    return ask


@pytest.fixture
def served(world, monkeypatch):
    """The server behind a real connection, so what it sends arrives while it is still at work."""
    server = uvicorn.Server(uvicorn.Config(world.r.app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        threading.Event().wait(.01)
    here = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]
    others, connect = urllib.request.urlopen, urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def urlopen(req, timeout=20):
        if not req.full_url.startswith("http://relay"):
            return others(req, timeout)
        return connect(urllib.request.Request(req.full_url.replace("http://relay", here), req.data, dict(req.header_items()),
                                              method=req.get_method()), timeout=timeout)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    yield world
    server.should_exit = True
    thread.join(20)


def seen(world, wanted):
    """What the page knows about the answer, as soon as that is there."""
    for _ in range(1000):
        if (now := world.chat_progress("c")).get(wanted):
            return now
        threading.Event().wait(.01)
    raise AssertionError(f"no {wanted}: {now}")


def test_the_page_sees_the_answer_while_claude_writes_it(served, paused):
    claude, finish = paused("第1题", 12)
    now = seen(served, "text")
    assert now["stage"] == "writing" and now["text"].startswith("回答：") and claude.more
    out = finish(go_on=True)
    assert out["answer"].startswith(now["text"]) and len(now["text"]) < 100 < len(out["answer"])
    # What it is thinking about can be seen, too.
    claude, finish = paused("第2题，查1次发票", 5)
    now = seen(served, "title")
    assert now["title"] == "Looking for the invoice" and now["stage"] == "request" and "text" not in now
    out = finish(go_on=True)
    assert "error" not in out and out["answer"].startswith("回答：") and not served.chat_progress("c")


def test_the_page_sees_a_summary_while_gemini_writes_it(served, monkeypatch):
    day, others, line = datetime.fromtimestamp(served.clock.now).strftime("%Y-%m-%d"), urllib.request.urlopen, Connection()
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=20: line if "googleapis" in req.full_url else others(req, timeout))
    for n in range(12):
        served.store.add(ts=served.clock.now + n * 60, image_path="", dhash=str(n), app="WINWORD.EXE", window_title="方案.docx - Word",
                         size=(1, 1), text=f"第{n}稿")
    written = json.dumps({"day": day, "summary": "上午在改春季活动方案，下午核对了报价。", "activities": [], "open_loops": []}, ensure_ascii=False)
    half = written.index("下午")
    out = {}
    thread = threading.Thread(target=lambda: out.update(served.today_summary(day)), daemon=True)
    thread.start()
    line.give(*pieces(written[:20], written[20:half])[:2])
    for _ in range(1000):
        if (now := served.summary_progress("day", day)).get("summary"):
            break
        threading.Event().wait(.01)
    assert now == {"summary": "上午在改春季活动方案，", "ended": False}
    line.give(*pieces(written[half:]))
    line.rest.put(b"")                         # that was all
    thread.join(20)
    assert out["summary"]["summary"] == "上午在改春季活动方案，下午核对了报价。" and served.summary_progress("day", day) == {}


def test_stopping_an_answer_that_is_on_the_page(served, paused):
    claude, finish = paused("第1题", 12)
    now = seen(served, "text")
    assert served.ask_stop({"c": "c"}) == {"ok": True}
    out = finish()
    assert out["stopped"] and out["answer"].startswith(now["text"]) and claude.hung_up and 0 < out["points"]


def spent(world):
    return world.r.usage.used(USER, world.r._points_period(world.r.plan_of(USER, world.r.account(USER))))


def test_stopping_an_answer(world, paused):
    whole = world.say("第1题")
    before = spent(world)
    claude, finish = paused("第2题", 12)
    assert world.ask_stop({"c": "c"}) == {"ok": True}
    out = finish()
    assert claude.hung_up and out["stopped"] and "error" not in out
    assert out["answer"] and whole["answer"].startswith(out["answer"]) and len(out["answer"]) < 100
    assert 0 < out["points"] < whole["points"] and spent(world) == before + out["points"] and out["model"] == OPUS
    out = world.say("第3题")
    entry, = asked(out)
    assert not entry["dropped"] and "第2题" in words(entry) and conversation.STOPPED in words(entry)
    assert out["answer"] == whole["answer"] and [bool(t.get("stopped")) for t in world.chat_get("c")["turns"]] == [False, True, False]


def test_adding_to_a_question_while_claude_looks_something_up(world, paused):
    world.say("第1题")
    claude, finish = paused("第2题，查2次发票", 3)
    assert world.ask_add({"c": "c", "text": "只要今年的", "web": "off", "attach": {"name": "单子.txt", "text": "王芳 88 元"}}) == {"ok": True}
    out = finish(go_on=True)
    assert not claude.hung_up and "error" not in out and out["answer"].startswith("回答：") and "next" not in out
    first, second, third = asked(out)
    assert "只要今年的" not in words(first)
    kinds = [b["type"] for b in second["messages"][-1]["content"]]
    assert kinds == ["tool_result", "text", "text"] and scope.ADDED + "只要今年的" in words(second) and "王芳 88 元" in words(third)
    assert not second["dropped"] and not third["dropped"] and third["read"] > read_again(third)      # and it's still in the cache
    turn = world.chat_get("c")["turns"][-1]
    assert turn["q"] == "第2题，查2次发票\n\n只要今年的" and turn["added"] == [{"q": "只要今年的", "att": "单子.txt"}]
    assert "只要今年的" in words(asked(world.say("第3题"))[0])


def test_interrupting_claude(world, paused):
    world.say("第1题")
    before = spent(world)
    claude, finish = paused("第2题", 12)
    world.ask_add({"c": "c", "text": "不对，是第5题", "web": "off"})
    assert not claude.hung_up                                            # it waits its turn
    world.ask_add({"c": "c", "text": "快点", "web": "off", "now": True})
    out = finish()
    assert claude.hung_up and "stopped" not in out and "error" not in out and out["answer"].startswith("回答：")
    _, again = asked(out)
    assert [b.get("text", "")[:len(scope.ADDED)] for b in again["messages"][-1]["content"]][-2:] == [scope.ADDED] * 2
    assert again["dropped"] == 0 and spent(world) == before + out["points"]
    assert world.chat_get("c")["turns"][-1]["q"] == "第2题\n\n不对，是第5题\n\n快点"
