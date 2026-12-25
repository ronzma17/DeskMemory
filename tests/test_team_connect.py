"""The chats of a project and the user's connected apps: the AI looks there when the user has asked something, however
many chats lie in between, and never for a scheduled task."""
import time

import pytest

from deskmemory import connect, projects, team
from server import memory_scope as scope
from test_connect import mails  # noqa: F401
from test_mailbox import some_mails
from test_memory_web import app as memory_app, say  # noqa: F401
from test_team import PLAN, app as team_app, give, says, settle, turns  # noqa: F401

pytestmark = pytest.mark.usefixtures("fine_clock")

LOOK = (scope.APPS_TOOL, {"query": "房租"})


@pytest.fixture
def app(team_app, mails, monkeypatch):  # noqa: F811
    monkeypatch.setattr(team, "game_in_front", lambda: False)
    mails(gmail=some_mails())
    assert connect.add(team_app.data_dir, "gmail", "mia@example.com", "secret-key") == ""
    team_app.account["apps"] = list(scope.APPS)
    return team_app


def may_look(api) -> list[bool]:
    """For each request: were the tools for it there, and did the server hear of the mailbox?"""
    there = [{scope.APPS_TOOL, scope.ITEM_TOOL} <= set(x["tools"]) for x in api.ai.seen]
    assert there == [x.get("apps") == ["gmail"] for x in api.more]
    return there


def test_what_the_user_wants_from_the_main_chat(app):
    says(app, "比较三家", LOOK, "房租 1450 元。")
    says(app, "算一下场地", "三项一共 61,500 元。")
    says(app, "every chat that worked", "都查好了。")
    chat, _ = give(app, chats=PLAN[:2])["team"]
    settle(app)
    assert len(app.ai.seen) == 6 and all(may_look(app)) and "一月的房租" in app.ai.seen[3]["got"][0]["result"]
    found, = turns(app, chat)
    assert found["by"] == "main" and found["apps"][0]["found"] == 1 and not found.get("timed")
    # The AI memory never learns from the mail, nor from what the main chat hears of it.
    say(app, "我住滨江，那总共要多少？", app.main)
    app.memory.round()
    learned = app.ai.read[-1]
    assert learned["said"] == "我住滨江，那总共要多少？" and [x["a"] for x in learned["earlier"]] == ["", ""]


def test_a_scheduled_task_and_what_comes_of_it(app):
    """It gives work to two chats, and puts together what they have found."""
    id = projects.set_task(app.store, app.fair["id"], {"text": "看看有没有账单要付。", "chat": app.main})
    projects.update(app.store, id, last=time.time() - 8 * 86400)
    says(app, "看看有没有账单", (scope.START_TOOL, {"chats": PLAN[:2]}), "分给了两个对话。")
    settle(app)
    question, *reports, together = turns(app, app.main)
    assert question["by"] == "task" and together["sum"] and len(reports) == 2 and len(app.ai.seen) == 5 and not any(may_look(app))
    assert "connected apps are searched only when they ask" in " ".join(app.ai.seen[0]["sent"].split())
    # A message of the main chat doesn't change that. One of the user's own does, in either chat.
    chat = question["team"][0]
    says(app, "看看有没有账单", (scope.TELL_TOOL, {"id": chat, "text": "再查一遍。"}), "转告了。")
    projects.update(app.store, id, last=time.time() - 8 * 86400)
    settle(app)
    assert [bool(x.get("timed")) for x in turns(app, chat)] == [True, True] and not any(may_look(app))
    del app.ai.seen[:], app.more[:]
    say(app, "那你看看邮件里有没有。", chat)
    says(app, "叫它查邮件", (scope.TELL_TOOL, {"id": chat, "text": "看看邮件。"}), "转告了。")
    say(app, "叫它查邮件", app.main)
    settle(app)
    assert len(app.ai.seen) == 4 and all(may_look(app)) and not turns(app, chat)[-1].get("timed")


def test_the_user_adds_something_to_a_task_that_waits(app):
    projects.change(app.store, app.fair["id"], {"ask_first": True})
    id = projects.set_task(app.store, app.fair["id"], {"text": "看看有没有账单要付。", "chat": app.main})
    projects.update(app.store, id, last=time.time() - 8 * 86400)
    says(app, "看看有没有账单", (scope.START_TOOL, {"chats": PLAN[:2]}), "分给了两个对话。")
    settle(app)
    first, second = turns(app, app.main)[0]["team"]
    says(app, "看看有没有账单", (scope.TELL_TOOL, {"id": second, "text": "再加上水费。"}), "转告了。")
    projects.update(app.store, id, last=time.time() - 8 * 86400)
    settle(app)
    (one,), (two,) = turns(app, first), turns(app, second)
    assert one["waits"] and one["timed"] and two["waits"] and two["added"][0]["timed"] and len(app.ai.seen) == 4 and not any(may_look(app))
    say(app, "邮件里也找找。", first)
    app.team.allow(app.fair["id"], [second])
    settle(app)
    assert may_look(app)[4:6] == [True, False] and [x["q"] for x in turns(app, first)[0]["added"]] == ["邮件里也找找。"]


def test_what_waits_again_is_still_what_it_was():
    turn = {"q": "a", "ts": 1.0, "by": "main", "timed": True, "added": [{"q": "b", "by": "main", "timed": True}], "error": "x"}
    assert not team.asked(turn) and not team.asked(team._again(turn))
    assert team.asked({}) and team.asked({"by": "main"}) and not team.asked({"by": "task"})
    assert team.asked({**turn, "added": [*turn["added"], {"q": "c"}]}) and team.asked({**turn, "added": [{"q": "c", "by": "main"}]})
