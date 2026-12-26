"""Stopping an answer, adding something to a question that is being answered, and interrupting (live.py, web.py)."""
import io
import json
import queue
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from types import SimpleNamespace

import pytest

from deskmemory import ask, conversation, diary, live, past_chats, privacy, web
from deskmemory.addresses import Addresses
from deskmemory.live import Cut, Live
from deskmemory.store import Store
from server import memory_scope as scope


# ---- one question's switchboard
def test_a_request_that_nobody_stops():
    now = Live()
    assert now.do(lambda: 5) == 5
    with pytest.raises(ValueError, match="no connection"):
        now.do(lambda: (_ for _ in ()).throw(ValueError("no connection")))
    assert not now.cut and now.take() == [] and now.finish() == []
    assert not now.stop() and not now.add({"text": "too late"})


def test_the_server_says_what_a_stopped_request_has_cost():
    now, told = Live(), threading.Event()
    threading.Timer(.05, now.stop).start()
    assert now.do(lambda: told.wait(5) and {"points": 4, "stopped": True}, lambda: told.set() or True)["points"] == 4
    with pytest.raises(Cut):                       # and no other one is sent
        now.do(lambda: pytest.fail("sent"))


def test_nobody_waits_long_for_a_reply_that_does_not_come(monkeypatch):
    monkeypatch.setattr(live, "PATIENCE", .2)
    monkeypatch.setattr(live, "AGAIN", .05)
    now, back, told, late = Live(), threading.Event(), [], []
    now.late = late.append
    threading.Timer(.05, now.stop).start()
    began = time.monotonic()
    with pytest.raises(Cut):
        now.do(lambda: back.wait(5) and {"points": 7}, lambda: told.append(1))
    assert time.monotonic() - began < 2 and len(told) >= 2          # the server didn't know that request yet: told again
    assert not late
    back.set()
    deadline = time.monotonic() + 5
    while not late and time.monotonic() < deadline:
        time.sleep(.01)
    assert late == [7]


def test_which_additions_wait_for_the_next_question():
    def item(web="auto"):
        return {"text": "more", "web": web}
    now = Live()
    assert now.add(item()) and not now.cut and [x["later"] for x in now.take()] == [False]
    assert now.add(item(), now=True) and now.cut and not now.stopped
    assert len(now.take()) == 1 and not now.cut and len(now.taken) == 2
    now.stop()                                     # what is typed after that begins the next question
    assert now.add(item()) and now.go_on and now.take() == [] and [x["later"] for x in now.finish()] == [True]

    now = Live()
    now.alone = True                               # a server that can't do this
    assert now.add(item()) and not now.cut and now.take() == [] and len(now.added) == 1
    assert now.add(item(), now=True) and now.stopped and now.go_on

    now = Live()
    now.offline = True                             # asked without the web. The second one may use it, the third was said after that
    assert all(now.add(item(web)) for web in ("off", "auto", "off")) and [x["web"] for x in now.take()] == ["off"]
    assert now.take() == [] and [x["web"] for x in now.finish()] == ["auto", "off"]


def test_what_waits_can_be_hurried():
    now = Live()
    assert not now.hurry() and not now.cut         # nothing waits
    for text in "ab":
        now.add({"text": text})
    assert not now.cut and now.hurry() and now.cut and not now.stopped
    assert [x["text"] for x in now.take()] == ["a", "b"] and not now.cut and not now.hurry()
    now.add({"text": "c"})
    now.finish()
    assert not now.hurry()                         # the answer is there

    now = Live()
    now.offline = True
    now.add({"text": "a", "web": "off"})
    now.add({"text": "b", "web": "auto"})          # it can't go along, so both of them are the next question
    assert now.hurry() and now.stopped and now.go_on and now.take() == []
    assert [(x["text"], x["later"]) for x in now.finish()] == [("a", True), ("b", True)]

    now = Live()
    now.add({"text": "a"})
    now.stop()                                     # it stays with the question that was stopped, unless ...
    assert not now.go_on and now.hurry() and now.go_on


# ---- the app and a stand-in for the server
class Relay:
    def __init__(self):
        self.calls, self.stops, self.replies, self.running = [], [], [], {}
        self.began, self.knows = threading.Semaphore(0), True
        self.me = {"user": "owner@example.invalid", "plan": "max", "why": "paid", "models": ["claude-opus-5-6"], "points_limit": 9000,
                   "points_used": 0, "credits": 0, "resets_at": 12345, "web": {"searches": 10, "pages": 10},
                   "features": ["assistant", "stop", "auto_web", "memory"]}

    def __call__(self, req, timeout):
        what = req.full_url.split("/v1/")[1]
        if what == "me":
            return self.send(200, self.me)
        body = json.loads(req.data)
        if what == "stop":
            self.stops.append(body["id"])
            if self.knows and (wait := self.running.get(body["id"])):
                wait.set()
            return self.send(200, {"ok": bool(wait)})
        self.calls.append((what, body))
        reply = self.replies.pop(0)
        reply = reply(body) if callable(reply) else reply
        return self.send(*(reply if isinstance(reply, tuple) else (200, reply)))

    def send(self, status, result):
        if isinstance(result, Following):
            self.began.release()
            return result
        raw = io.BytesIO(json.dumps(result).encode())
        if status != 200:
            raise urllib.error.HTTPError("https://example.invalid", status, "", {}, raw)
        return raw

    def held(self, reply, cut=None):
        """Comes when the test says go(), or it is `cut` when the app stops the request."""
        def wait(body):
            self.now = self.running[body.get("id")] = threading.Event()
            self.now.went = False
            event = self.now
            self.began.release()
            assert event.wait(20)
            return reply if event.went else cut
        return wait

    def go(self):
        self.now.went = True
        self.now.set()

    def asked(self, n=-1):
        """What the AI got from the user in that request, one text for each message."""
        return ["\n".join(p["text"] for p in m["parts"] if "text" in p) for m in self.calls[n][1]["contents"]
                if m["role"] == "user" and "functionResponse" not in m["parts"][0]]


class Following:
    """The reply of a server that says on the way how far the AI is, as far as the test has given it."""

    def __init__(self, *events):
        self.lines = queue.Queue()
        self.tell(*events)

    def tell(self, *events):
        for event in events:
            self.lines.put(json.dumps({"live": event}) + "\n")

    def end(self, reply=None):
        """None: the connection is lost."""
        self.lines.put(reply and json.dumps(reply))

    def __iter__(self):
        return iter(lambda: self.lines.get(timeout=20), None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


def says(text, points=10, **more):
    return {"model": "claude-opus-5-6", "points": points, "points_limit": 9000, "points_used": 50, "credits": 0,
            "response": {"candidates": [{"content": {"role": "model", "parts": [{"text": text}] if text else []}}]}, **more}


def looks(name="search_screen", points=5, **args):
    reply = says("", points)
    reply["response"]["candidates"][0]["content"]["parts"] = [{"functionCall": {"name": name, "args": args, "id": "t1"}}]
    return reply


@pytest.fixture
def desk(tmp_path, monkeypatch):
    privacy.save_settings(tmp_path, privacy.Settings(ai_provider="relay", ai_relay_url="https://example.invalid"))
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)), threads=True)
    relay = Relay()
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "login")
    monkeypatch.setattr(urllib.request, "urlopen", relay)
    monkeypatch.setattr(ask.Asker, "_run_tool", lambda *_: {"results": [{"id": 100, "text": "Lunch at noon"}]})
    api = web.Api(store, tmp_path)
    monkeypatch.setattr(api.memory, "wake", lambda **_: None)       # titles and notes have a thread and tests of their own
    with ThreadPoolExecutor() as pool:
        def begin(question, **more):
            """Ask, and come back when the first request that is held has arrived."""
            asking = pool.submit(api.ask, question, "one", "", interactive=True, **{"web": "auto", **more})
            assert relay.began.acquire(timeout=10)
            return asking
        try:
            yield SimpleNamespace(api=api, relay=relay, begin=begin, store=store,
                                  add=lambda text, **more: api.ask_add({"c": "one", "text": text, "web": "auto", **more}),
                                  stop=lambda: api.ask_stop({"c": "one"}), turns=lambda: api.chat_get("one")["turns"],
                                  settled=lambda: _settled(api))
        finally:
            store.close()


def _settled(api):
    """The turns of the chat, when nothing is being answered any more."""
    deadline = time.monotonic() + 10
    while (api._chat_progress or any(t.get("pending") for t in api.chat_get("one")["turns"])) and time.monotonic() < deadline:
        time.sleep(.01)
    turns = api.chat_get("one")["turns"]
    assert not api._chat_progress and not any(t.get("pending") for t in turns)
    return turns


def test_stopping_keeps_what_was_written_and_what_it_cost(desk):
    desk.relay.replies = [desk.relay.held(says("never seen"), says("Lunch was at noon, and then [#1", 7, stopped=True)),
                          says("At one.", 3)]
    asking = desk.begin("When was lunch?")
    assert desk.turns()[0]["pending"] and desk.stop() == {"ok": True}
    out = asking.result(10)
    assert desk.relay.stops == [desk.relay.calls[0][1]["id"]] and len(desk.relay.stops[0]) == 32
    assert out["stopped"] and out["answer"] == "Lunch was at noon, and then" and out["points"] == 7 and "next" not in out
    turn, = desk.settled()
    assert turn["stopped"] and turn["answer"] == out["answer"] and turn["points"] == 7 and not turn.get("pending")
    assert desk.stop() == {"ok": False}                                                  # nothing is running any more

    later = desk.api.ask("And yesterday?", "one", "", interactive=True)
    assert later["answer"] == "At one." and "stopped" not in later and later["turn"] == 2
    before = desk.relay.calls[-1][1]["contents"][1]
    assert before["role"] == "model" and before["parts"][0]["text"] == out["answer"] + "\n\n" + conversation.STOPPED
    assert desk.relay.calls[-1][1]["id"] != desk.relay.stops[0]


def test_stopping_before_anything_was_written(desk):
    desk.relay.replies = [desk.relay.held(None, says("", 0, stopped=True)), says("Fine.")]
    asking = desk.begin("Write a very long story")
    desk.stop()
    out = asking.result(10)
    assert out["stopped"] and out["answer"] == "" and out["points"] == 0 and out["model"] == ""
    assert desk.api.ask("Never mind. How are you?", "one", "", interactive=True)["answer"] == "Fine."
    assert [t.get("answer") for t in desk.settled()] == ["", "Fine."]
    contents = desk.relay.calls[-1][1]["contents"]                                      # the AI knows about both questions
    assert [m["role"] for m in contents] == ["user", "model", "user"]
    assert contents[0]["parts"][0]["text"] == "Write a very long story" and contents[1]["parts"][0]["text"] == conversation.STOPPED
    found = past_chats.search(desk.store, "long story", chat="two")                     # and it can be found later
    assert found[0]["user"] == "Write a very long story"


def test_stopping_while_it_looks_something_up(desk):
    desk.relay.replies = [looks(scope.WEB_TOOL, query="opening hours of Example"),
                          desk.relay.held(None, {"points": 11, "points_limit": 9000, "points_used": 60, "credits": 0, "stopped": True})]
    asking = desk.begin("When does Example close?")
    assert desk.relay.calls[-1][0] == "public-search"
    desk.stop()
    out = asking.result(10)
    assert out["stopped"] and out["points"] == 16 and len(desk.relay.calls) == 2         # and no further round
    assert out["web"] == [{"query": "opening hours of Example", "sites": [], "failed": "stopped"}]


def test_more_goes_along_with_the_next_round(desk):
    desk.relay.replies = [desk.relay.held(looks(query="lunch")), says("Both at noon.")]
    asking = desk.begin("When was lunch?")
    file = {"name": "menu.txt", "text": "Soup, card 4111 1111 1111 1111"}
    assert desk.add("And dinner?", attach=file) == {"ok": True}
    turn, = desk.turns()                                                                 # after a reload it is there, too
    assert turn["pending"] and turn["q"] == "When was lunch?\n\nAnd dinner?" and turn["added"] == [{"q": "And dinner?", "att": "menu.txt"}]
    assert not desk.relay.stops
    desk.relay.go()
    out = asking.result(10)
    assert out["answer"] == "Both at noon." and out["points"] == 15 and out["q"] == turn["q"] and out["added"] == turn["added"]
    assert not desk.relay.stops and len(desk.relay.calls) == 2
    first, more = desk.relay.asked()
    assert first == "When was lunch?" and more.startswith(scope.ADDED + "And dinner?\n[Attached file: menu.txt]\nSoup, card ")
    assert "4111" not in more and {"what": "added", "text": "And dinner?"} in out["sent"]
    turn, = desk.settled()
    assert turn["q"] == out["q"] and turn["added"] == out["added"] and not turn.get("pending")
    stored = desk.api.chat_get("one", whole=True)["turns"][0]
    assert stored["file"].startswith("[Attached file: menu.txt]\nSoup") and "4111" not in stored["file"]
    assert conversation.first_asked(stored) == "When was lunch?"


def test_more_waits_until_the_ai_is_done_with_its_first_round(desk, monkeypatch):
    """Two messages in a row: the second one may be there before the first has even been sent."""
    account = desk.api._me_real

    def slow(**more):
        if not desk.api._chat_progress["one"]["_live"].added:
            desk.add("And dinner?")
        return account(**more)
    monkeypatch.setattr(desk.api, "_me_real", slow)
    desk.relay.replies = [desk.relay.held(looks(query="lunch")), says("Both at noon.")]
    asking = desk.begin("When was lunch?")
    assert desk.relay.asked() == ["When was lunch?"] and desk.api.chat_progress("one")["taken"] == 0
    assert desk.turns()[0]["added"] == [{"q": "And dinner?", "att": ""}] and desk.turns()[0]["taken"] == 0
    desk.relay.go()
    out = asking.result(10)
    assert out["answer"] == "Both at noon." and desk.relay.asked() == ["When was lunch?", scope.ADDED + "And dinner?"]
    assert not desk.relay.stops and len(desk.settled()) == 1


def test_the_page_can_see_what_the_ai_has_got(desk):
    desk.relay.replies = [desk.relay.held(looks(query="lunch")), desk.relay.held(says("Both at noon.")), says("Fine.")]
    asking = desk.begin("When was lunch?")
    assert "taken" not in desk.turns()[0]                                               # nothing was added yet
    desk.add("And dinner?")
    assert desk.api.chat_progress("one")["taken"] == desk.turns()[0]["taken"] == 0
    desk.relay.go()
    assert desk.relay.began.acquire(timeout=10)
    desk.add("With whom?")
    assert desk.api.chat_progress("one")["taken"] == desk.turns()[0]["taken"] == 1 and len(desk.turns()[0]["added"]) == 2
    desk.relay.go()
    assert asking.result(10)["next"]["q"] == "With whom?"
    assert not any("taken" in t for t in desk.settled())
    # Left over from an app that was closed: nobody will take it any more, so nothing waits.
    desk.api._save_turn("one", "", {"q": "Hello\n\nthere", "added": [{"q": "there", "att": ""}], "ts": time.time(), "pending": True})
    assert desk.turns()[-1]["taken"] == 1


def test_more_that_comes_with_the_last_words_is_the_next_question(desk):
    desk.relay.replies = [desk.relay.held(says("At noon.")), desk.relay.held(says("At seven.", 4))]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.add("With whom?")
    desk.relay.go()
    out = asking.result(10)
    assert out["answer"] == "At noon." and out["q"] == "When was lunch?" and not out["added"]
    more = {"q": "And dinner?\n\nWith whom?", "added": [{"q": "With whom?", "att": ""}]}
    assert {k: out["next"][k] for k in ("q", "added", "att", "taken")} == {**more, "att": "", "taken": 1}
    assert desk.relay.began.acquire(timeout=10)
    assert desk.api.chat_progress("one")["taken"] == desk.turns()[1]["taken"] == 1       # it began with both
    desk.relay.go()
    first, second = desk.settled()
    assert (first["q"], first["answer"], first["points"]) == ("When was lunch?", "At noon.", 10) and "added" not in first
    assert (second["q"], second["added"], second["answer"], second["points"]) == (more["q"], more["added"], "At seven.", 4)
    assert second["ts"] == out["next"]["ts"]
    said = [m["parts"][0]["text"] for m in desk.relay.calls[-1][1]["contents"]]
    assert said == ["When was lunch?", "At noon.", "And dinner?\n\nWith whom?"]


def test_the_files_of_the_next_question_stay_apart(desk):
    desk.relay.replies = [desk.relay.held(says("At noon.")), says("Soup, then cake.")]
    asking = desk.begin("When was lunch?")
    desk.add("What was there?", attach={"name": "menu.txt", "text": "Soup"})
    desk.add("Just tell me", attach=None)
    desk.add("And after that?", attach={"name": "sweets.txt", "text": "Cake"})
    desk.relay.go()
    following = asking.result(10)["next"]
    assert following["att"] == "menu.txt" and [x["att"] for x in following["added"]] == ["", "sweets.txt"]
    files = "[Attached file: menu.txt]\nSoup\n\n[Attached file: sweets.txt]\nCake"
    assert desk.settled()[1]["answer"] == "Soup, then cake."
    assert desk.relay.asked()[-1] == "What was there?\n\nJust tell me\n\nAnd after that?\n" + files
    assert desk.api.chat_get("one", whole=True)["turns"][1]["file"] == files


def test_the_next_question_without_a_file_has_none(desk, monkeypatch):
    seen = []
    monkeypatch.setattr(desk.api, "_answer", lambda question, chat, model, attach, *more: seen.append(attach) or {"error": "signin"})
    desk.add("Hello")
    desk.settled()
    assert seen == [[]]                            # [None] would pass for an attachment


def test_ctrl_enter_interrupts(desk):
    cut = says("I looked at", 6, stopped=True)
    desk.relay.replies = [desk.relay.held(None, cut), says("Dinner was at seven.", 8)]
    asking = desk.begin("When was lunch?")
    desk.add("No, I mean dinner", now=True)
    out = asking.result(10)
    assert out["answer"] == "Dinner was at seven." and "stopped" not in out and out["points"] == 14 and len(desk.relay.stops) == 1
    assert out["q"] == "When was lunch?\n\nNo, I mean dinner" and "next" not in out
    assert desk.relay.asked() == ["When was lunch?", scope.ADDED + "No, I mean dinner"]
    assert "I looked at" not in str(desk.relay.calls[-1][1]["contents"])
    assert len(desk.settled()) == 1


def test_interrupting_for_what_waits_already(desk):
    desk.relay.replies = [looks(query="lunch"), desk.relay.held(None, says("I looked at", 6, stopped=True)), says("Dinner was at seven.", 8)]
    assert desk.api.ask_now({"c": "one"}) == {"ok": False}                              # no question at all
    asking = desk.begin("When was lunch?")
    assert desk.api.ask_now({"c": "one"}) == {"ok": False}                              # nothing waits
    desk.add("No, I mean dinner")
    desk.add("With Dana")
    assert not desk.relay.stops and desk.api.ask_now({"c": "one"}) == {"ok": True}
    out = asking.result(10)
    assert out["answer"] == "Dinner was at seven." and "stopped" not in out and out["points"] == 19 and len(desk.relay.stops) == 1
    assert desk.relay.asked() == ["When was lunch?", scope.ADDED + "No, I mean dinner", scope.ADDED + "With Dana"]
    assert len(desk.settled()) == 1 and [x["q"] for x in out["added"]] == ["No, I mean dinner", "With Dana"]
    assert desk.api.ask_now({"c": "one"}) == {"ok": False}


def test_interrupting_a_search_on_the_web(desk):
    desk.relay.replies = [looks(scope.WEB_TOOL, query="hours"), desk.relay.held(None, {"points": 2, "stopped": True}), says("It closes at nine.")]
    asking = desk.begin("When does Example open?")
    desk.add("I meant close", now=True)
    out = asking.result(10)
    assert out["answer"] == "It closes at nine." and out["points"] == 17 and out["web"][0]["failed"] == "stopped"
    contents = desk.relay.calls[-1][1]["contents"]
    result = contents[-2]["parts"][0]["functionResponse"]["response"]["result"]
    assert json.loads(result) == ask.INTERRUPTED and contents[-1]["parts"][0]["text"] == scope.ADDED + "I meant close"


def test_stopping_with_more_on_its_way(desk):
    desk.relay.replies = [desk.relay.held(None, says("At", 4, stopped=True))]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.stop()
    out = asking.result(10)
    assert out["stopped"] and "next" not in out and out["q"] == "When was lunch?\n\nAnd dinner?"
    turn, = desk.settled()                                                               # it isn't asked, but not lost either
    assert turn["added"] == [{"q": "And dinner?", "att": ""}] and len(desk.relay.calls) == 1


@pytest.mark.parametrize("clock", ["goes on", "stands still"])      # on Windows it moves in steps of 16 ms
def test_typed_right_after_stopping(desk, monkeypatch, clock):
    if clock == "stands still":
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now)
    desk.relay.knows = False                       # the server's reply takes a while
    monkeypatch.setattr(live, "PATIENCE", 5)
    desk.relay.replies = [desk.relay.held(says("At noon, or", 4, stopped=True)), says("At seven.")]
    asking = desk.begin("When was lunch?")
    desk.stop()
    assert desk.add("Dinner, I mean") == {"ok": True}
    desk.relay.go()
    out = asking.result(10)
    assert out["stopped"] and out["next"]["q"] == "Dinner, I mean" and out["q"] == "When was lunch?"
    first, second = desk.settled()
    assert first["stopped"] and first["answer"] == "At noon, or" and second["answer"] == "At seven." and "stopped" not in second
    assert conversation.STOPPED in desk.relay.calls[-1][1]["contents"][1]["parts"][0]["text"]


def test_a_server_that_cannot_stop(desk, monkeypatch):
    desk.relay.me["features"].remove("stop")
    monkeypatch.setattr(live, "PATIENCE", .1)
    desk.relay.replies = [desk.relay.held(says("At noon.", 9)), says("At seven.", 5)]
    asking = desk.begin("When was lunch?")
    assert "id" not in desk.relay.calls[0][1]
    desk.add("And dinner?", now=True)              # it can't be added there, so it is the next question
    out = asking.result(10)                        # without waiting for the server
    assert out["stopped"] and out["points"] is None and out["owing"] and out["next"]["q"] == "And dinner?" and not desk.relay.stops
    first, second = desk.settled()
    assert first["stopped"] and first["answer"] == "" and second["answer"] == "At seven." and second["points"] == 5
    held = next(iter(desk.relay.running.values()))
    held.went = True
    held.set()                                     # what it has cost is known only now
    assert cost(desk) == 9 and desk.turns()[1]["points"] == 5


def cost(desk):
    """What the first question has cost, as soon as that is known."""
    deadline = time.monotonic() + 5
    while desk.turns()[0]["points"] is None and time.monotonic() < deadline:
        time.sleep(.01)
    return desk.turns()[0]["points"]


@pytest.mark.parametrize("reply, total", [(says("", 6, stopped=True), 14), (says("", 0, stopped=True), 8)])
def test_an_answer_whose_cost_is_not_known_yet(desk, monkeypatch, reply, total):
    """The AI hadn't begun when it was interrupted. The server knows only later whether that cost anything."""
    monkeypatch.setattr(live, "PATIENCE", .1)
    desk.relay.knows = False
    desk.relay.replies = [desk.relay.held(None, reply), says("Dinner was at seven.", 8)]
    asking = desk.begin("When was lunch?")
    desk.add("No, I mean dinner", now=True)
    out = asking.result(10)
    assert out["answer"] == "Dinner was at seven." and out["points"] is None and out["owing"] and "stopped" not in out
    turn, = desk.settled()
    assert turn["points"] is None and "owing" not in turn
    desk.relay.now.set()
    assert cost(desk) == total


def test_when_the_answer_is_there_already(desk):
    desk.relay.replies = [says("At noon."), says("At seven.")]
    desk.api.ask("When was lunch?", "one", "", interactive=True)
    out = desk.add("And dinner?", now=True)
    assert out["next"]["q"] == "And dinner?" and out["next"]["att"] == ""
    assert [t["answer"] for t in desk.settled()] == ["At noon.", "At seven."] and not desk.relay.stops
    for nothing in ({"c": "one", "text": "  "}, {"c": "", "text": "hello"}):
        with pytest.raises(ValueError):
            desk.api.ask_add(nothing)


def test_the_next_question_fails(desk, monkeypatch):
    desk.relay.replies = [desk.relay.held(says("At noon.")), (400, {"detail": "Bad request"})]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.relay.go()
    asking.result(10)
    first, second = desk.settled()
    assert first["answer"] == "At noon." and second["q"] == "And dinner?" and second["error"]

    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "")                              # signed out: it doesn't even begin
    desk.add("And breakfast?")
    assert [(t["q"], t["error"]) for t in desk.settled()[2:]] == [("And breakfast?", "signin")]
    monkeypatch.setattr(desk.api, "_answer", lambda *_: (_ for _ in ()).throw(RuntimeError("a bug")))
    desk.add("And tea?")
    assert [(t["q"], t["error"]) for t in desk.settled()[3:]] == [("And tea?", "a bug")]


def out_of_points():
    return 429, {"detail": "Insufficient points to finish answer", "required_points": 3, "resume_id": "ticket",
                 "expires_at": time.time() + 86400}


def test_a_pause_keeps_what_was_added(desk):
    desk.relay.replies = [desk.relay.held(out_of_points())]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?", attach={"name": "menu.txt", "text": "Soup, card 4111 1111 1111 1111"})
    desk.relay.go()
    pause = asking.result(10)
    assert pause["paused"] and pause["q"].startswith("When was lunch?\n\nAnd dinner?") and pause["added"][0]["att"] == "menu.txt"
    turn, = desk.settled()
    assert turn["paused"] and turn["q"] == pause["q"] and turn["added"] == pause["added"]

    desk.relay.replies = [desk.relay.held(looks(query="lunch")), says("Noon and seven.")]                 # the held reply knows nothing of it
    asking = desk.begin("", resume_id=pause["resume_id"])
    assert desk.api.chat_progress("one")["taken"] == 0
    desk.relay.go()
    out = asking.result(10)
    assert out["answer"] == "Noon and seven." and out["q"] == pause["q"] and out["added"] == pause["added"]
    assert desk.relay.calls[1][1]["resume_id"] == "ticket" and "contents" not in desk.relay.calls[1][1]
    first, more = desk.relay.asked()
    assert first == "When was lunch?" and more.startswith(scope.ADDED + "And dinner?") and "Soup" in more and "4111" not in more
    turn, = desk.settled()
    assert turn["q"] == pause["q"] and turn["answer"] == "Noon and seven." and not turn.get("paused")


def test_a_pause_whose_held_reply_was_the_answer(desk):
    desk.relay.replies = [desk.relay.held(out_of_points())]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.relay.go()
    pause = asking.result(10)
    desk.relay.replies = [says("At noon."), says("At seven.")]
    out = desk.api.ask("", "one", interactive=True, resume_id=pause["resume_id"])
    assert out["answer"] == "At noon." and out["q"] == "When was lunch?" and not out["added"] and out["next"]["q"] == "And dinner?"
    first, second = desk.settled()
    assert (first["q"], second["q"]) == ("When was lunch?", "And dinner?") and second["answer"] == "At seven." and "added" not in first


def test_cancelling_a_pause_shows_the_whole_question(desk):
    desk.relay.replies = [desk.relay.held(out_of_points())]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.relay.go()
    pause = asking.result(10)
    assert desk.api.ask("", "one", resume_id=pause["resume_id"], cancel_resume=True) == {"cancelled": True}
    turn, = desk.settled()
    assert turn["q"] == "When was lunch?\n\nAnd dinner?" and turn["error"] == "resume_cancelled"


def test_the_next_question_runs_out_of_points(desk):
    desk.relay.replies = [desk.relay.held(says("At noon.")), out_of_points()]
    asking = desk.begin("When was lunch?")
    desk.add("And dinner?")
    desk.relay.go()
    asking.result(10)
    first, second = desk.settled()
    assert second["paused"] and second["resume_id"] and second["q"] == "And dinner?"     # so it can go on later
    desk.relay.replies = [says("At seven.")]
    assert desk.api.ask("", "one", interactive=True, resume_id=second["resume_id"])["answer"] == "At seven."


def test_adding_to_a_question_that_is_going_on_again(desk):
    desk.relay.replies = [out_of_points()]
    pause = desk.api.ask("When was lunch?", "one", "", interactive=True, web="auto")
    desk.relay.replies = [desk.relay.held((502, {"detail": "try again"})), (502, {"detail": "try again"}), says("At seven.")]
    asking = desk.begin("", resume_id=pause["resume_id"])
    desk.add("And dinner?")
    desk.relay.go()
    out = asking.result(20)                        # the connection failed: the first one can still go on
    assert out["paused"] and out["balance_unverified"] and out["next"]["q"] == "And dinner?"
    first, second = desk.settled()
    assert first["paused"] and first["q"] == "When was lunch?" and second["answer"] == "At seven."


def test_the_page_gets_every_lookup_while_the_ai_works(desk):
    did = [{"tool": "search_screen", "round": 1, "query": "lunch", "found": 1}]
    desk.relay.replies = [looks(query="lunch"), desk.relay.held(says("At noon."))]
    asking = desk.begin("When was lunch?")
    assert desk.api.chat_progress("one")["did"] == did and desk.api.chat_progress("one")["stage"] == "review"
    desk.relay.go()
    assert asking.result(10)["did"] == desk.turns()[0]["did"] == did

    desk.relay.replies = [looks(query="dinner"), out_of_points()]
    pause = desk.api.ask("And dinner?", "one", "", interactive=True, web="auto")
    desk.relay.replies = [desk.relay.held(says("At seven."))]
    asking = desk.begin("", resume_id=pause["resume_id"])
    did = [{"tool": "search_screen", "round": 1, "query": "dinner", "found": 1}]
    assert desk.api.chat_progress("one")["did"] == did                      # from before the Credits ran out
    desk.relay.go()
    assert asking.result(10)["did"] == desk.turns()[1]["did"] == did


def test_instead_of_a_yes_or_no(desk, monkeypatch):
    """The card that asks about a page goes away when the user writes something, or stops the answer."""
    url = "https://www.example.org/private"
    desk.relay.replies = [looks(scope.PAGE_TOOL, url=url, look_for="the date"), says("Then without it.")]
    monkeypatch.setattr(Addresses, "page", lambda self, url: (url, True))                # as if it was in the browsing history
    with ThreadPoolExecutor() as pool:
        asking = pool.submit(desk.api.ask, "What does that page say?", "one", "", interactive=True, web="auto")
        deadline = time.monotonic() + 10
        while "confirm" not in desk.api.chat_progress("one") and time.monotonic() < deadline:
            time.sleep(.01)
        assert desk.api.chat_progress("one")["confirm"]["wanted"][0]["page"] == url
        desk.add("Forget the page")
        out = asking.result(10)
    assert out["answer"] == "Then without it." and out["web"][0]["failed"] == "stopped" and "declined" not in out["web"][0]
    assert desk.relay.asked()[-1] == scope.ADDED + "Forget the page"


def test_what_was_said_before_the_question_about_a_page_is_no_answer_to_it(desk, monkeypatch):
    url = "https://www.example.org/private"
    desk.relay.replies = [desk.relay.held(looks(scope.PAGE_TOOL, url=url, look_for="the date")), says("Then without it.")]
    monkeypatch.setattr(Addresses, "page", lambda self, url: (url, True))
    asking = desk.begin("What does that page say?")
    desk.add("And who wrote it?")
    desk.relay.go()
    deadline = time.monotonic() + 10
    while "confirm" not in desk.api.chat_progress("one") and time.monotonic() < deadline:
        time.sleep(.01)
    time.sleep(.3)
    card = desk.api.chat_progress("one")["confirm"]                                      # it still waits for a yes or no
    assert not asking.done() and desk.api.web_answer({"c": "one", "id": card["id"], "yes": False}) == {"ok": True}
    out = asking.result(10)
    assert out["answer"] == "Then without it." and out["web"][0]["declined"] and "failed" not in out["web"][0]
    assert desk.relay.asked()[-1] == scope.ADDED + "And who wrote it?"


def test_the_web_button_was_switched_off_in_between(desk):
    desk.relay.replies = [desk.relay.held(looks(query="lunch")), says("At noon.")]
    asking = desk.begin("When was lunch?")
    desk.add("But stay offline", web="off")
    desk.relay.go()
    assert asking.result(10)["answer"] == "At noon."
    assert scope.WEB_TOOL in str(desk.relay.calls[0][1]["tools"]) and desk.relay.calls[1][1]["tools"] == desk.relay.calls[0][1]["tools"]
    assert desk.api._chat_progress == {}


def test_an_own_key(desk, monkeypatch):
    """Google can't be told to stop: its reply is just not waited for."""
    privacy.save_settings(desk.api.data_dir, privacy.Settings(ai_provider="gemini", ai_enabled=True, ai_model="test"))
    came, go, calls = threading.Event(), threading.Event(), []

    def google(req, timeout):
        body = json.loads(req.data) if req.data else None
        calls.append(body)
        came.set()
        go.wait(10)
        return io.BytesIO(json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": "At noon."}]}}]}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", google)
    with ThreadPoolExecutor() as pool:
        asking = pool.submit(desk.api.ask, "When was lunch?", "one", "", interactive=True)
        assert came.wait(10)
        desk.stop()
        out = asking.result(5)
        go.set()
    assert out.get("stopped") and out["answer"] == "" and out["points"] is None and len(calls) == 1


# ---- the answer while it is being written
WRITES = {"now": "writing"}


@pytest.fixture
def telling(desk):
    """The server says how far the AI is. page(key): what the page gets, as soon as `key` is there, or no longer."""
    def page(key, there=True):
        deadline = time.monotonic() + 10
        while (key in (now := desk.api.chat_progress("one"))) != there:
            assert time.monotonic() < deadline, now
            time.sleep(.01)
        return now
    desk.relay.me["features"].append("live")
    desk.page = page
    return desk


def test_the_page_gets_the_answer_as_it_is_written(telling):
    first, second = telling.relay.replies = [Following(), Following()]
    asking = telling.begin("When was lunch?")
    assert telling.relay.calls[0][1]["live"] is True and telling.page("stage")["stage"] == "request"
    first.tell({"title": "Looking at Monday"}, WRITES, {"text": "Let me"}, {"text": " look."})
    now = telling.page("text")
    assert now["stage"] == "writing" and now["title"] == "Looking at Monday" and "Let me look.".startswith(now["text"])
    first.tell({"again": True})                    # it looks something up after all
    now = telling.page("text", there=False)
    assert now["stage"] == "request" and "title" not in now
    first.end(looks(query="lunch"))
    assert telling.relay.began.acquire(timeout=10) and telling.page("did")["stage"] == "review"
    # It looks the way it will in the answer: private numbers hidden, and nothing that leads nowhere.
    written = "At noon [#100][#7], paid with 4111 1111 1111 1111.\n\nMenu: [the"
    second.tell(WRITES, {"text": written})
    shown = telling.page("text")["text"]
    assert shown.startswith("At noon [#100], paid with ") and "4111" not in shown and shown.endswith(".\n\nMenu:")
    second.end(says(written + " list](https://example.com/menu)"))
    out = asking.result(10)
    assert out["answer"] == shown + " [the list](https://example.com/menu)" and not telling.api.chat_progress("one")


@pytest.mark.parametrize("written, shown", [
    ("At noon [#1", "At noon"), ("At noon [#1]", "At noon"), ("At noon [", "At noon"), ("Oat milk (mem1", "Oat milk"),
    ("Oat milk [mem1, mem2] is", "Oat milk is"), ("燕麦奶【mem1】，还有（mem", "燕麦奶，还有"),
    ("See https://example.com/[link 3f", "See https://example.com/"), ("See https://example.com/[link 3fa92c]", "See https://example.com/a?key=1"),
    ("Pay [here](https://example.com/[link ", "Pay"), ("Pay [here](https://example.com/[link 3f", "Pay"),
    ("Pay [here](https://example.com/[link 3fa92c]", "Pay"), ("Pay [here](https://example.com/[link 3fa92c])", "Pay [here](https://example.com/a?key=1)"),
    ("The menu (see the second page", "The menu (see the second page"), ("- one\n- [two](https://exa", "- one"), ("- **two", "- **two**"),
    ("```\nx = [mem1]\n", "```\nx = [mem1]"), ("Noon\n[DeskMemory activity for this past turn] {}", "Noon")])
def test_marks_show_once_they_are_whole(written, shown):
    asker = ask.Asker(None, SimpleNamespace())
    asker.assistant, asker.notebook, asker.addresses.links = True, True, {"3fa92c": "https://example.com/a?key=1"}
    asker._begin_draft([{"role": "user", "parts": [{"text": "Hello"}]}], ask.Answer(text="", memory={"searches": []}), "request")
    asker.draft.hear({"text": written})
    assert asker.draft.so_far() == shown


def test_stopping_keeps_what_the_user_has_seen(telling, monkeypatch):
    monkeypatch.setattr(live, "PATIENCE", .1)      # the server doesn't say what was written, or what it has cost
    telling.relay.knows = False
    telling.relay.replies = [Following(WRITES, {"text": "At noon, and then [#1"})]
    asking = telling.begin("When was lunch?")
    assert telling.page("text")["text"] == "At noon, and then"
    telling.stop()
    out = asking.result(10)
    assert out["stopped"] and out["answer"] == "At noon, and then" and out["points"] is None


def test_an_interrupted_answer_leaves_no_words_behind(telling, monkeypatch):
    monkeypatch.setattr(live, "PATIENCE", .1)
    telling.relay.knows = False
    first, second = telling.relay.replies = [Following(WRITES, {"text": "Lunch"}), Following()]
    asking = telling.begin("When was lunch?")
    telling.page("text")
    telling.add("No, I mean dinner", now=True)
    assert telling.relay.began.acquire(timeout=10)
    assert "text" not in telling.api.chat_progress("one")
    first.tell(WRITES, {"text": " was at"})        # it goes on for a moment, but nobody listens
    second.tell(WRITES, {"text": "Dinner"})
    assert telling.page("text")["text"] == "Dinner"
    second.end(says("Dinner was at seven."))
    assert asking.result(10)["answer"] == "Dinner was at seven."


def test_a_lost_connection_begins_the_answer_again(telling, monkeypatch):
    waits = threading.Event()
    monkeypatch.setattr(ask.RelayProvider, "_wait", lambda *_: waits.wait(10))
    first, second = telling.relay.replies = [Following(WRITES, {"text": "Lunch was"}), Following()]
    asking = telling.begin("When was lunch?")
    telling.page("text")
    first.end()
    waits.set()
    assert telling.page("text", there=False)["stage"] == "request"
    second.end(says("At noon."))
    assert asking.result(10)["answer"] == "At noon."


def test_a_server_that_does_not_say_how_far_it_is(desk):
    desk.relay.replies = [out_of_points()]
    pause = desk.api.ask("When was lunch?", "one", "", interactive=True)
    assert "live" not in desk.relay.calls[0][1]
    # A reply that was held back for more points is there already.
    desk.relay.me["features"].append("live")
    desk.relay.replies = [says("At noon.")]
    assert desk.api.ask("", "one", interactive=True, resume_id=pause["resume_id"])["answer"] == "At noon."
    assert set(desk.relay.calls[1][1]) == {"allow_pause", "resume_id", "id"}


# ---- a summary while it is being written
DAY, MONDAY = "2026-11-25", "2026-11-23"
SUMMARY = {"day": DAY, "summary": "You worked on the **spring** plan.", "activities": [], "open_loops": []}
REPORT = {"week_of": MONDAY, "done": ["Finished the plan", "Compared two quotes"], "next": ["Ask Omar"]}


@pytest.fixture
def writing(telling):
    """write(what): the app asks for a summary. so_far(what, words): what the page gets, as soon as it is that."""
    settings = telling.api._settings()
    settings.ai_enabled = True
    privacy.save_settings(telling.api.data_dir, settings)
    start = datetime.strptime(DAY + " 09:00", "%Y-%m-%d %H:%M").timestamp()
    for n in range(24):
        telling.store.add(ts=start + n * 100, image_path="", dhash=str(n), app="WINWORD.EXE", window_title="Plan.docx - Word",
                          size=(1, 1), text=f"Spring plan, page {n}")

    def so_far(what, words):
        deadline = time.monotonic() + 10
        while (now := telling.api.summary_progress(what, {"day": DAY, "week": MONDAY}[what])) != words:
            assert time.monotonic() < deadline, now
            time.sleep(.01)
    with ThreadPoolExecutor() as pool:
        def write(what):
            running = pool.submit(*{"day": (telling.api.today_summary, DAY), "week": (telling.api.week_report, MONDAY)}[what])
            assert telling.relay.began.acquire(timeout=10)
            return running
        telling.write, telling.so_far = write, so_far
        yield telling


def test_the_page_gets_a_summary_as_it_is_written(writing):
    day, week = writing.relay.replies = [Following(), Following()]
    today, report = writing.write("day"), writing.write("week")          # both can be written at the same time
    assert all(body["live"] and body["purpose"] == "diary" for _, body in writing.relay.calls)
    whole = json.dumps(SUMMARY)
    day.tell(WRITES, {"text": "```json\n" + whole[:whole.index("plan")]})
    writing.so_far("day", {"summary": "You worked on the **spring**", "ended": False})
    writing.so_far("week", {})
    assert writing.api.summary_progress("day", "2026-11-24") == writing.api.summary_progress("", "") == {}
    day.tell({"text": whole[whole.index("plan"):whole.index("[]")]})
    writing.so_far("day", {"summary": SUMMARY["summary"], "ended": True})
    week.tell(WRITES, {"text": json.dumps(REPORT)[:-30]})
    writing.so_far("week", {"done": ["Finished the plan", "Compared two"]})
    day.end(says(whole))
    week.end(says(json.dumps(REPORT)))
    assert today.result(10)["summary"]["summary"] == SUMMARY["summary"]
    assert {key: report.result(10)["report"][key] for key in ("done", "next")} == {key: REPORT[key] for key in ("done", "next")}
    assert writing.api.summary_progress("day", DAY) == writing.api.summary_progress("week", MONDAY) == {}


def test_a_summary_that_has_to_be_written_again(writing):
    """Its beginning goes away: the AI made a mistake in it, or the connection broke."""
    first, second = writing.relay.replies = [Following(WRITES, {"text": '{"summary": "You did "a lot""'}), Following()]
    today = writing.write("day")
    writing.so_far("day", {"summary": "You did", "ended": True})
    first.end(says('{"summary": "You did "a lot""'))
    writing.so_far("day", {})
    second.tell(WRITES, {"text": '{"summary": "You worked'})
    writing.so_far("day", {"summary": "You", "ended": False})
    second.end(says(json.dumps(SUMMARY)))
    assert today.result(10)["summary"]["summary"] == SUMMARY["summary"] and diary.saved(writing.store, DAY)


def test_a_summary_that_fails(writing, monkeypatch):
    monkeypatch.setattr(ask.RelayProvider, "_wait", lambda *_: None)
    lost = Following(WRITES, {"text": '{"summary": "You worked'})
    writing.relay.replies = [lost, *[(500, {"detail": "no"})] * 9]
    today = writing.write("day")
    writing.so_far("day", {"summary": "You", "ended": False})
    lost.end()
    assert today.result(10)["error"].startswith("Relay 500") and writing.api.summary_progress("day", DAY) == {}


def test_a_summary_from_a_server_that_does_not_say_how_far_it_is(writing):
    writing.relay.me["features"].remove("live")
    writing.relay.replies = [writing.relay.held(says(json.dumps(REPORT)))]
    report = writing.write("week")
    assert writing.api.summary_progress("week", MONDAY) == {} and "live" not in writing.relay.calls[0][1]
    writing.relay.go()
    assert report.result(10)["report"]["done"] == REPORT["done"]
