"""The main chat of a project gives work to other chats: from the app through the relay to the stand-in for Claude of
test_app_with_claude.py, which refuses what the real one refuses and keeps a prompt cache like it."""
import threading

import pytest

from deskmemory import ask, projects
from server import memory_scope as scope
from server.tests.test_app_with_claude import OPUS, SONNET, USER, read_again, spent, words, world  # noqa: F401
from server.tests.test_assistant import paid  # noqa: F401
from server.tests.test_projects_with_claude import RULES, system
from server.tests.test_relay import relay  # noqa: F401

PARTS = {"搭建商比价": "第1题：比较三家搭建商，查1次报价。", "场地和物流": "第2题：算场地费和物流费，查1次发票。", "邀请名单": "第3题：列一份邀请名单，查1次客户。"}
START = scope.START_TOOL, {"chats": [{"title": title, "task": task} for title, task in PARTS.items()]}
GIVEN = "分给了三个对话去做，做完我把结果汇总到这里。"


@pytest.fixture
def team(world):  # noqa: F811
    """claude.says(what the question has in it, one reply after the other). It answers as ever when none is left."""
    plan, usual = [], world.claude.say

    def say(body):
        asked = next(text for m in reversed(body["messages"]) if m["role"] == "user"
                     and (text := "\n".join(b["text"] for b in m["content"] if b["type"] == "text")))
        reply = next((replies.pop(0) for key, replies in plan if key in asked and replies), None)
        if reply is None:
            return usual(body)
        if isinstance(reply, str):
            return [{"type": "text", "text": reply}]
        return [{"type": "tool_use", "id": f"t{len(world.claude.log)}", "name": reply[0], "input": reply[1]}]
    world.claude.say, world.claude.says = say, lambda key, *replies: plan.insert(0, (key, list(replies)))
    world.fair = projects.add(world.store, {"name": "秋季展会", "rules": RULES})
    world.main, world.team.all = world.fair["main"], True
    world.threads = world.team.go
    world.team.go, world.team.wake = (lambda work: work()), (lambda: None)        # the test says when it works

    def settle(wait=20):
        world.claude.log.clear()
        for _ in range(8):
            world.clock.now += wait
            world.team.round()
        return [x for x in world.claude.log if x["tools"]]
    world.settle = settle
    return world


def turns(world, chat):  # noqa: F811
    return world.chat_get(chat)["turns"]


@pytest.mark.parametrize("plan, model, most", [("max", OPUS, 330), ("pro", SONNET, 165)])
def test_three_chats_and_what_all_of_it_costs(team, plan, model, most):
    team.plan(plan)
    team.say("第1题")                       # some other chat: from then on every question brings the tool that finds those
    team.clock.now += 86400
    before = spent(team)
    team.claude.says("下个月的展会", START, GIVEN)
    out = team.say("第9题：下个月的展会怎么准备？", chat=team.main, project=team.fair["id"], web="auto")      # as the page asks
    assert "error" not in out and out["answer"] == GIVEN and len(out["team"]) == 3 and out["model"] == model
    log = team.settle()
    question, *reports, together = turns(team, team.main)
    assert [x["from"]["title"] for x in reports] == list(PARTS) and together["sum"] and together["answer"].startswith("回答：")
    assert team.team.jobs() == [] and all(not x["dropped"] and x["model"] == model for x in log) and len(log) == 7
    # Each of them has the project's words from the cache, and is told what its part is.
    for n in (0, 2, 4):
        ours, theirs, its = system(log[n])
        assert RULES in theirs and "given one part of a bigger job" in its and scope.START_TOOL in log[n]["tools"]
        assert list(PARTS.values())[n // 2] in words(log[n]) and read_again(log[n]) < 900 < log[n]["read"]
    # And the last one reads everything they have found.
    assert "This is the main chat of the project" in system(log[-1])[2] and scope.SUM_UP[:40] in words(log[-1])
    assert words(log[-1]).count("这是一个有内容的回答。") >= 180 and "下个月的展会怎么准备" in words(log[-1])
    points = [question["points"], *(turns(team, x)[0]["points"] for x in out["team"]), together["points"]]
    assert spent(team) - before == sum(points) < most and all(points)
    # With the next question the chat has the beginnings of the reports and the last answer, not all that was found.
    entry = next(x for x in team.say("第4题：那总共多少钱？", chat=team.main, web="auto")["log"] if x["tools"])
    assert not entry["dropped"] and words(entry).count(scope.REPORTS) == 1 and scope.SUM_UP[:40] not in words(entry)
    assert read_again(entry) < 4500
    entry = next(x for x in team.say("第5题：好", chat=team.main, web="auto")["log"] if x["tools"])
    assert not entry["dropped"] and read_again(entry) < 1500


def test_a_chat_asks_and_goes_on_with_the_answer(team):
    team.claude.says("下个月的展会", (scope.START_TOOL, {"chats": START[1]["chats"][:1]}), GIVEN)
    first, = team.say("第9题：下个月的展会怎么准备？", chat=team.main, project=team.fair["id"])["team"]
    team.claude.says("比较三家", "按哪个面积算？18 还是 36 平方米？\n\n" + scope.ASKS)
    team.settle()
    assert turns(team, team.main)[-1]["from"]["asks"] and scope.ASKS not in str(turns(team, first))
    team.claude.says("36 平方米", (scope.TELL_TOOL, {"id": first, "text": "第5题：面积是 36 平方米。"}), "转告它了。")
    out = team.say("第5题：36 平方米", chat=team.main)
    asked = [x for x in out["log"] if x["tools"]]
    assert "waits for the user's answer" in words(asked[0]) and out["team"] == [first] and not asked[1]["dropped"]
    entry, = team.settle()
    assert "按哪个面积算" in words(entry) and "面积是 36 平方米" in words(entry) and not entry["dropped"]
    assert turns(team, team.main)[-1]["from"]["title"] == "搭建商比价" and team.team.jobs() == []


def test_the_credits_run_out_in_the_middle(team):
    team.claude.says("下个月的展会", START, GIVEN)
    first, *_ = chats = team.say("第9题：下个月的展会怎么准备？", chat=team.main, project=team.fair["id"])["team"]
    plan = team.r.plan_of(USER, team.r.account(USER))
    period, left = team.r._points_period(plan), plan["points"] - spent(team)
    team.r.usage.charge(USER, left - 12, period)
    team.settle()
    assert {x["state"] for x in team.team.jobs()} == {"points"} and len(turns(team, team.main)) == 1
    states = [turns(team, x)[0] for x in chats]
    assert any(x.get("paused") for x in states) and spent(team) <= plan["points"]
    team.settle(wait=100)
    assert {x["state"] for x in team.team.jobs()} == {"points"}
    team.r.usage.charge(USER, -5000, period)                                                 # a new month, or a pack
    team.settle(wait=100)
    *_, together = turns(team, team.main)
    assert together["sum"] and "error" not in together and team.team.jobs() == [] and "pending" not in str(turns(team, first))
    assert all(turns(team, x)[0]["answer"].startswith("回答：") for x in chats)


def test_while_they_work_the_user_goes_on(team):
    """With the threads the app has: three chats at once, and a question of the user's own in between."""
    team.team.go = team.threads
    del team.team.wake
    team.claude.says("下个月的展会", START, GIVEN)
    at_once, free, one, usual = [], threading.Event(), threading.Lock(), team.claude.answer

    def answer(body, headers):
        if "given one part of a bigger job" in str(body["system"]):
            at_once.append(threading.get_ident())
            assert free.wait(30)
        with one:                                          # the stand-in itself does one thing at a time
            return usual(body, headers)
    team.claude.answer = answer

    def soon(what):
        for _ in range(1500):
            if what():
                return True
            threading.Event().wait(.02)
    chats = team.say("第9题：下个月的展会怎么准备？", chat=team.main, project=team.fair["id"])["team"]
    assert soon(lambda: len(at_once) == 3) and len(set(at_once)) == 3
    assert {c["state"] for c in team.chat_list()["chats"] if c["id"] in chats} == {"busy"}
    mine = team.say("第8题", chat="mine")
    assert "error" not in mine and mine["answer"].startswith("回答：")
    free.set()
    assert soon(lambda: not team.team.jobs())
    *reports, together = turns(team, team.main)[1:]
    assert {x["from"]["chat"] for x in reports} == set(chats) and together["sum"] and together["answer"].startswith("回答：")


def test_with_few_credits_left_they_wait_for_each_other(team, monkeypatch):
    """Each answer holds what it may cost at most. That is more than there is for all three at once."""
    waits = []
    monkeypatch.setattr(ask.RelayProvider, "_wait", lambda self, seconds: waits.append(seconds) or threading.Event().wait(.05))
    team.team.go = team.threads
    del team.team.wake
    usual, one = team.claude.answer, threading.Lock()

    def answer(body, headers):
        threading.Event().wait(.1)
        with one:
            return usual(body, headers)
    team.claude.answer = answer
    team.claude.says("下个月的展会", START, GIVEN)
    chats = team.say("第9题：下个月的展会怎么准备？", chat=team.main, project=team.fair["id"])["team"]
    plan = team.r.plan_of(USER, team.r.account(USER))
    team.r.usage.charge(USER, plan["points"] - spent(team) - 260, team.r._points_period(plan))
    for _ in range(1500):
        if not team.team.jobs():
            break
        threading.Event().wait(.02)
    assert waits and set(waits) == {10} and all(turns(team, x)[0]["answer"].startswith("回答：") for x in chats)
    assert turns(team, team.main)[-1]["sum"] and team.team.jobs() == [] and spent(team) <= plan["points"]


@pytest.mark.parametrize("plan, model, most", [("max", OPUS, 110), ("pro", SONNET, 55)])
def test_scheduled_tasks(team, monkeypatch, plan, model, most):
    """Every day at eight, one in a new chat and one in the main chat."""
    monkeypatch.setattr("deskmemory.team.game_in_front", lambda: False)
    team.plan(plan)
    new, main = (projects.set_task(team.store, team.fair["id"], {"text": text, "chat": chat, "every": "day", "at": "08:00"})
                 for text, chat in (("第6题：看看有没有新的报价单，查2次报价。", ""), ("第7题：列出还没定的事。", team.main)))
    assert team.settle() == []
    for day in (1, 2):
        team.clock.now += 86400
        before, log = spent(team), team.settle()
        assert len(log) == 4 and all(not x["dropped"] and x["model"] == model for x in log)
        chat = next(x["id"] for x in team.chat_list()["chats"] if x["id"] != team.main)
        points = [turns(team, x)[-1]["points"] for x in (chat, team.main)]
        assert spent(team) - before == sum(points) and points[0] < most and points[1] < most / 4
        for entry in (log[0], log[3]):
            assert RULES in system(entry)[1] and words(entry).count(scope.TIMED) == 1 and "every day at 08:00" in words(entry)
            assert ("The last time was on" in words(entry)) == (day == 2)
        assert log[0]["messages"][0]["content"][0]["text"].startswith("第6题") and len(log[0]["messages"]) == 1      # knows nothing of yesterday
        assert words(log[3]).count("第7题") == day
    assert len(team.chat_list()["chats"]) == 3 and team.team.jobs() == []
    team.projects_set({"op": "run", "id": team.fair["id"], "item": main})
    entry, = team.settle()
    assert not entry["dropped"] and read_again(entry) < 1500          # soon after, it is read from the cache


def test_a_server_that_does_not_know_it(team, monkeypatch):
    monkeypatch.setenv("RELAY_TEAM", "0")
    out = team.say("第1题，查1次", chat=team.main, project=team.fair["id"])
    for entry in (x for x in out["log"] if x["tools"]):
        assert not scope.TEAM_NAMES & set(entry["tools"]) and len(system(entry)) == 2 and scope.TEAM not in words(entry)
    assert "error" not in out and "team" not in out
