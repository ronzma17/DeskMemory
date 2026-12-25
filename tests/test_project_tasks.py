"""Scheduled tasks of a project: when they run, what the AI gets, and what happens when they can't run."""
import time
from datetime import datetime, timedelta

import pytest

from deskmemory import ask, projects, team
from server import memory_scope as scope
from test_memory_web import app as memory_app, say  # noqa: F401
from test_team import PLAN, WHICH, app as team_app, says, sent, settle, states, turns  # noqa: F401

pytestmark = pytest.mark.usefixtures("fine_clock")

TEXT = "把这周做完的事整理成一页，列出还没定的。"


@pytest.fixture
def app(team_app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(team, "game_in_front", lambda: False)
    return team_app


def plan(api, *, ago=8 * 86400, **more):
    """A task that has waited since then."""
    id = projects.set_task(api.store, api.fair["id"], {"text": TEXT, **more})
    projects.update(api.store, id, last=time.time() - ago)
    return id


def chats(api):
    """The chats of the project besides the main one."""
    return [c for c in api.chat_list()["chats"] if c.get("project") and c["id"] != api.main]


def credits(api, left):
    api.account.update(points_limit=100, points_used=100 - left, credits=0)
    api._me, api.team._credits_at = None, 0


def later(api, id, days=8):
    """As if so many days had gone by."""
    for x in projects.items(api.store, kind="task"):
        if x["id"] == id:
            projects.update(api.store, id, last=x["last"] - days * 86400, ran=x["ran"] and x["ran"] - days * 86400)


# ---- its time has come
def test_a_new_chat_each_time(app):
    id = plan(app)
    says(app, TEXT, "定了三件事，还有两件没定。", "这周没有新的。")
    settle(app)
    chat, = chats(app)
    turn, = turns(app, chat["id"])
    assert turn["q"] == TEXT and turn["by"] == "task" and turn["answer"] == "定了三件事，还有两件没定。" and not turn.get("waits")
    assert chat["title"] == f"{datetime.now():%m-%d} {TEXT}"[:80] and chat["state"] == "new" and chat["unread"]
    asked = app.ai.seen[-1]["sent"]
    assert asked.startswith(TEXT) and scope.TIMED in asked and "asks it every Monday at 09:00." in asked and "The last time" not in asked
    assert app.more[-1].get("team") and app.more[-1]["project"]["rules"] and app.team.jobs() == []           # no place of the user's own
    assert abs(projects.item(app.store, id)["ran"] - time.time()) < 5 and len(app.ai.seen) == 1               # once, for both weeks

    later(app, id)
    before = datetime.fromtimestamp(projects.item(app.store, id)["ran"])
    settle(app)
    assert len(chats(app)) == 2 and f"The last time was on {before:%A, %Y-%m-%d, %H:%M}." in app.ai.seen[-1]["sent"]
    settle(app)
    assert len(app.ai.seen) == 2


def test_in_the_main_chat(app):
    say(app, "我们下周搬家。", app.main)
    plan(app, chat=app.main, every="day")
    says(app, TEXT, "这周定了搬家公司。")
    settle(app)
    first, turn = turns(app, app.main)
    assert first["q"] == "我们下周搬家。" and turn["by"] == "task" and turn["answer"] == "这周定了搬家公司。" and chats(app) == []
    assert "every day at 09:00" in app.ai.seen[-1]["sent"] and "我们下周搬家。" in str(app.ai.contents[:-1])       # it knows what was said
    assert app.more[-1]["project"]["role"] == "main"


def test_it_can_give_work_to_the_others(app):
    projects.change(app.store, app.fair["id"], {"notify": "all", "sum_up": False})
    plan(app, chat=app.main)
    says(app, TEXT, (scope.START_TOOL, {"chats": PLAN[:1]}), "分给了一个对话。")
    app.team._notify = lambda project, kind, name, *more: rung.append((kind, name))
    rung = []
    settle(app)
    task, report = turns(app, app.main)
    assert task["team"] == [report["from"]["chat"]] and rung == [("done", PLAN[0]["title"])]           # not when it has only handed it out


def test_the_rhythm_in_words_for_the_ai():
    at = {"at": "18:30", "day": 5}
    assert [projects.rhythm({"every": x, **at}) for x in projects.EVERY] == [
        "every day at 18:30", "every workday at 18:30", "every Friday at 18:30", "on day 5 of every month at 18:30"]


def test_the_note_is_no_part_of_the_question():
    """The server looks at the words of a question to see what it is about."""
    note = scope.SCHEDULED.format(when="every day at 09:00", last="")
    turn = scope.inspect_turn([{"role": "user", "parts": [{"text": TEXT}, {"text": note}]}], assistant=True)
    assert turn.question == TEXT and not turn.supplied


# ---- what was missed
def test_after_a_holiday_it_runs_once(app):
    plan(app, ago=20 * 86400, every="day")
    settle(app)
    assert len(app.ai.seen) == 1 and [c["state"] for c in chats(app)] == ["new"]


def test_switched_off_it_rests_and_nothing_is_made_up_for(app):
    id = plan(app, every="day")
    projects.set_task(app.store, app.fair["id"], {"id": id, "on": False})
    later(app, id)
    assert app.team._due() == team.HOUR and app.ai.seen == []
    projects.set_task(app.store, app.fair["id"], {"id": id, "on": True})
    assert app.team._due() <= 86400 and app.ai.seen == [] and time.time() - projects.item(app.store, id)["last"] < 5


def test_a_change_of_time_counts_from_now_and_one_of_words_does_not(app):
    id = plan(app)
    was = projects.item(app.store, id)["last"]
    projects.set_task(app.store, app.fair["id"], {"id": id, "text": "换个说法", "chat": app.main})
    assert projects.item(app.store, id)["last"] == was
    projects.set_task(app.store, app.fair["id"], {"id": id, "at": "08:00"})
    task = projects.item(app.store, id)
    assert time.time() - task["last"] < 5 and projects.due(task, task["last"]) > time.time()


@pytest.mark.parametrize("stop", ["paused", "archived"])
def test_a_project_that_rests(app, stop):
    id = plan(app)
    app.projects_set({"op": "set", "id": app.fair["id"], "set": {stop: True}})
    settle(app)
    assert app.ai.seen == [] and chats(app) == [] and projects.item(app.store, id)["ran"] == 0
    app.projects_set({"op": "set", "id": app.fair["id"], "set": {stop: False}})
    settle(app)
    assert app.ai.seen == []                              # from the next time on
    later(app, id)
    settle(app)
    assert len(app.ai.seen) == 1


def test_a_project_that_is_deleted_just_then(app, monkeypatch):
    plan(app)
    task, = projects.items(app.store, kind="task")

    def items(store, project="", kind=""):
        found = every(store, project, kind)
        if kind == "task":
            projects.remove(store, app.fair["id"])
        return found
    every = projects.items
    monkeypatch.setattr(projects, "items", items)
    assert app.team._due() == team.HOUR and app.team.run_task(task) == "" and app.chat_list()["chats"] == []


def test_only_the_app_in_the_tray_does_it(app):
    plan(app)
    app.team.all = False
    assert app.team.round() is None and chats(app) == []


# ---- when it can't run
@pytest.mark.parametrize("why", [ask.ProviderError("can't reach the DeskMemory server: x"), ask.ProviderError("Relay 401", 401), None])
def test_without_an_ai_it_waits_and_makes_no_empty_chats(app, monkeypatch, why):
    """No connection, nobody signed in, or a server that doesn't know projects."""
    def me(self):
        if why:
            raise why
        return {**app.account, "features": ["assistant"]}
    plan(app)
    app._me = None
    with monkeypatch.context() as now:
        now.setattr(ask.RelayProvider, "me", me)
        assert app.team.round() == team.LOOK / 5 and chats(app) == [] and app.ai.seen == []
    app._me = None
    settle(app)
    assert [c["state"] for c in chats(app)] == ["new"]


def test_not_during_a_game(app, monkeypatch):
    plan(app)
    monkeypatch.setattr(team, "game_in_front", lambda: True)
    assert app.team.round() == team.LOOK / 5 and chats(app) == []
    monkeypatch.setattr(team, "game_in_front", lambda: False)
    settle(app)
    assert len(chats(app)) == 1


def test_without_credits_one_of_them_waits(app):
    id = plan(app, every="day")
    credits(app, 0)
    settle(app)
    assert list(states(app).values()) == ["points"] and app.ai.seen == []
    for _ in range(3):                                    # the next days
        later(app, id, 1)
        settle(app)
    assert len(chats(app)) == 1
    for job in app.team.jobs():
        app.team._set(job, at=job["at"] - 3 * 86400)
    credits(app, 100)
    settle(app)
    assert list(states(app).values()) == ["new"] and len(app.ai.seen) == 1        # by itself, though it has waited for days


def test_someone_else_signs_in(app):
    """It asks first, and says so again each time it would have run."""
    id, rung = plan(app, every="day"), []
    credits(app, 0)
    settle(app)
    app.team.forget(True)
    credits(app, 100)
    app.team._notify = lambda project, kind, name, *more: rung.append((kind, name))
    settle(app)
    assert list(states(app).values()) == ["yes"] and rung == []
    later(app, id, 1)
    settle(app)
    assert rung == [("yes", "秋季展会")] and len(chats(app)) == 1
    app.projects_set({"op": "start", "id": app.fair["id"], "chats": [chats(app)[0]["id"]]})
    settle(app)
    assert list(states(app).values()) == ["new"]


# ---- the main chat is there for other things too
def test_what_the_user_says_there_is_not_for_the_task(app):
    plan(app, chat=app.main)
    credits(app, 0)
    settle(app)
    waits, = turns(app, app.main)
    assert waits["waits"] and [c["state"] for c in app.chat_list()["chats"] if c["id"] == app.main] == ["points"]
    credits(app, 100)
    say(app, "搬家公司的电话是多少？", app.main)
    assert [x["q"] for x in turns(app, app.main)] == [TEXT, "搬家公司的电话是多少？"] and turns(app, app.main)[0]["waits"]
    app.team._credits_at = 0
    settle(app)
    said, task = turns(app, app.main)
    assert said["q"] == "搬家公司的电话是多少？" and task["by"] == "task" and task["answer"] and app.team.jobs() == []


def test_calling_it_off_leaves_the_main_chat_alone(app):
    plan(app, chat=app.main)
    credits(app, 0)
    settle(app)
    app.projects_set({"op": "cancel", "id": app.fair["id"], "chats": [app.main]})
    assert turns(app, app.main) == [] and app.team.jobs() == [] and projects.item(app.store, app.main)
    credits(app, 100)
    say(app, "还在吗？", app.main)
    assert projects.answers(app.store, app.main)["main"]


# ---- the user is needed, or in a hurry
def test_it_asks_and_the_user_replies_there(app):
    plan(app)
    app.account["features"].append("choices")
    says(app, TEXT, (scope.ASK_TOOL, WHICH, "先说一半。"))
    settle(app)
    chat, = chats(app)
    assert chat["state"] == "ask" and app.team.jobs() == []
    say(app, "18 平方米", chat["id"])
    assert states(app) == {chat["title"]: "new"}


def test_run_it_now(app):
    id = plan(app, ago=0)
    out = app.projects_set({"op": "run", "id": app.fair["id"], "item": id})
    chat, = chats(app)
    assert out["made"] == chat["id"] and chat["state"] == "line"
    assert app.projects_set({"op": "run", "id": app.fair["id"], "item": id})["made"] == chat["id"]       # a second click
    settle(app)
    assert states(app) == {chat["title"]: "new"} and len(app.ai.seen) == 1
    other = projects.add(app.store, {"name": "搬家"})["id"]
    assert "made" not in app.projects_set({"op": "run", "id": other, "item": id}) and app.team.jobs() == []


def test_without_the_task_its_run_goes_on(app):
    id = plan(app)
    credits(app, 0)
    settle(app)
    app.projects_set({"op": "drop", "id": app.fair["id"], "item": id})
    credits(app, 100)
    settle(app)
    assert list(states(app).values()) == ["new"] and scope.TIMED not in app.ai.seen[-1]["sent"]


# ---- the clock
def test_it_looks_again_when_the_next_one_is_due(app):
    now = datetime.now()
    at = now + timedelta(minutes=30)
    projects.set_task(app.store, app.fair["id"], {"text": TEXT, "every": "day", "at": f"{at:%H:%M}"})
    wait = app.team.round()
    assert 28 * 60 < wait <= 30 * 60
    projects.set_task(app.store, app.fair["id"], {"text": TEXT, "every": "month", "day": (now.day + 14) % 28 + 1})
    assert app.team.round() == pytest.approx(wait, abs=2)
    for x in projects.items(app.store, kind="task"):
        projects.set_task(app.store, app.fair["id"], {"id": x["id"], "every": "month", "day": (now.day + 14) % 28 + 1})
    assert app.team.round() == team.HOUR                  # the clock may be changed meanwhile


def test_a_clock_that_was_wrong_for_a_while(app):
    """It has run on a day that hasn't come yet. From now on it counts again."""
    id = plan(app, every="day")
    projects.update(app.store, id, last=time.time() + 400 * 86400)
    settle(app)
    assert app.ai.seen == [] and abs(time.time() - projects.item(app.store, id)["last"]) < 5
    later(app, id, 1)
    settle(app)
    assert len(app.ai.seen) == 1


def test_a_wrong_clock_holds_no_work_up(app):
    plan(app)
    credits(app, 0)
    settle(app)
    job, = app.team.jobs()
    credits(app, 100)
    app.team._credits_at = time.time() + 400 * 86400
    app.team._set(job, after=time.time() + 400 * 86400)
    settle(app)
    assert app.team.jobs() == [] and list(states(app).values()) == ["new"]


def test_the_computer_sleeps_past_its_time(app, monkeypatch):
    """The timer stands still meanwhile, the clock on the wall doesn't."""
    now, slept = time.time(), iter([0, 0, 3 * 3600, 3 * 3600, 3 * 3600])
    monkeypatch.setattr(team, "TICK", .01)
    monkeypatch.setattr(team.time, "time", lambda: now + next(slept))
    begun = time.monotonic()
    app.team._rest(2 * 3600)
    assert time.monotonic() - begun < 5


def test_the_clock_is_set_back_while_it_waits(app, monkeypatch):
    now, asked = time.time(), []
    monkeypatch.setattr(team, "TICK", .01)
    monkeypatch.setattr(team.time, "time", lambda: asked.append(1) or now - 86400 * (len(asked) > 1))
    begun = time.monotonic()
    app.team._rest(.1)
    assert time.monotonic() - begun < 5
