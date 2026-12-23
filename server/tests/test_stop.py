"""An answer that is stopped: Claude stops, too, and only what it has used until then is charged."""
import http.server
import io
import json
import threading
import time
import urllib.request

import pytest

from server import anthropic, memory_scope as scope
from server.tests.claude_stream import Connection, events, lines
from server.tests.test_assistant import USER, msg, paid  # noqa: F401
from server.tests.test_long_chats import ALL, SONNET
from server.tests.test_relay import auth, fake_firestore_client, relay  # noqa: F401

NAME = "0123456789abcdef" * 2
ANSWER = {"content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "字" * 900}],
          "usage": {"input_tokens": 3, "cache_read_input_tokens": 9000, "cache_creation_input_tokens": 1000, "output_tokens": 1700}}
HALF = [e for e in events(ANSWER)][:26]                      # it has thought (40 tokens) and written 171 characters
TEXT = "字" * 171
PAYLOAD = {"model": SONNET, "max_tokens": 1500}


def soon(what):
    for _ in range(400):
        if what():
            return True
        time.sleep(.01)
    raise AssertionError("it didn't happen")


@pytest.fixture
def claude(paid, monkeypatch):  # noqa: F811
    """The real way to Claude, which writes only what the test gives to the connection."""
    r, c = paid
    monkeypatch.undo()
    for name, value in {"RELAY_SECRET": "test-secret-test-secret", "ANTHROPIC_API_KEY": "test", "GEMINI_API_KEY": "test"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RELAY_PLANS", raising=False)
    c.headers.update(auth(r))
    open_ones = []

    def urlopen(req, timeout):
        if req.full_url == anthropic.URL + "/count_tokens":
            counted.append(json.loads(req.data))
            return io.BytesIO(json.dumps(size).encode())
        assert req.full_url == anthropic.URL
        if not json.loads(req.data).get("stream"):
            return io.BytesIO(json.dumps(ANSWER).encode())
        open_ones.append(Connection(*connections.pop(0)))
        return open_ones[-1]
    connections, counted, size = [], [], {"input_tokens": 200}
    monkeypatch.setattr(anthropic.urllib.request, "urlopen", urlopen)
    r.claude, r.connections, r.counted, r.size = open_ones, connections, counted, size
    return r, c


def begin(work):
    """Run work() on the side. Returns a function that waits for what it says."""
    out = {}
    thread = threading.Thread(target=lambda: out.update(d=work()), daemon=True)
    thread.start()

    def result():
        thread.join(20)
        assert not thread.is_alive()
        return out["d"]
    return result


def step(c, **extra):
    return c.post("/v1/step", json={"assistant": True, "model": "auto", "contents": [msg("user", "Hello")], "tools": ALL,
                                    "keep_alive": True, "id": NAME, **extra})


def used(r):
    return r.usage.used(USER, r._points_period(r.plan_of(USER, r.account(USER))))


def test_a_stop_ends_the_answer_and_charges_what_it_used(claude):
    r, c = claude
    r.connections.append(HALF)
    answer = begin(lambda: step(c).json())
    soon(lambda: r.claude and r.claude[0].rest.empty())
    assert c.post("/v1/stop", json={"id": NAME}).json() == {"ok": True}
    d = answer()
    assert d["stopped"] is True and d["response"]["candidates"][0]["content"]["parts"] == [{"text": TEXT}]
    assert r.claude[0].hung_up and len(r.claude) == 1                        # no second try, no other model
    # Read in full: 3 new tokens, 9,000 from the cache and 1,000 into it. Written: the text, which Claude counts,
    # what it thought, and a few on their way.
    assert r.counted == [{"model": SONNET, "messages": [{"role": "user", "content": [{"type": "text", "text": TEXT}]}]}]
    usd = (3 * 2 + 9000 * .1 + 1000 * 2.5 + (200 + 40 + 50) * 10) / 1e6
    assert d["usd"] == pytest.approx(usd, abs=1e-5) and d["points"] == d["points_used"] == used(r) == 7
    assert not r._running and not r.usage.stopped(USER, NAME)
    assert c.post("/v1/stop", json={"id": NAME}).json() == {"ok": False}     # there is nothing left to stop


def test_a_stop_can_arrive_at_another_machine(claude, monkeypatch):
    r, c = claude
    monkeypatch.setattr(r, "STOP_LOOKS", .05)
    r.connections.append(HALF)
    answer = begin(lambda: step(c).json())
    soon(lambda: r.claude and r.claude[0].rest.empty())
    here, r._running = r._running, {}                                        # it doesn't know this answer
    for user, name, found in (("someone@example.com", NAME, False), (USER, "f" * 32, False), (USER, NAME, True)):
        assert c.post("/v1/stop", json={"id": name}, headers=auth(r, user)).json() == {"ok": found}
    r._running = here
    assert answer()["stopped"] is True


def test_machines_leave_each_other_a_note_in_firestore(relay, monkeypatch):  # noqa: F811
    r, _, _ = relay
    Client = fake_firestore_client(monkeypatch)
    here, there = r.FirestoreUsage(Client()), r.FirestoreUsage(Client())
    here.lease(USER, "ticket", ("m", 100, 9), name=NAME)
    here.lease(USER, "other", ("m", 100, 9))
    assert not there.stop(USER, "f" * 32) and not there.stop("someone@example.com", NAME) and not here.stopped(USER, NAME)
    assert there.stop(USER, NAME) and here.stopped(USER, NAME)
    here.lease(USER, "ticket")
    assert not here.stopped(USER, NAME) and not there.stop(USER, NAME)
    with pytest.raises(r.HTTPException):                                     # the other one still holds its place
        there.lease(USER, "more", ("m", 9, 9))


def test_a_stop_names_the_answer(claude):
    r, c = claude
    for wrong in (None, "", 5, "x" * 32, NAME + "0", NAME[:-1], NAME.upper(), NAME + "\n"):
        assert c.post("/v1/stop", json={"id": wrong}).status_code == 400
    assert c.post("/v1/stop", json={"id": NAME}, headers={"Authorization": "no"}).status_code == 401
    # Without a name, or from an app that doesn't wait, an answer runs like before.
    for extra in ({"id": None}, {"id": "../x"}, {"keep_alive": False}):
        r.connections[:] = [events(ANSWER)]
        d = step(c, **extra).json()
        assert "stopped" not in d and len(d["response"]["candidates"][0]["content"]["parts"][0]["text"]) == 900


def test_an_answer_that_was_finished_counts_as_one(claude, monkeypatch):
    """Stopped too late: the user has paid for all of it, so they get all of it."""
    r, c = claude
    r.connections.append(events(ANSWER))
    answer = anthropic._whole

    def finished(*a):
        whole = answer(*a)
        r._running[USER, NAME].set(by_user=True)
        return whole
    monkeypatch.setattr(anthropic, "_whole", finished)
    d = step(c).json()
    assert "stopped" not in d and len(d["response"]["candidates"][0]["content"]["parts"][0]["text"]) == 900
    assert d["points"] == 21                                                 # what Claude itself counted


def test_nothing_is_sent_once_it_is_stopped(claude, monkeypatch):
    r, c = claude
    forward = r.forward

    def too_late(model, body):
        r._running[USER, NAME].set(by_user=True)
        return forward(model, body)
    monkeypatch.setattr(r, "forward", too_late)
    d = step(c).json()
    assert d["stopped"] is True and d["points"] == 0 == used(r) and not r.claude
    assert d["sent"]["keep"] == 0                                            # so nothing of it is in the cache


def test_a_lost_connection_stops_claude_and_is_free(claude, monkeypatch):
    r, c = claude
    plan = r.plan_of(USER, r.account(USER))
    period, day = r._points_period(plan), r.period_key("day")

    def answer(cut):
        upstream = {"contents": [msg("user", "Hi")], "systemInstruction": {"parts": [{"text": "S"}]}, "options": {}}
        return r._answer(USER, SONNET, upstream, plan, period, False, False, day, None,
                         scope.inspect_turn(upstream["contents"], assistant=True), False, None, 0,
                         {"contents": upstream["contents"], "lengths": [{}], "sent": {}, "cached": False}, cut)
    monkeypatch.setattr(r, "LOST_DAILY", 1)
    r.size.clear()                                                           # Claude doesn't count: 1.7 for a character
    for free in (True, False):                                               # not again and again
        cut = anthropic.Cut()
        r.connections.append(HALF)
        done = begin(lambda: answer(cut))
        soon(lambda: len(r.claude) == (1 if free else 2) and r.claude[-1].rest.empty())
        cut.set()
        assert done()["points"] == (0 if free else 8) and r.claude[-1].hung_up


def test_thinking_without_a_count_is_estimated_by_time(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(anthropic.time, "monotonic", lambda: now[0])
    begun = [e for e in events(ANSWER)][:3]
    assert begun[-1]["content_block"]["type"] == "thinking"
    connection, cut = Connection(*begun), anthropic.Cut()
    message = begin(lambda: anthropic._whole(connection, PAYLOAD, "key", 60, cut))
    soon(lambda: connection.rest.empty())
    now[0] += 7
    cut.set(by_user=True)
    assert message()["usage"]["output_tokens"] == 750
    # Never more than it may write at all.
    connection, cut = Connection(*begun), anthropic.Cut()
    message = begin(lambda: anthropic._whole(connection, PAYLOAD, "key", 60, cut))
    soon(lambda: connection.rest.empty())
    now[0] += 700
    cut.set(by_user=True)
    assert message()["usage"]["output_tokens"] == 1500


def test_what_was_read_is_known_before_it_ends():
    """The stop comes while Claude is still reading: it is paid for, so wait until it says how much that was."""
    connection, cut = Connection(), anthropic.Cut()
    message = begin(lambda: anthropic._whole(connection, PAYLOAD, "key", 60, cut))
    cut.set(by_user=True)
    time.sleep(.05)
    assert not connection.hung_up
    connection.give(*HALF[:1])
    d = message()
    assert connection.hung_up and d["usage"]["cache_read_input_tokens"] == 9000 and d["cut"] is True


def test_hanging_up_may_surprise_the_reader():
    """The connection is taken away from under the thread that reads from it."""
    class Torn(Connection):
        def readline(self, limit=-1):
            line = super().readline(limit)
            if self.hung_up:
                raise AttributeError("'NoneType' object has no attribute 'read'")
            return line
    connection, cut = Torn(*HALF[:1]), anthropic.Cut()
    message = begin(lambda: anthropic._whole(connection, PAYLOAD, "key", 60, cut))
    soon(lambda: connection.rest.empty())
    cut.set(by_user=True)
    d = message()
    assert d["cut"] is True and d["usage"]["cache_read_input_tokens"] == 9000


def test_an_answer_that_takes_too_long_is_a_failure(monkeypatch):
    connections = [Connection(*HALF), Connection(*HALF[:-1], {"type": "error", "error": {"type": "rate_limit_error"}})]
    monkeypatch.setattr(anthropic.urllib.request, "urlopen", lambda req, timeout: connections.pop(0))
    body = {"contents": [msg("user", "Hi")], "options": {"effort": "low"}}
    assert anthropic.forward(SONNET, body, "key", .1, anthropic.Cut())[0] == 504
    assert anthropic.forward(SONNET, body, "key", 60, anthropic.Cut())[0] == 429


# ---- what the user adds while the AI works on it ---------------------------------------------------------------
def test_an_addition_belongs_to_the_same_question(paid):  # noqa: F811
    r, c = paid
    found = {"functionResponse": {"id": "t1", "name": "search_screen", "response": {"result": '{"results": [{"text": "发票 王芳 88"}]}'}}}
    chat = [msg("user", "上周去了哪儿"), msg("model", "苏州。"), msg("user", "发票是谁发的？", scope.MEMORIES + "mem1 住在上海"),
            {"role": "model", "parts": [{"functionCall": {"name": "search_screen", "args": {"query": "发票"}, "id": "t1"}}]},
            {"role": "user", "parts": [found]}]
    added = msg("user", scope.ADDED + "只要王芳的\n\n[Attached file: a.txt]\n总额 88")
    before, after = scope.inspect_turn(chat, assistant=True), scope.inspect_turn(chat + [added], assistant=True)
    assert after.question == "发票是谁发的？\n只要王芳的" and after.previous == before.previous == "上周去了哪儿"
    assert after.searched and after.remembers and after.evidence == before.evidence + ["总额 88"]
    systems = []
    for contents in (chat, chat + [added]):
        assert step(c, contents=contents, keep_alive=False).status_code == 200
        systems.append(r.test.calls[-1][1]["systemInstruction"])
    assert systems[0] == systems[1]                                          # so the chat is still in the cache
    last = anthropic.to_messages(SONNET, r.test.calls[-1][1])["messages"][-1]
    assert last["role"] == "user" and [b["type"] for b in last["content"]] == ["tool_result", "text"]
    # It counts for the choice of the model, too. To note something down the small one is enough.
    note = [msg("user", "记住我妈不吃辣")]
    assert step(c, contents=note, keep_alive=False).json()["model"] == r.HAIKU
    assert step(c, contents=note + [msg("user", scope.ADDED + "然后写一份菜单")], keep_alive=False).json()["model"] == SONNET


# ---- one search or page ------------------------------------------------------------------------------------------
def test_a_search_that_is_stopped_costs_what_it_cost_us(claude):
    r, c = claude
    search = {"content": [{"type": "server_tool_use", "id": "s", "name": "web_search", "input": {"query": "x"}}],
              "usage": {"input_tokens": 700}}
    r.connections.append([e for e in events(search)][:4])
    found = begin(lambda: c.post("/v1/public-search", json={"query": "opening hours", "id": NAME}).json())
    soon(lambda: r.claude and r.claude[0].rest.empty())
    assert c.post("/v1/stop", json={"id": NAME}).json() == {"ok": True}
    d = found()
    assert (d["text"], d["sources"], d["stopped"]) == ("", [], True) and r.claude[0].hung_up
    assert d["points"] == used(r) == 11                                      # the search itself, which had begun
    assert r.usage.used(USER, "web-empty-" + r.period_key("day")) == 0

    r.connections.append([])                                                 # a page, before anything was read
    page = begin(lambda: c.post("/v1/open-page", json={"url": "https://example.org/a", "look_for": "x", "id": NAME}).json())
    soon(lambda: len(r.claude) == 2)
    assert c.post("/v1/stop", json={"id": NAME}).json() == {"ok": True}
    r.claude[1].give({"type": "message_start", "message": {"usage": {"input_tokens": 600, "output_tokens": 1}}})
    d = page()
    assert (d["text"], d["stopped"], d["points"]) == ("", True, 1)


# ---- down to the socket ------------------------------------------------------------------------------------------
def test_a_read_that_waits_ends_at_once(monkeypatch):
    """Against a real server that says nothing for a while, like Claude while it thinks."""
    left = threading.Event()

    class Slow(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                for event in [HALF[:1], *([[{"type": "ping"}]] * 100)]:
                    data = lines(*event)
                    self.wfile.write(b"%x\r\n%b\r\n" % (len(data), data))
                    self.wfile.flush()
                    time.sleep(.3)
            except OSError:
                left.set()

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(anthropic, "URL", f"http://127.0.0.1:{server.server_port}/")
    monkeypatch.setattr(urllib.request, "urlopen", urllib.request.build_opener(urllib.request.ProxyHandler({})).open)
    try:
        cut = anthropic.Cut()
        answer = begin(lambda: anthropic.forward(SONNET, {"contents": [msg("user", "Hi")], "options": {}}, "key", 60, cut))
        soon(lambda: cut._hang_up)
        began = time.monotonic()
        cut.set(by_user=True)
        status, data = answer()
        assert time.monotonic() - began < 1 and (status, data["cut"]) == (200, True)
        assert data["usageMetadata"]["promptTokenCount"] == 10_003 and left.wait(5)       # the server notices
        # It also ends by itself when the whole answer takes too long, however often there is a sign of life.
        began = time.monotonic()
        assert anthropic.forward(SONNET, {"contents": [msg("user", "Hi")], "options": {}}, "key", 1, anthropic.Cut())[0] == 504
        assert time.monotonic() - began < 3
    finally:
        server.shutdown()
        server.server_close()
