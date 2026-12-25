"""A question in a project, through the local API with a fake AI: what goes along, what is kept where, what goes wrong."""
import json
import time
from types import SimpleNamespace

import pytest

from deskmemory import ask, memories, projects
from deskmemory.ask import Asker
from server import memory_scope as scope
from test_memory_web import app as memory_app, noted, say  # noqa: F401

pytestmark = pytest.mark.usefixtures("fine_clock")


@pytest.fixture
def app(memory_app):  # noqa: F811
    memory_app.account["features"].append("projects")
    memory_app.team.wake = lambda: None                    # nothing goes on by itself here
    memory_app.fair = projects.add(memory_app.store, {"name": "秋季展会", "rules": "先说结论，金额写人民币。"})
    return memory_app


def inside(api, text, chat="c1", **more):
    out = api.ask(text, chat, interactive=True, project=api.fair["id"], **more)
    assert "error" not in out, out
    return out


def went_along(api, monkeypatch):
    """What each request carries besides the messages."""
    seen, step = [], ask.RelayProvider.step
    monkeypatch.setattr(ask.RelayProvider, "step", lambda self, *a, **kw: seen.append(dict(self.more)) or step(self, *a, **kw))
    return seen


# ---- the first question puts the chat in the project
def test_the_first_question_makes_a_chat_one_of_the_project(app, monkeypatch):
    seen = went_along(app, monkeypatch)
    projects.put(app.store, "c1", app.fair["id"], "chat", {"rules": "只比价格。", "effort": "high"})         # set before anything was said
    inside(app, "哪家便宜？")
    given = seen[0]["project"]
    assert (given["rules"], given["chat"], seen[0]["effort"]) == ("先说结论，金额写人民币。", "只比价格。", "high") and "id" not in given
    assert scope.project_parts(given) and "人民币" not in app.ai.seen[0]["system"]                          # our server puts it in
    listed, = app.chat_list()["chats"]
    assert (listed["project"], listed["state"]) == (app.fair["id"], "new")
    say(app, "那运费呢？")                                                                                  # the page needn't say it again
    assert seen[1] == seen[0]
    app.ask("别的事", "c1", interactive=True, project="gone")
    assert app.chat_list()["chats"][0]["project"] == app.fair["id"]
    say(app, "明天吃什么？", "c2")
    assert seen[-1] == {} and "project" not in app.chat_list()["chats"][0]
    inside(app, "也放进来吧", "c2")                                                                         # it had begun outside
    assert seen[-1]["project"]["name"] == "秋季展会"


def test_a_change_counts_from_the_next_question(app, monkeypatch):
    seen = went_along(app, monkeypatch)
    inside(app, "哪家便宜？")
    app.projects_set({"op": "set", "id": app.fair["id"], "set": {"rules": "金额写美元。"}})
    app.projects_set({"op": "chat", "id": app.fair["id"], "chat": "c1", "set": {"records": False}})
    say(app, "那运费呢？")
    assert seen[-1]["project"]["rules"] == "金额写美元。" and seen[-1]["project"]["records"] is False
    assert "search_screen" in app.ai.seen[0]["tools"] and not scope.TOOL_NAMES & set(app.ai.seen[-1]["tools"])
    app.projects_set({"op": "move", "id": "", "chats": ["c1"]})
    say(app, "那交期呢？")
    assert seen[-1] == {} and "search_screen" in app.ai.seen[-1]["tools"]


def test_the_clipboard_is_on_this_computer_too(app):
    copied = {"id": 1, "ts": time.time(), "app": "记事本", "kind": "text", "value": "订单 DEMO-88"}
    app.clips = SimpleNamespace(history=SimpleNamespace(prefs={"ai": "1"}, matches=lambda q: [copied]))
    assert inside(app, "我刚才复制的订单是哪个？")["clips"] == [copied] and "DEMO-88" in app.ai.seen[-1]["sent"]
    projects.set_chat(app.store, "c1", {"records": False})
    assert inside(app, "我刚才复制的订单是哪个？")["clips"] == [] and "DEMO-88" not in app.ai.seen[-1]["sent"]


# ---- never an answer that ignores the instructions
@pytest.mark.parametrize("account, error", [
    ({"features": ["assistant", "memory"]}, "projects_off"), ({"features": []}, "projects_off"),
    (ask.ProviderError("can't reach the DeskMemory server: offline"), "can't reach the DeskMemory server: offline"),
    (ask.ProviderError("Relay 401 (sign in again): expired", 401), "Relay 401")])
def test_without_a_server_that_knows_projects_nothing_is_asked(app, monkeypatch, account, error):
    def me(self):
        if isinstance(account, Exception):
            raise account
        return {**app.account, **account}
    monkeypatch.setattr(ask.RelayProvider, "me", me)
    out = app.ask("哪家便宜？", "c1", interactive=True, project=app.fair["id"])
    assert out == {"error": error} and app.ai.seen == []
    assert app.store.conn.execute("SELECT COUNT(*) FROM chats").fetchone()[0] == 0                          # the page keeps the question


# ---- files
def test_the_ai_reads_the_files_it_needs(app):
    projects.add_file(app.store, app.fair["id"], {"name": "展位", "text": "B12，3 米 × 6 米"})
    inside(app, "展位多大？")
    assert scope.PROJECT_TOOL not in app.ai.seen[-1]["tools"]                                               # short: it goes along whole
    projects.add_file(app.store, app.fair["id"], {"name": "报价单", "text": "展架配件，单价 12 元。\n" * 700 + "户外灯具 A 款，单价 320 元。"})
    app.ai.steps = [(scope.PROJECT_TOOL, {"query": "灯具 单价"}), (scope.PROJECT_TOOL, {"file": "报价单", "part": 2}), "320 元。"]
    out = inside(app, "灯具多少钱？")
    first, second = (json.loads(x["got"][0]["result"]) for x in app.ai.seen[-2:])
    assert first["results"][0]["file"] == "报价单" and "320 元" in first["results"][0]["text"] and second["part"] == 2
    assert scope.PROJECT_TOOL in app.ai.seen[-1]["tools"] and out["answer"] == "320 元。"
    app.ai.steps = []
    checked = say(app, "你刚才查了吗？")
    assert "项目资料" in checked["answer"] and "灯具 单价" in checked["answer"]
    # A chat of another project, or of none, can't read them.
    app.ai.steps = [(scope.PROJECT_TOOL, {"query": "灯具"}), "没有。"]
    say(app, "灯具多少钱？", "c2")
    assert "error" in app.ai.seen[-1]["got"][0]["result"]


# ---- memories
def test_what_is_remembered_in_the_project_stays_there(app, monkeypatch):
    seen = went_along(app, monkeypatch)
    memories.add(app.store, "妈妈不吃辣", "person", cues="吃饭")
    projects.change(app.store, app.fair["id"], {"own": True})
    app.ai.steps = [("save_memory", {"text": "展位在 B12", "kind": "project"}), "记住了。"]
    change, = inside(app, "记住：展位在 B12")["mem"]["changes"]
    assert (change["op"], change["text"], change["undo"]) == ("new", "展位在 B12", True)
    assert [m["text"] for m in app.memories_get()["memories"]] == ["妈妈不吃辣"]
    open_, = [app.project_get(app.fair["id"])["memories"]]
    assert [m["text"] for m in open_] == ["展位在 B12"]

    app.ai.steps = [("save_memory", {"text": "展位换到 B14", "kind": "project", "replaces": "p1"}), "改好了。\n[p1]"]
    out = inside(app, "更正一下，展位换到 B14 了", "c2")
    assert seen[-1]["project"]["memory"] == ["展位在 B12"] and out["answer"] == "改好了。"
    change, = out["mem"]["changes"]
    assert (change["op"], change["text"]) == ("changed", "展位换到 B14")
    say(app, "展位在哪？", "c3")
    assert "B14" not in json.dumps(app.ai.seen[-1], ensure_ascii=False)                                     # another chat doesn't know it
    app.memories_set({"op": "undo", "what": "changed", "id": change["id"], "was": change["was"], "c": "c2"})
    assert [m["text"] for m in projects.remembered(app.store, app.fair["id"])] == ["展位在 B12"]
    assert app.chat_get("c2")["turns"][0]["mem"]["changes"] == []

    app.ai.steps = [("forget_memory", {"ids": ["p1"]}), "忘掉了。"]
    change, = inside(app, "忘掉展位的事", "c2")["mem"]["changes"]
    assert (change["op"], change["text"]) == ("forgot", "展位在 B12") and projects.remembered(app.store, app.fair["id"]) == []
    app.memories_set({"op": "undo", "what": "forgot", "id": change["id"], "was": change["was"], "c": "c2"})
    assert [m["text"] for m in projects.remembered(app.store, app.fair["id"])] == ["展位在 B12"]
    # Taking back what was new takes it out of the project.
    app.ai.steps = [("save_memory", {"text": "样品找阿青", "kind": "project"}), "记住了。"]
    change, = inside(app, "记住样品找阿青", "c4")["mem"]["changes"]
    app.memories_set({"op": "undo", "what": "new", "id": change["id"], "c": "c4"})
    assert [m["text"] for m in projects.remembered(app.store, app.fair["id"])] == ["展位在 B12"]


def test_what_max_notes_by_itself_goes_into_the_project(app):
    projects.change(app.store, app.fair["id"], {"own": True})
    said = "我们的展位在 B12，我对花生过敏"
    app.ai.notes = [[{"op": "add", "text": "展位在 B12", "kind": "project", "quote": "展位在 B12"},
                     {"op": "add", "text": "对花生过敏", "kind": "me", "quote": "对花生过敏", "private": True}]]
    out = inside(app, said)
    assert out["noting"]
    change, = noted(app, out)
    assert (change["text"], change["status"], change["undo"]) == ("展位在 B12", "active", True)
    assert app.memories_get()["memories"] == [] == app.memories_get()["pending"]                            # nothing private, nothing outside
    app.ai.notes = [[{"op": "change", "id": "mem1", "text": "展位换到 B14", "kind": "project", "quote": "换到 B14"}]]
    change, = noted(app, inside(app, "展位换到 B14 了", "c2"), "c2")
    assert change["op"] == "changed" and [m["text"] for m in projects.remembered(app.store, app.fair["id"])] == ["展位换到 B14"]
    assert app.ai.read[-1]["known"][0]["text"] == "展位在 B12"


def test_a_chat_without_the_memories(app):
    memories.add(app.store, "妈妈不吃辣", "person", cues="吃饭")
    say(app, "帆船怎么逆风走", "old")
    projects.change(app.store, app.fair["id"], {"memory": False})
    app.ai.notes = [[{"op": "add", "text": "在杭州", "kind": "me", "quote": "我在杭州"}]]
    out = inside(app, "我在杭州，带妈妈去哪吃饭？")
    assert "noting" not in out and not app.memory.waiting("c1") and "不吃辣" not in json.dumps(app.ai.seen[-1], ensure_ascii=False)
    assert not scope.MEMORY_NAMES & set(app.ai.seen[-1]["tools"]) and scope.CHATS_TOOL not in app.ai.seen[-1]["tools"]
    projects.set_chat(app.store, "c1", {"memory": True})
    inside(app, "带妈妈去哪吃饭？")
    assert "不吃辣" in app.ai.seen[-1]["sent"] and scope.CHATS_TOOL in app.ai.seen[-1]["tools"]


def test_a_project_with_its_own_memories_keeps_its_chats_to_itself(app):
    inside(app, "帆船展台怎么搭", "in1")
    say(app, "帆船怎么逆风走", "out1")

    def found(chat):
        app.ai.steps = [(scope.CHATS_TOOL, {"query": "帆船"}), "好。"]
        say(app, "帆船的事，之前聊过什么", chat)
        app.ai.steps = []
        return {r["user"] for r in json.loads(app.ai.seen[-1]["got"][0]["result"])["results"] if "聊过什么" not in r["user"]}
    app.projects_set({"op": "chat", "id": app.fair["id"], "chat": "in2", "set": {}})
    assert found("in2") == found("out2") == {"帆船展台怎么搭", "帆船怎么逆风走"}
    projects.change(app.store, app.fair["id"], {"own": True})
    assert found("in2") == {"帆船展台怎么搭"} and found("out2") == {"帆船怎么逆风走"}


def test_a_chat_goes_by_the_name_that_the_user_sees(app, monkeypatch):
    """The main chat has a title like any other, which is on no page. The AI and the list of steps don't use it."""
    settings = app._settings()
    settings.ui_lang = "zh-Hans"
    monkeypatch.setattr(app, "_settings", lambda: settings)
    main = app.fair["main"]
    inside(app, "帆船展台怎么搭", main)
    inside(app, "帆船的运费", "in1")
    app.projects_set({"op": "chat", "id": app.fair["id"], "chat": "in2", "set": {}})
    ways = {"query": "帆船"}, {"since": time.strftime("%Y-%m-%d")}, {"id": main + "#1"}         # by words, by days, one in full

    def called(chat):
        app.ai.steps = [*((scope.CHATS_TOOL, args) for args in ways), "好。"]
        out = say(app, "之前聊过什么", chat)
        found, days, whole = (json.loads(x["got"][0]["result"]) for x in app.ai.seen[-3:])
        assert out["did"][-1]["chat"] == whole["chat"]
        return whole["chat"], *({x["chat"] for x in some["results"]} for some in (found, days))
    assert called("in2") == ("主对话", {"主对话", "帆船的运费"}, {"主对话", "帆船的运费"})
    outside = {"秋季展会 · 主对话", "秋季展会 · 帆船的运费"}
    assert called("out") == ("秋季展会 · 主对话", outside, outside | {"秋季展会 · 之前聊过什么"})


# ---- a question that stops halfway goes on with the project it was asked with
def test_a_paused_question_goes_on_with_its_project(app, monkeypatch):
    seen, step, held = went_along(app, monkeypatch), ask.RelayProvider.step, [True]

    def out_of_points(self, *a, **kw):
        if held:
            error = ask.ProviderError("Insufficient points to finish answer", 429)
            error.quota, error.required_points, error.expires_at = "points", 30, time.time() + 9e5
            self.resume_id = "ticket"
            raise error
        return step(self, *a, **kw)
    monkeypatch.setattr(ask.RelayProvider, "step", out_of_points)
    pause = app.ask("哪家便宜？", "c1", interactive=True, project=app.fair["id"])
    assert pause["paused"]
    held.clear()
    projects.change(app.store, app.fair["id"], {"rules": "金额写美元。"})
    out = app.ask("", "c1", interactive=True, resume_id=pause["resume_id"])
    assert out["answer"] == "好的。" and seen[0]["project"]["rules"] == "先说结论，金额写人民币。"


# ---- with a Google key of the user's own there is no server in between
def test_with_a_key_of_ones_own_the_app_puts_it_in(app):
    projects.set_chat(app.store, app.fair["main"], {"rules": "只比价格。", "records": False})
    seen = []

    def step(system, contents, tools, **kw):
        seen.append(SimpleNamespace(system=system, tools=[t["name"] for t in tools or []]))
        return {"role": "model", "parts": [{"text": "好。"}]}
    asker = Asker(app.store, SimpleNamespace(step=step, model="gemini-4-carbon", thinking=""))
    how = projects.answers(app.store, app.fair["main"])
    asker.assistant, asker.records, asker.effort, asker.project = True, how["records"], "low", projects.brief(app.store, how)
    asker.ask("哪家便宜？")
    assert "<instructions>\n先说结论，金额写人民币。" in seen[0].system and "只比价格。" in seen[0].system
    assert not scope.TOOL_NAMES & set(seen[0].tools) and asker.provider.thinking == "low"
    assert json.loads(json.dumps(asker.checkpoint))["project"] == asker.project                             # it can be saved
