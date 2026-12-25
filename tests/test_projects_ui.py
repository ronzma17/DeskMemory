"""Projects in a real page: made, filled, set up, asked in, moved about and deleted. The AI is a stand-in."""
import json
import re
import time
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace

import pytest

from deskmemory import __main__ as cli
from deskmemory import memories, projects
from deskmemory.ask import Asker
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

pytestmark = pytest.mark.usefixtures("fine_clock")
FEATURES = ["assistant", "auto_web", "memory", "projects"]
expect = playwright.expect


@contextmanager
def _app(browser, tmp_path, monkeypatch, lang="en", features=FEATURES):
    """The app on its page of projects. ai.seen: what the AI was sent, and how long it was to think."""
    ai = SimpleNamespace(seen=[], steps=[])

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            ai.seen.append(SimpleNamespace(system=system, tools=[t["name"] for t in tools or []], model=relay_model, web=asker.web,
                                           effort=provider.thinking, sent=json.dumps(contents, ensure_ascii=False)))
            reply = ai.steps.pop(0) if ai.steps else f"Answer {len(ai.seen)}."
            return {"role": "model", "parts": [{"text": reply} if isinstance(reply, str) else {"functionCall": {"name": reply[0], "args": reply[1]}}]}
        provider = SimpleNamespace(model=relay_model or "claude-opus-5-6", step=step, spent=2, thinking="")
        asker = Asker(store, provider)
        return asker, ""
    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        settings = api._settings()
        settings.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: settings)
        monkeypatch.setattr(api, "_me_real", lambda **kw: {"signed_in": True, "user": "fixture", "plan": "pro", "ai": True, "features": features})
        api.memory.connect = lambda asked: None
        page.set_viewport_size({"width": 1280, "height": 860})
        page.evaluate("""([f, lang]) => { me.features = f; me.models = [{id:"auto"}, {id:"claude-opus-5-6"}, {id:"claude-sonnet-5-6"}, {id:"claude-haiku-5-5"}];
            LANG = lang; phI = 0; applyLang(); fillModels(); }""", [features, lang])
        page.click("#nProjects")
        page.wait_for_selector("#pjNew")
        try:
            yield page, api, ai
        finally:
            api.memory.close()
            api.team.close()


def _ask(page, text, before=0):
    """before: how many answers are in this chat already."""
    answers = page.locator("#chatScroll .answer")
    expect(answers).to_have_count(before)
    page.fill("#cIn", text)
    page.click("#cSend")
    expect(answers).to_have_count(before + 1)
    expect(answers.last).to_contain_text("Answer")


def _make(page, name="Autumn fair", rules="Answer first."):
    page.click("#pjNew")
    page.fill("#pjnName", name)
    page.fill("#pjnRules", rules)
    page.click("#pjGo")
    expect(page.locator(".pjname b")).to_have_text(name)


def test_a_project_from_nothing_to_its_first_answers(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        expect(page.locator(".pjlist .empty")).to_contain_text("No projects yet.")
        page.click("#pjNew")
        expect(page.locator("#pjGo")).to_be_disabled()
        page.fill("#pjnName", "Autumn fair")
        page.fill("#pjnGoal", "The booth stands on time")
        page.fill("#pjnRules", "Answer first. Amounts in yuan.")
        page.set_input_files("#pjnPick", [{"name": "prices  (2).txt", "mimeType": "text/plain", "buffer": b"Lamp A costs 320 yuan. " * 900},
                                          {"name": "hall.txt", "mimeType": "text/plain", "buffer": b"Power is off at 18:00."}])
        page.click('#pjnFiles [data-i="1"]')
        page.click("#pjGo")
        expect(page.locator(".pjname b")).to_have_text("Autumn fair")
        expect(page.locator('#pjTabs [data-v="files"] i')).to_have_text("1")
        expect(page.locator("#chatScroll .empty")).to_contain_text("Say what you want to get done.")
        project, = projects.every(api.store)
        assert projects.texts(api.store, project["id"])[0][0] == "prices  (2).txt"

        _ask(page, "Who is cheapest?")
        first = ai.seen[-1]
        assert "Answer first. Amounts in yuan." in first.system and "The booth stands on time" in first.system
        assert "read_project_files" in first.tools and "prices  (2).txt (20,69" in first.system
        expect(page.locator(".pjmain")).to_have_class("chi on pjmain")

        # Another chat of the same project, with a name of its own in the list.
        page.click("#cNew")
        expect(page.locator("#chatScroll .empty")).to_contain_text("This chat knows the project’s instructions and files.")
        _ask(page, "Write to the supplier")
        assert "Amounts in yuan" in ai.seen[-1].system and "Who is cheapest" not in ai.seen[-1].sent
        expect(page.locator(".chatlist .chi:not(.pjmain) .cht b")).to_have_text("Write to the supplier")
        assert {c["project"] for c in api.chat_list()["chats"]} == {project["id"]}

        # The ordinary chats don't show it, and don't follow the project.
        page.click("#nChats")
        _ask(page, "What is for dinner?")
        assert "Amounts in yuan" not in ai.seen[-1].system
        expect(page.locator(".chatlist .chi")).to_have_count(1)
        page.click("#nProjects")
        card = page.locator(".pjcard")
        expect(card).to_contain_text("Autumn fair")
        expect(card).to_contain_text("1 chat · 1 file")


def test_the_main_chat_keeps_its_name(browser, tmp_path, monkeypatch):
    """The AI gives every chat a title, a moment after its first question. This one is still called the main chat."""
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        answered = Event()
        titles = SimpleNamespace(remember=lambda body: answered.wait(20) and {"titles": ["Three booths"] * len(body["chats"])})
        api.memory.connect = lambda asked: (titles, FEATURES)
        _ask(page, "Who is cheapest?")
        page.wait_for_function("() => chatList.some(c => c.title === 'Who is cheapest?')")
        answered.set()
        page.wait_for_function("() => chatList.some(c => c.title === 'Three booths')")
        expect(page.locator(".pjmain b")).to_have_text("Main chat")


def test_what_is_set_for_one_chat(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        page.click("#cNew")
        expect(page.locator(".pjtags")).to_have_text("Same as the project")
        page.click("#pjChatSet")
        page.fill("#pjcRules", "Only compare prices.")
        page.click('[data-seg="effort"] [data-v="high"]')
        page.click('[data-flag="records"]')
        page.click("#pjm_model")
        page.click('#ctxBox button[data-id="claude-haiku-5-5"]')
        expect(page.locator("#pjAns .own")).to_have_count(3)
        page.click("#pjOk")
        expect(page.locator(".pjtags i")).to_have_text(["Instructions of its own", "Claude Haiku 5.5", "Thinking: Deep", "Not your records"])
        page.click("#cWeb")
        expect(page.locator(".pjtags i")).to_have_count(5)
        _ask(page, "Who is cheapest?")
        sent = ai.seen[-1]
        assert "Only compare prices." in sent.system and (sent.model, sent.effort, sent.web) == ("claude-haiku-5-5", "high", "off")
        assert "search_screen" not in sent.tools and "search_public_web" not in sent.tools

        # Another chat goes with the project, whatever is picked for the ordinary chats. So does this one again after a reset.
        page.evaluate("$('model').value = 'claude-sonnet-5-6'")
        page.click(".pjmain .cht")
        _ask(page, "And you?")
        sent = ai.seen[-1]
        assert "Only compare prices." not in sent.system and (sent.model, sent.effort, sent.web) == ("", "", "auto") and "search_screen" in sent.tools
        page.click(".chatlist .chi:not(.pjmain) .cht")
        expect(page.locator(".pjtags i")).to_have_count(5)
        page.click("#pjChatSet")
        page.click("#pjReset")
        expect(page.locator("#pjReset")).to_be_disabled()
        page.click("#pjOk")
        expect(page.locator(".pjtags")).to_have_text("Same as the project")
        _ask(page, "And now?", 1)
        assert "Only compare prices." not in ai.seen[-1].system and "search_screen" in ai.seen[-1].tools


def test_the_settings_of_the_project(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch, "zh-Hans") as (page, api, ai):
        _make(page, "秋季展会", "先说结论。")
        page.click("#pjSet")
        page.fill("#pjsName", "春季展会")
        page.fill("#pjsGoal", "展位按时搭好")
        page.click('[data-seg="effort"] [data-v="low"]')
        expect(page.locator(".pjname b")).to_have_text("春季展会")
        page.click('#pjSeg [data-v="rules"]')
        page.fill("#pjsText", "金额写人民币。")
        page.click('#pjSeg [data-v="memory"]')
        page.click('[data-set="own"]')
        page.fill("#pjMemNew input", "样品的事找阿青")
        page.keyboard.press("Enter")
        expect(page.locator("#pjPane .mmrow")).to_contain_text("样品的事找阿青")
        page.fill("#pjMemNew input", "写错了")
        page.keyboard.press("Enter")
        expect(page.locator("#pjPane .mmrow")).to_have_count(2)
        page.locator("#pjPane .mmrow", has_text="写错了").get_by_role("button", name="删除").click()
        expect(page.locator("#pjPane .mmrow")).to_have_count(1)
        page.click("#pjOk")
        ai.steps = [("save_memory", {"text": "展位在 B12", "kind": "project"}), "Answer: 记住了。"]
        _ask(page, "记住：展位在 B12")
        sent = ai.seen[0]
        assert "金额写人民币。" in sent.system and "先说结论" not in sent.system and "Project: 春季展会" in sent.system and "(p1) 样品的事找阿青" in sent.system
        assert sent.effort == "low" and memories.rows(api.store) == []
        noted = page.locator(".memLine .said")
        expect(noted).to_have_text("记住了：展位在 B12")
        noted.click()                                                                              # to the project's own memories
        expect(page.locator("#pjPane .mmrow")).to_have_count(2)
        page.click('#pjSeg [data-v="usage"]')
        expect(page.locator("#pjPane")).to_contain_text("本月用了 2 点")
        page.click("#pjOk")
        page.click(".memLine [data-mem=undo]")
        expect(page.locator(".memLine")).to_have_count(0)
        assert [m["text"] for m in projects.remembered(api.store, projects.every(api.store)[0]["id"])] == ["样品的事找阿青"]


def test_what_you_type_stays_while_the_window_saves(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        real, off = api.projects_set, []

        def slow(body):
            time.sleep(.25)
            if off:
                raise OSError("no")
            return real(body)
        monkeypatch.setattr(api, "projects_set", slow)
        page.click("#pjSet")
        page.fill("#pjsName", "Spring fair")
        page.keyboard.press("Tab")                                                                # the name is saved now, and the page drawn again
        page.keyboard.type("The booth ", delay=5)
        expect(page.locator("#modal h1")).to_have_text("Spring fair")
        page.keyboard.type("stands on time", delay=5)
        assert page.input_value("#pjsGoal") == "The booth stands on time"
        page.click('#pjSeg [data-v="memory"]')
        switch = page.locator('[data-set="own"]')
        switch.click()
        page.click("#pjMemNew input")
        page.keyboard.type("Ask Amy about ", delay=5)
        while not page.evaluate("pj.project.own && !document.querySelector('.busy')"):            # wait_for_function can't: the page's CSP
            page.wait_for_timeout(50)
        page.wait_for_timeout(400)
        page.keyboard.type("the samples", delay=5)
        page.keyboard.press("Enter")
        page.keyboard.type("Hall B", delay=5)                                                     # the next one, before the first is there
        expect(page.locator("#pjPane .mmrow")).to_have_text([re.compile("Ask Amy about the samples")])
        assert page.input_value("#pjMemNew input") == "Hall B"
        off.append(True)                                                                          # what could not be saved is not shown as if it were
        page.keyboard.press("Enter")
        expect(page.locator("#pjMemNew input")).to_have_value("Hall B")
        switch.click()
        page.wait_for_timeout(400)
        expect(switch).to_be_checked()
        off.clear()
        page.click("#pjOk")
        assert projects.every(api.store)[0]["goal"] == "The booth stands on time"


def test_files_and_notes(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        page.click('#pjTabs [data-v="files"]')
        expect(page.locator(".pjbody .empty")).to_contain_text("Nothing here yet.")
        page.set_input_files("#pjPick", [{"name": "hall.txt", "mimeType": "text/plain", "buffer": b"Power is off at 18:00."}])
        expect(page.locator(".pjrow")).to_contain_text("hall.txt")
        page.click("#pjAddNote")
        page.fill("#pjnT", "Booth")
        page.fill("#pjnB", "B12, 3 by 6 meters")
        page.get_by_role("button", name="Save").click()
        rows = page.locator(".pjrow")
        expect(rows).to_have_count(2)
        note = page.locator(".pjrow", has_text="Booth")
        note.get_by_role("button", name="Edit").click()
        page.fill("#pjnB", "B14, 3 by 6 meters")
        page.get_by_role("button", name="Save").click()
        expect(rows).to_have_count(2)
        page.click('#pjTabs [data-v="chats"]')
        _ask(page, "How big is the booth?")
        assert "B14, 3 by 6 meters" in ai.seen[-1].system and "Power is off at 18:00." in ai.seen[-1].system and "B12" not in ai.seen[-1].system
        page.click('#pjTabs [data-v="files"]')
        for name in ("Booth", "hall.txt"):                                                         # both can be taken back
            page.locator(".pjrow", has_text=name).get_by_role("button", name="Delete").click()
            expect(rows).to_have_count(1)
            page.locator(".say").get_by_role("button", name="Undo").click()
            expect(rows).to_have_count(2)
        page.click('#pjTabs [data-v="chats"]')
        _ask(page, "When is the power off?", 1)
        assert "Power is off at 18:00." in ai.seen[-1].system


def test_chats_move_in_and_out(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        page.click("#nChats")
        expect(page.locator(".pjname")).to_have_count(0)
        _ask(page, "Which lamps are bright?")

        def menu(k):
            row = page.locator(".chatlist .chi:not(.pjmain)").first
            row.hover()
            row.locator(".chmore").click()
            page.click(f'#chMenuBox [data-k="{k}"]')
        menu("move")
        page.click(".pjpick")
        expect(page.locator(".chatlist .chi")).to_have_count(0)
        page.locator(".say").get_by_role("button", name="Open").click()
        expect(page.locator(".pjname b")).to_have_text("Autumn fair")
        expect(page.locator("#chatScroll")).to_contain_text("Which lamps are bright?")
        _ask(page, "And cheap ones?", 1)
        assert "Answer first." in ai.seen[-1].system and "Which lamps are bright?" in ai.seen[-1].sent

        # Into a new project that is made on the way, and out again.
        menu("move")
        expect(page.locator(".pjbox")).to_contain_text("There is no other project yet.")
        page.click("#pjNew2")
        page.fill("#pjnName", "Trip")
        page.click("#pjGo")
        expect(page.locator(".chatlist .chi")).to_have_count(1)                                      # only the main chat is left here
        page.locator(".say").get_by_role("button", name="Open").click()
        expect(page.locator(".pjname b")).to_have_text("Trip")
        menu("out")
        page.click("#nChats")
        expect(page.locator(".chatlist .chi")).to_have_count(1)
        page.click(".chatlist .cht")
        _ask(page, "And red ones?", 2)
        assert "Answer first." not in ai.seen[-1].system and "project" not in api.chat_list()["chats"][0]


@pytest.mark.parametrize("keep", [True, False])
def test_deleting_a_project(browser, tmp_path, monkeypatch, keep):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        _ask(page, "Who is cheapest?")
        page.click("#pjSet")
        page.click('#pjSeg [data-v="more"]')
        page.click('[data-do="delete"]')
        page.get_by_role("button", name="Move them to Chats" if keep else "Delete them, too").click()
        expect(page.locator(".pjlist .empty")).to_contain_text("No projects yet.")
        page.click("#nChats")
        expect(page.locator(".chatlist .chi")).to_have_count(1 if keep else 0)
        assert len(api.chat_list()["chats"]) == keep and projects.every(api.store) == []


def test_archived_and_pinned(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        for name in ("One", "Two", "Three"):
            _make(page, name)
            page.click("#nProjects")
        names = page.locator(".pjcard .pjopen b")
        expect(names).to_have_text(["Three", "Two", "One"])

        def menu(name, label):
            page.locator(".pjcard", has_text=name).locator(".chmore").click()
            page.wait_for_timeout(320)                                                             # a menu takes no click before that
            page.locator("#ctxBox").get_by_text(label, exact=True).click()
        menu("One", "Pin to top")
        expect(names).to_have_text(["One", "Three", "Two"])
        menu("Three", "Archive")
        expect(names).to_have_text(["One", "Two"])
        page.click('[data-seg="shown"] [data-v="1"]')
        expect(names).to_have_text(["Three"])
        menu("Three", "Put back")
        expect(page.locator(".pjlist .empty")).to_contain_text("No archived projects.")
        page.click('[data-seg="shown"] [data-v=""]')
        expect(names).to_have_text(["One", "Three", "Two"])
        expect(page.locator('[data-seg="shown"]')).to_have_count(0)                                # nothing is archived any more


def test_scheduled_tasks(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch) as (page, api, ai):
        _make(page)
        page.click('#pjTabs [data-v="tasks"]')
        page.click("#pjAddTask")
        page.fill("#pjtText", "Sum up the week")
        page.click('[data-seg="day"] [data-v="5"]')
        page.click('[data-seg="chat"] [data-v="main"]')
        page.click("#pjGo")
        row = page.locator(".pjrow")
        expect(row).to_contain_text("Every Fri 09:00 · In the main chat · Next:")
        page.click(".pjrow [type=checkbox]")
        expect(row).to_contain_text("Off")
        row.get_by_role("button", name="Edit").click()
        page.click('[data-seg="every"] [data-v="day"]')
        page.click("#pjGo")
        expect(row).to_contain_text("Every day 09:00")
        task, = projects.items(api.store, kind="task")
        assert (task["text"], task["every"], task["on"], task["chat"]) == ("Sum up the week", "day", False, projects.every(api.store)[0]["main"])
        row.get_by_role("button", name="Delete").click()
        expect(row).to_have_count(0)
        page.locator(".say").get_by_role("button", name="Undo").click()
        expect(row).to_contain_text("Sum up the week")


def test_a_server_without_projects_says_so(browser, tmp_path, monkeypatch):
    with _app(browser, tmp_path, monkeypatch, "zh-Hans", ["assistant", "memory"]) as (page, api, ai):
        _make(page, "秋季展会")
        page.fill("#cIn", "哪家便宜？")
        page.click("#cSend")
        expect(page.locator("#chatScroll")).to_contain_text("项目暂时用不了。可以先在「对话」里问，或者晚点再试。")
        assert not ai.seen
