"""What the AI remembers, through the app: from one chat to the next, under each answer, and in Settings."""
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from http.server import ThreadingHTTPServer

import pytest

from deskmemory import ask, diary, learn, memories, privacy, web
from deskmemory.store import Store
from server import memory_scope as scope

MAX = ["assistant", "auto_web", "memory", "auto_memory", "past_chats"]


class AI:
    """Answers with what the test says, and keeps what it was sent."""
    def __init__(self):
        self.steps, self.notes, self.old, self.seen, self.read = [], [], [], [], []

    def step(self, provider, system, contents, tools=None, **kw):
        self.contents = json.loads(json.dumps(contents))
        self.seen.append({"system": system, "tools": [t["name"] for t in tools or []],
                          "sent": "\n".join(p.get("text", "") for p in contents[-1]["parts"]),
                          "got": [p["functionResponse"]["response"] for p in contents[-1]["parts"] if "functionResponse" in p]})
        reply = self.steps.pop(0) if self.steps else "好的。"
        part = {"text": reply} if isinstance(reply, str) else {"functionCall": {"name": reply[0], "args": reply[1]}}
        return {"role": "model", "parts": [part]}

    def remember(self, provider, body):
        scope.learning(body)
        if body["task"] == "titles":           # test_learn.py
            return {"titles": [""] * len(body["chats"])}
        self.read.append(body)
        if body["task"] == "cues":
            return {"cues": [["x"]] * len(body["memories"])}
        found = self.old if body["task"] == "chats" else self.notes          # either can come first
        return scope.learned(body, json.dumps({"changes": found.pop(0) if found else []}, ensure_ascii=False))


@pytest.fixture
def app(tmp_path, monkeypatch):
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay", ai_relay_url="https://relay.invalid"))
    store = Store(tmp_path / "screenmemory.db", key=bytes(range(32)), threads=True)
    ai, account = AI(), {"signed_in": True, "user": "fixture", "plan": "max", "why": "paid", "ai": True, "models": ["m"],
                         "features": list(MAX), "points_limit": 60000, "points_used": 0, "credits": 0}
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "synthetic")
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: account)
    monkeypatch.setattr(ask.RelayProvider, "step", lambda self, *a, **kw: ai.step(self, *a, **kw))
    monkeypatch.setattr(ask.RelayProvider, "remember", lambda self, body: ai.remember(self, body))
    api = web.Api(store, tmp_path)
    api.ai, api.account = ai, account
    yield api
    api.memory.close()
    api.team.close()
    store.close()


def say(api, text, chat="c1"):
    out = api.ask(text, chat, interactive=True)
    assert "error" not in out, out
    return out


def noted(api, out, chat="c1"):
    """As the page does: look until the message has been read."""
    for _ in range(200):
        now = api.memories_noted(chat, out["ts"])
        if not now["busy"]:
            return now["mem"]["changes"]
        time.sleep(.02)
    raise AssertionError("still reading")


def test_told_in_one_chat_known_in_the_next(app):
    app.ai.steps = [("save_memory", {"text": "妈妈不吃辣", "kind": "person", "when": ["吃饭", "点菜"]}), "记住了。"]
    first = say(app, "记住：妈妈不吃辣")
    change, = first["mem"]["changes"]
    assert (change["op"], change["text"], change["status"], change["undo"]) == ("new", "妈妈不吃辣", "active", True)

    app.ai.steps = ["推荐松月小馆，有不辣的菜。\n[mem1]"]
    second = say(app, "周五带爸妈去哪吃比较好？", "c2")
    assert "妈妈不吃辣" in app.ai.seen[-1]["sent"] and second["answer"] == "推荐松月小馆，有不辣的菜。"
    used, = second["mem"]["used"]
    assert (used["text"], used["source"], used["day"]) == ("妈妈不吃辣", "chat", date.today().isoformat())
    assert second["mem"]["changes"] == [] and app.chat_get("c2")["turns"][0]["mem"] == second["mem"]
    # The follow-up doesn't mention food, but the same memory still matters.
    say(app, "那周六呢？", "c2")
    assert "妈妈不吃辣" in app.ai.seen[-1]["sent"]

    app.memories_set({"op": "delete", "id": used["id"]})
    turns = app.chat_get("c2")["turns"]
    assert turns[0]["mem"]["used"] == [] and "妈妈不吃辣" not in json.dumps(turns, ensure_ascii=False)
    say(app, "周日带妈妈吃什么？", "c3")
    assert scope.MEMORIES not in app.ai.seen[-1]["sent"]


def test_max_notes_things_down_by_itself(app):
    app.ai.notes = [[{"op": "add", "text": "对花生过敏", "kind": "me", "quote": "对花生过敏", "private": True},
                     {"op": "add", "text": "在杭州做室内设计", "kind": "me", "quote": "我在杭州做室内设计"}]]
    updated = app.chat_list()["chats"]
    out = say(app, "我在杭州做室内设计，对花生过敏，推荐一家做拿铁好喝的店")
    assert "mem" not in out and not updated
    asked, new = sorted(noted(app, out), key=lambda c: c["status"], reverse=True)
    assert (asked["text"], asked["status"]) == ("对花生过敏", "pending") and new["text"] == "在杭州做室内设计"
    assert [r["text"] for r in app.memories_get()["pending"]] == ["对花生过敏"]
    app.memories_set({"op": "accept", "id": asked["id"]})
    app.memories_set({"op": "undo", "what": "new", "id": new["id"], "c": "c1"})
    shown = app.memories_noted("c1", out["ts"])["mem"]["changes"]
    assert [(c["text"], c["status"]) for c in shown] == [("对花生过敏", "active")]
    assert [r["text"] for r in app.memories_get()["memories"]] == ["对花生过敏"]
    # Taken back: saying it again doesn't bring it back.
    app.ai.notes = [[{"op": "add", "text": "在杭州做室内设计", "kind": "me", "quote": "我在杭州做室内设计"}]]
    assert noted(app, say(app, "我在杭州做室内设计，怎么报价？")) == []


def test_what_was_said_before_max_is_read_once_and_the_bell_says_so(app):
    then = time.time() - 40 * 86400
    turns = [{"q": "我在杭州做室内设计，怎么报价", "answer": "先看面积。", "ts": then}, {"q": "我对花生过敏，点心买哪种", "answer": "米糕。", "ts": then + 9}]
    with app.store.lock, app.store.conn:
        app.store.conn.execute("INSERT INTO chats VALUES ('old', '报价', ?, ?, ?)", (then, then + 9, json.dumps(turns, ensure_ascii=False)))
    app.ai.old = [[{"op": "add", "text": "在杭州做室内设计", "kind": "me", "quote": "我在杭州做室内设计"},
                   {"op": "add", "text": "对花生过敏", "kind": "me", "quote": "我对花生过敏", "private": True}]]
    say(app, "明天天气怎么样，要带伞吗")
    for _ in range(200):
        if app.notices()["items"]:
            break
        time.sleep(.02)
    note, = app.notices()["items"]
    assert (note["kind"], note["args"], note["read"]) == ("learned", ["1", "1"], False)
    old, = [b for b in app.ai.read if b["task"] == "chats"]
    assert [m["text"] for m in old["said"]] == [t["q"] for t in turns]
    now = app.memories_get()
    assert [r["text"] for r in now["memories"]] == ["在杭州做室内设计"] and [r["text"] for r in now["pending"]] == ["对花生过敏"]
    say(app, "我这行一般怎么给客户报价？室内设计的", "c2")
    assert "在杭州做室内设计" in app.ai.seen[-1]["sent"]
    app.chat_delete({"id": "old"})
    assert app.memories_get()["pending"] == []             # its open question goes with the chat, what is noted stays


def test_a_change_can_be_taken_back(app):
    row, _ = memories.add(app.store, "住在城东", "me", "chat", source_date="2026-01-05")
    app.ai.steps = [("save_memory", {"text": "住在城西", "kind": "me", "replaces": "mem1"}), "更新了。"]
    change, = say(app, "记一下，我搬到城西住了")["mem"]["changes"]
    assert (change["op"], change["text"], change["undo"]) == ("changed", "住在城西", True)
    app.memories_set({"op": "undo", "id": change["id"], "was": change["was"], "c": "c1"})
    assert [r["text"] for r in app.memories_get()["memories"]] == ["住在城东"]
    assert app.chat_get("c1")["turns"][0]["mem"]["changes"] == []

    app.ai.steps = [("forget_memory", {"ids": ["mem1"]}), "忘掉了。"]
    change, = say(app, "忘掉我住在哪里")["mem"]["changes"]
    assert (change["op"], change["text"], change["undo"]) == ("forgot", "住在城东", True)
    assert app.memories_get()["memories"] == []
    app.memories_set({"op": "undo", "id": change["id"], "was": change["was"], "c": "c1"})
    assert [r["text"] for r in app.memories_get()["memories"]] == ["住在城东"]
    # Once the app was closed, its words are gone for good: said without them, and without Undo.
    app.memories_set({"op": "delete", "id": row["id"]})
    app.ai.steps = []
    app.memory.was.clear()
    turns = app.chat_get("c1")["turns"]
    assert "住在城东" not in json.dumps([t.get("mem") for t in turns], ensure_ascii=False)


def test_an_older_note_that_no_longer_holds_is_not_shown(app):
    app.ai.steps = [("save_memory", {"text": "住在城西", "kind": "me"}), "好。"]
    row, = say(app, "记住我住在城西")["mem"]["changes"]
    shown = lambda chat: [c["text"] for t in app.chat_get(chat)["turns"] for c in t["mem"]["changes"]]
    app.ai.steps = [("save_memory", {"text": "住在城南", "kind": "me", "replaces": "mem1"}), "好。"]
    say(app, "更正一下，我搬到城南了", "c2")
    assert shown("c1") == [] and shown("c2") == ["住在城南"]
    app.memories_set({"op": "edit", "id": row["id"], "text": "住在城南的江边"})
    assert shown("c2") == ["住在城南的江边"], "corrected by hand: still what came of it"


def test_a_deleted_chat_takes_its_open_questions_with_it(app):
    app.ai.notes = [[{"op": "add", "text": "对花生过敏", "kind": "me", "quote": "我对花生过敏"},
                     {"op": "add", "text": "在杭州工作", "kind": "me", "quote": "在杭州工作"}]]
    noted(app, say(app, "我对花生过敏，在杭州工作，午饭吃什么好？"))
    assert len(app.memories_get()["pending"]) == 1
    app.chat_delete({"id": "c1"})
    now = app.memories_get()
    assert now["pending"] == [] and [r["text"] for r in now["memories"]] == ["在杭州工作"]


@pytest.mark.parametrize("features, sent, noting", [
    (MAX, True, True), (["assistant", "auto_web", "memory"], True, False), (["assistant", "auto_web"], False, False), ([], False, False)])
def test_what_each_plan_includes(app, features, sent, noting):
    app.account["features"] = features
    say(app, "法国的首都是哪", "c0")
    assert scope.CHATS_TOOL not in app.ai.seen[-1]["tools"], "no other chat to look into yet"
    memories.add(app.store, "妈妈不吃辣", "person")
    out = say(app, "带妈妈吃什么好？")
    assert ("妈妈不吃辣" in app.ai.seen[-1]["sent"]) is sent and ("noting" in out) is noting
    assert ("recall_memories" in app.ai.seen[-1]["tools"]) is sent
    assert (scope.CHATS_TOOL in app.ai.seen[-1]["tools"]) is noting
    assert len(app.memories_get()["memories"]) == 1, "always there to see and delete"


def test_turned_off_nothing_goes_along_and_nothing_is_noted(app):
    memories.add(app.store, "妈妈不吃辣", "person")
    assert app.memories_set({"op": "prefs", "prefs": {"use": False}})["prefs"] == {"use": False, "learn": False, "diary": False}
    out = say(app, "带妈妈吃什么好？")
    assert "妈妈不吃辣" not in app.ai.seen[-1]["sent"] and "noting" not in out and "mem" not in out
    app.memories_set({"op": "prefs", "prefs": {"use": True, "learn": False}})
    out = say(app, "带妈妈吃什么好？")
    assert "妈妈不吃辣" in app.ai.seen[-1]["sent"] and "noting" not in out


def test_the_memory_window(app):
    assert app.memories_get() == {"memories": [], "pending": [], "prefs": {"use": True, "learn": True, "diary": False}, "full": False}
    out = app.memories_set({"op": "add", "text": "  老板  姓高 "})
    row, = out["memories"]
    assert out["id"] == row["id"] and (row["text"], row["kind"], row["source"], row["day"]) == (
        "老板 姓高", "person", "manual", date.today().isoformat())
    assert app.memories_set({"op": "add", "text": "我的密码是 hunter2024"}) == {"error": "private"}
    assert app.memories_set({"op": "edit", "id": row["id"], "text": "身份证 11010519491231002X"}) == {"error": "private"}
    with pytest.raises(ValueError):
        app.memories_set({"op": "add", "text": " \n"})
    out = app.memories_set({"op": "edit", "id": row["id"], "text": "老板姓郭"})
    assert [(r["id"], r["text"]) for r in out["memories"]] == [(row["id"], "老板姓郭")]
    assert app.memories_set({"op": "edit", "id": "gone", "text": "x y"}) == {"error": "gone"}
    app.memories_set({"op": "add", "text": "喜欢粤菜"})
    out = app.memories_set({"op": "pin", "id": row["id"], "on": True})
    assert [(r["text"], r["pinned"]) for r in out["memories"]] == [("老板姓郭", 1), ("喜欢粤菜", 0)]
    out = app.memories_set({"op": "delete", "id": row["id"]})
    assert [r["text"] for r in out["memories"]] == ["喜欢粤菜"]
    out = app.memories_set({"op": "undo", "was": out["undo"]})
    assert [(r["text"], r["pinned"]) for r in out["memories"]] == [("老板姓郭", 1), ("喜欢粤菜", 0)]
    assert app.memories_set({"op": "clear"})["memories"] == [] and not app.memory.was
    with pytest.raises(ValueError):
        app.memories_set({"op": "drop"})


def test_cues_are_made_for_what_was_added_or_imported(app):
    app.memories_set({"op": "add", "text": "老板姓高"})
    app.import_data({"action": "memories", "source": "chatgpt", "items": [{"text": "Likes tea"}]})
    for _ in range(200):
        if all(r["cues"] == "x" for r in memories.rows(app.store)):
            break
        time.sleep(.02)
    assert {t for b in app.ai.read for t in b["memories"]} == {"老板姓高", "Likes tea"}


def test_with_automatic_ai_turned_off_nothing_is_sent_on_its_own(app, tmp_path):
    settings = privacy.load_settings(tmp_path)
    settings.ai_enabled = False
    privacy.save_settings(tmp_path, settings)
    app.memories_set({"op": "add", "text": "老板姓高"})
    app.memories_set({"op": "prefs", "prefs": {"diary": True}})
    assert app._memory_ai(False) == (None, ())
    time.sleep(.1)
    assert not app.ai.read
    app.account["signed_in"] = False
    app._me = None


def test_deleting_the_records_takes_what_was_learned_from_them(app):
    day = (date.today() - timedelta(days=2)).isoformat()
    memories.add(app.store, "在准备 12 月的报价单", "project", "diary", status="pending", source_ref=day, source_date=day)
    memories.add(app.store, "老板姓高", "person", "diary", source_ref=day, source_date=day)
    app.store.set_meta(diary.META + day, "{}")
    start = time.mktime(time.strptime(day, "%Y-%m-%d"))
    app.forget({"start": start, "end": start + 3600}, ticket_ok=True)
    now = app.memories_get()
    assert now["pending"] == [] and [r["text"] for r in now["memories"]] == ["老板姓高"], "kept: the user said yes to it"
    app.memories_set({"op": "delete", "id": now["memories"][0]["id"]})
    assert app.memory.was
    app.forget({"all": True}, ticket_ok=True)
    assert not app.memory.was and not app.store.conn.execute("SELECT * FROM memories").fetchall()


def test_over_http(app):
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(app, "t0ken", 0))
    server.RequestHandlerClass = web.make_handler(app, "t0ken", server.server_port)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", headers={"X-Token": "t0ken"},
                                     data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)
    try:
        assert call("/api/memories", {"op": "add", "text": "妈妈不吃辣"})["memories"][0]["text"] == "妈妈不吃辣"
        assert len(call("/api/memories")["memories"]) == 1
        app.ai.notes = [[{"op": "add", "text": "Lives in Leeds", "kind": "me", "quote": "I live in Leeds"}]]
        out = say(app, "I live in Leeds now, any good bakeries?")
        noted(app, out)
        now = call(f"/api/memories/noted?c=c1&ts={json.dumps(out['ts'])}")
        assert [c["text"] for c in now["mem"]["changes"]] == ["Lives in Leeds"] and now["busy"] is False
        with pytest.raises(urllib.error.HTTPError):
            call("/api/memories", {"op": "nonsense"})
    finally:
        server.shutdown()
        server.server_close()


def test_closing_waits_for_the_database(tmp_path, monkeypatch):
    """The thread must not touch a database that is being closed: that takes the whole app down."""
    store = Store(tmp_path / "t.db", key=bytes(range(32)), threads=True)
    memories.add_many(store, [{"text": f"Fact number {i}"} for i in range(2000)], "manual")
    asked, answer = threading.Event(), threading.Event()

    class Slow:
        def remember(self, body):
            asked.set()
            answer.wait(5)
            return {"cues": [["x"]] * len(body["memories"])}
    made = learn.Learner(store, lambda asked: (Slow(), ["memory"]))
    made.wake()
    assert asked.wait(5)
    threading.Timer(.2, answer.set).start()
    made.close()
    assert not made._thread.is_alive()
    store.close()


def test_a_long_chat(app):
    """What the turns keep for the AI stays off the page, and the summary is written in the background."""
    app.account["chat"] = {"most": 24000, "short": 4000}
    long = "一句有内容的话。" * 100
    app.ai.steps = [long] * 30
    read = app.ai.remember
    app.ai.remember = lambda provider, body: (scope.learning(body), {"recap": f"到 {body['exchanges'][-1]['q']} 为止"})[1] \
        if body["task"] == "recap" else read(provider, body)
    app.ask("问题 0", "c1", interactive=True, attach={"name": "合同.txt", "text": "押金两个月"})
    for i in range(1, 25):
        say(app, f"问题 {i}")
    for _ in range(200):
        if any(t.get("recap") for t in app.chat_get("c1", whole=True)["turns"]):
            break
        time.sleep(.02)
    turns = app.chat_get("c1", whole=True)["turns"]
    done = [i for i, t in enumerate(turns) if t.get("recap")]
    assert done and turns[done[0]]["recap"] == f"到 问题 {done[0]} 为止"
    assert "押金两个月" in turns[0]["file"] and "押金两个月" in str(app.ai.seen[-1]["system"]) + str(app.ai.contents)
    page = json.dumps(app.chat_get("c1"), ensure_ascii=False)
    assert "押金两个月" not in page and "recap" not in page and "window" not in page and '"att": "合同.txt"' in page


def test_a_server_that_says_nothing_about_long_chats(app):
    for i in range(12):
        say(app, f"问题 {i}")
    assert len(app.ai.contents) == 2 * 8 + 1 and "window" not in app.chat_get("c1", whole=True)["turns"][-1]
