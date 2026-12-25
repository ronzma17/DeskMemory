"""The main chat of a project hands out work in a real page: what the user sees of it, and what they can do. The AI is a stand-in."""
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest

from deskmemory import ask, privacy, projects
from server import memory_scope as scope
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

pytestmark = pytest.mark.usefixtures("fine_clock")
expect = playwright.expect
PLAN = [{"title": "Booth builders", "task": "Compare the offers of three booth builders."},
        {"title": "Hall and transport", "task": "Add up the hall, transport and staff."},
        {"title": "Guest list", "task": "Find 20 dealers we could invite."}]


WHICH = {"question": "18 or 36 square metres?", "options": [{"label": "18, a corner", "note": "Like last year", "recommended": True},
                                                            {"label": "36, open on three sides"}]}


class AI:
    """says(words in the question, reply, ...): a text, a tool (its name, what it gets, the words before), an error, an
    Event to wait for first, or a list of both: a text that is written bit by bit."""

    def __init__(self):
        self.said, self.seen, self.lock = [], [], threading.Lock()

    def says(self, words, *replies):
        with self.lock:
            self.said.insert(0, (words, list(replies)))

    def step(self, provider, system, contents, tools=None, **kw):
        asked = next(m for m in reversed(contents) if m["role"] == "user" and "text" in m["parts"][0])
        text = "\n".join(p.get("text", "") for p in asked["parts"])
        self.seen.append(text)
        while True:
            with self.lock:
                reply = next((replies.pop(0) for words, replies in self.said if words in text and replies), "Fine.")
            if not isinstance(reply, threading.Event):
                break
            assert provider.live.do(lambda: reply.wait(20))
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, list):
            provider.on_live({"now": "writing"})
            for piece in reply:
                if isinstance(piece, str):
                    provider.on_live({"text": piece})
                else:
                    assert provider.live.do(lambda: piece.wait(20))
            reply = "".join(x for x in reply if isinstance(x, str))
        if isinstance(reply, str):
            return {"role": "model", "parts": [{"text": reply}]}
        return {"role": "model", "parts": [*({"text": x} for x in reply[2:]), {"functionCall": {"name": reply[0], "args": reply[1]}}]}


@contextmanager
def _fair(browser, tmp_path, monkeypatch, lang="en", **about):  # noqa: F811
    """The app in the main chat of a project. about: how the project is set."""
    ai = AI()
    account = {"signed_in": True, "user": "fixture", "plan": "pro", "why": "paid", "ai": True, "team": {"at_once": 3}, "models": ["m"],
               "points_limit": 12000, "points_used": 0, "credits": 0, "features": ["assistant", "auto_web", "memory", "stop", "choices", "projects", "team"]}
    privacy.save_settings(tmp_path, privacy.Settings(ai_enabled=True, ai_provider="relay", ai_relay_url="https://relay.invalid", ui_lang=lang))
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "synthetic")
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: account)
    monkeypatch.setattr(ask.RelayProvider, "step", lambda self, *a, **kw: ai.step(self, *a, **kw))
    with _desktop(browser, tmp_path) as (page, api):
        api.memory.connect = lambda asked: None
        fair = projects.add(api.store, {"name": "Autumn fair", "rules": "Answer first.", **about})
        page.set_viewport_size({"width": 1280, "height": 860})
        page.evaluate("""([account, lang]) => { Object.assign(me, account, {models: [{id:"auto"}, {id:"claude-opus-5-6"}]});
            LANG = lang; phI = 0; applyLang(); fillModels(); }""", [account, lang])
        page.click("#nProjects")
        page.click("[data-project]")
        expect(page.locator(".pjname b")).to_have_text(fair["name"])
        try:
            yield SimpleNamespace(page=page, api=api, ai=ai, account=account, id=fair["id"], main=fair["main"])
        finally:
            for reply in [y for _, replies in ai.said for x in replies for y in (x if isinstance(x, list) else [x]) if isinstance(y, threading.Event)]:
                reply.set()
            api.memory.close()
            api.team.close()


def _send(page, text):
    page.fill("#cIn", text)
    page.click("#cSend")


def _give(app, chats=PLAN, question="What do we need for the fair?", answer="I gave this to three chats."):
    app.ai.says(question, (scope.START_TOOL, {"chats": chats}), answer)
    _send(app.page, question)
    expect(app.page.locator(".pjteam button[data-open]")).to_have_count(len(chats))


def _until(there):
    """The page shows it before the app has it."""
    end = time.monotonic() + 10
    while not there():
        assert time.monotonic() < end
        time.sleep(.02)


def _row(page, title):
    return page.locator(".chatlist .chi", has_text=title)


def test_the_work_goes_out_and_the_results_come_back(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, waits = app.page, [threading.Event() for _ in range(4)]
        app.ai.says("Compare the offers", waits[0], "Go with **Muster & Holz**, 42,000 yuan.\n\n| Builder | Offer |\n|---|---|\n| Muster & Holz | 42,000 |")
        app.ai.says("Add up the hall", waits[1], "Do you count with 18 or 36 square metres?\n\n[ask]")
        app.ai.says("Find 20 dealers", waits[2], "Found 20. 12 of them came last year.")
        app.ai.says("every chat that worked", waits[3], "The booth goes to Muster & Holz. All in all 61,500 yuan.")
        _give(app)
        pills = page.locator(".pjteam .foundKind")
        expect(pills).to_have_text(["Working"] * 3)
        expect(page.locator(".chatlist .chgrp")).to_have_text("Working3")
        expect(page.locator("#nProjects")).to_have_class(re.compile("busy"))
        expect(page.locator("#nChats")).not_to_have_class(re.compile("busy"))

        # What comes back stands in the main chat, only its beginning. The draft below stays as it is.
        page.fill("#cIn", "And the")
        waits[0].set()
        report = page.locator(".pjreport")
        expect(report).to_have_count(1)
        expect(report.locator(".meta")).to_contain_text("“Booth builders” is done")
        expect(report.locator(".answer")).to_have_text("Go with Muster & Holz, 42,000 yuan.")
        expect(pills).to_have_text(["New results", "Working", "Working"])
        assert page.input_value("#cIn") == "And the" and page.evaluate("document.activeElement.id") == "cIn"
        waits[1].set()
        waits[2].set()
        expect(report).to_have_count(3)
        expect(pills).to_have_text(["New results", "Needs your reply", "New results"])
        expect(page.locator("#nProjects")).not_to_have_class(re.compile("hasans|busy"))        # you have just read it here

        # One of them has a question. The answer is given there, and what comes of it is reported, too.
        page.locator(".pjreport button", has_text="Reply").click()
        expect(page.locator(".pjbar b")).to_have_text("Hall and transport")
        expect(page.locator("#chatScroll .me")).to_have_text("From the main chatAdd up the hall, transport and staff.")
        app.ai.says("36 square metres", "36 square metres: 61,500 yuan in all.")
        _send(page, "36 square metres")
        expect(page.locator("#chatScroll .answer").last).to_have_text("36 square metres: 61,500 yuan in all.")
        page.click(".pjmain .cht")
        expect(report).to_have_count(4)
        expect(report.locator(".meta", has_text="“Hall and transport” had a question")).to_have_count(1)
        expect(report.locator(".meta").last).to_contain_text("“Hall and transport” is done")
        assert not page.locator(".pjreport button", has_text="Reply").count()

        # Then everything is put together, without a question that anybody would have asked.
        expect(page.locator(".pjsum")).to_have_text("Everything together")
        expect(page.locator("#chatScroll .chatWait")).to_be_visible()
        waits[3].set()
        expect(page.locator("#chatScroll .answer").last).to_have_text("The booth goes to Muster & Holz. All in all 61,500 yuan.")
        expect(page.locator("#chatScroll .me")).to_have_count(1)
        page.locator(".pjreport button", has_text="Open").first.click()
        expect(page.locator("#chatScroll table")).to_be_visible()
        expect(page.locator(".chatlist .chi.on")).to_contain_text("Booth builders")


def test_a_report_that_takes_a_moment(browser, tmp_path, monkeypatch):  # noqa: F811
    """The page may look just when an answer is done and nobody has told the main chat yet. It looks again soon."""
    with _fair(browser, tmp_path, monkeypatch) as app:
        team, looked, waits, look, chats = app.api.team, threading.Event(), threading.Event(), app.api.team._look, app.api.chat_list

        def seen(**how):
            out = chats(**how)
            if how and any(c["title"] == PLAN[0]["title"] and c["state"] == "new" for c in out["chats"]):
                looked.set()
            return out

        def later(job):
            if job["state"] == "run" and job["chat"] not in app.api.answering():
                looked.wait(10)
            look(job)
        app.api.chat_list, team._look = seen, later
        app.ai.says("Compare the offers", waits, "Go with Muster & Holz.")
        _give(app, PLAN[:1])
        expect(app.page.locator(".pjteam .foundKind")).to_have_text("Working")
        app.page.wait_for_timeout(300)
        waits.set()
        expect(app.page.locator(".pjreport")).to_contain_text("Go with Muster & Holz.", timeout=10_000)      # two looks, 2.5 s apart
        assert looked.is_set()


def test_nothing_begins_before_the_user_agrees(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch, ask_first=True) as app:
        page = app.page
        _give(app)
        asked = len(app.ai.seen)
        expect(page.locator(".pjteam .foundKind")).to_have_text(["Needs your OK"] * 3)
        expect(page.locator(".pjteam [data-go]")).to_have_text(["Not needed", "Start all 3"])
        # One of them isn't needed: its chat goes, and the page is back in the main chat.
        page.locator(".pjteam button", has_text="Guest list").click()
        expect(page.locator(".pjwait")).to_contain_text("It starts once you say so.")
        page.click('.pjwait [data-go="cancel"]')
        expect(page.locator(".pjbar b")).to_have_text("Main chat")
        expect(page.locator(".chatlist .chi")).to_have_count(3)
        # One begins from its menu, which offers nothing that makes no sense for it.
        row = _row(page, "Booth builders")
        row.hover()
        row.locator(".chmore").click()
        assert page.locator("#chMenuBox button").all_inner_texts()[:4] == ["Chat settings", "Start", "Not needed", "Rename"]
        app.ai.says("Compare the offers", "Go with Muster & Holz.")
        page.click('#chMenuBox [data-k="start"]')
        expect(page.locator(".pjreport")).to_contain_text("Go with Muster & Holz.")
        assert len(app.ai.seen) == asked + 1
        expect(page.locator(".pjteam [data-go]")).to_have_text(["Not needed", "Start"])
        page.click('.pjteam [data-go="start"]')
        expect(page.locator(".pjreport")).to_have_count(2)
        expect(page.locator(".pjteam [data-go]")).to_have_count(0)


def test_words_for_work_that_waits_go_along_with_it(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch, ask_first=True) as app:
        page = app.page
        _give(app, PLAN[:1])
        page.click(".pjteam button")
        expect(page.locator(".pjwait")).to_be_visible()
        app.ai.says("No glass", threading.Event(), "Then it is Fangyuan.")
        _send(page, "No glass, please.")
        me = page.locator("#chatScroll .me")
        expect(me).to_have_text(["From the main chatCompare the offers of three booth builders.", "No glass, please."])
        expect(page.locator("#chatScroll .chatWait")).to_be_visible()
        chat = page.evaluate("chatId")
        _until(lambda: app.api.live(chat))
        turn, = app.api.chat_get(chat)["turns"]
        assert turn["pending"] and turn["q"] == PLAN[0]["task"] + "\n\nNo glass, please."


def test_what_the_user_adds_and_reads_there(browser, tmp_path, monkeypatch):  # noqa: F811
    """A chat that works for the main chat is a chat like any other."""
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, waits = app.page, [threading.Event(), threading.Event()]
        app.ai.says("Compare the offers", waits[0], "Go with Muster & Holz.")
        _give(app, PLAN[:1])
        page.click(".pjteam button")
        expect(page.locator("#chatScroll .chatWait")).to_be_visible()
        _send(page, "No glass, please.")                       # it waits until the AI has a moment
        expect(page.locator("#chatScroll .me.queued")).to_have_text("No glass, please.")
        app.ai.says("No glass", waits[1], "Then it is Fangyuan.")
        chat = page.evaluate("chatId")
        _until(lambda: app.api.live(chat).added)
        waits[0].set()
        waits[1].set()
        expect(page.locator("#chatScroll .answer").last).to_have_text("Then it is Fangyuan.")
        page.click(".pjmain .cht")
        expect(page.locator(".pjreport .answer")).to_have_text("Then it is Fangyuan.")
        # Deleted: what it has reported stays, but there is nothing to open any more.
        row = _row(page, "Booth builders")
        row.hover()
        row.locator(".chmore").click()
        page.click('#chMenuBox [data-k="del"]')
        page.click("#cbYes")
        expect(page.locator(".pjteam")).to_have_count(0)
        expect(page.locator(".pjreport .meta")).to_contain_text("“Booth builders” is done")
        expect(page.locator(".pjreport button")).to_have_count(0)


def test_what_one_of_them_writes_can_be_followed(browser, tmp_path, monkeypatch):  # noqa: F811
    """As in any other chat. Only the line that says that it needs the user is never seen."""
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, waits = app.page, [threading.Event(), threading.Event()]
        offers = "There are **two** good offers. Muster & Holz builds with wood and asks for 42,000 yuan. Fangyuan builds with metal and asks for 39,000."
        app.ai.says("Compare the offers", [offers, waits[0], " Which one do you want?\n\n[ask]\n", waits[1]])
        _give(app, PLAN[:1])
        page.click(".pjteam button")
        live = page.locator("#chatScroll .answer.live")
        expect(live).to_have_text(offers.replace("*", ""))
        waits[0].set()
        expect(live).to_have_text(offers.replace("*", "") + " Which one do you want?")
        waits[1].set()
        expect(live).to_have_count(0)
        expect(page.locator("#chatScroll .answer")).to_have_text(offers.replace("*", "") + " Which one do you want?")
        expect(page.locator(".chatlist .chgrp")).to_have_text("Needs your reply1")
        page.click(".pjmain .cht")
        expect(page.locator(".pjreport .answer")).to_contain_text("Which one do you want?")
        assert "[ask]" not in page.locator("#chatScroll").inner_text()


def test_the_credits_run_out(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, stopped, waits = app.page, ask.ProviderError("Insufficient points to finish answer", 429), threading.Event()
        stopped.quota, stopped.required_points = "points", 30
        app.ai.says("Compare the offers", waits, stopped, "Go with Muster & Holz.")
        app.account["team"] = {"at_once": 1}
        _give(app, PLAN[:2])
        pills = page.locator(".pjteam .foundKind")
        expect(pills).to_have_text(["Working", "In line"])
        page.locator(".pjteam button", has_text="Hall and transport").click()
        expect(page.locator(".pjwait")).to_have_text("In line. It starts as soon as it’s its turn.")
        app.account["points_used"] = 12000
        waits.set()
        expect(page.locator(".pjwait")).to_have_text("Not enough Credits. It starts when there are some again.")
        expect(_row(page, "Hall and transport")).to_contain_text("Out of Credits")
        _row(page, "Booth builders").locator(".cht").click()
        expect(page.locator(".creditPause")).to_contain_text("Goes on by itself when Credits are back")

        # There are some again: both go on, and the page follows.
        app.account["credits"] = 500
        app.api.team._credits_at = 0
        app.api.team.wake()
        page.evaluate("dispatchEvent(new Event('focus'))")               # it looks by itself, but less often while nothing works
        expect(page.locator("#chatScroll .answer")).to_have_text("Go with Muster & Holz.")
        page.click(".pjmain .cht")
        expect(page.locator(".pjreport")).to_have_count(2)
        expect(page.locator(".pjsum")).to_have_count(1)


def test_the_user_chooses_where_it_was_asked(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, waits, picks = app.page, threading.Event(), app.page.locator(".pick button")
        app.ai.says("Compare the offers", (scope.ASK_TOOL, WHICH, "I began with 18 square metres."))
        app.ai.says("Add up the hall", waits, "All in all 61,500 yuan.")
        _give(app, PLAN[:2])
        report = page.locator(".pjreport")
        expect(report.locator(".meta")).to_contain_text("“Booth builders” needs your reply")
        expect(report.locator(".answer")).to_have_text("I began with 18 square metres. 18 or 36 square metres? "
                                                       "1. 18, a corner (recommended): Like last year 2. 36, open on three sides")
        assert not picks.count()                                         # the buttons are where it was asked
        report.locator("button").click()
        expect(page.locator(".pjbar b")).to_have_text("Booth builders")
        app.ai.says("36, open on three sides", "Then take Fangyuan.")
        picks.nth(1).click()
        expect(page.locator("#chatScroll .answer").last).to_have_text("Then take Fangyuan.")
        expect(page.locator("#chatScroll .me").last).to_have_text("36, open on three sides")
        expect(picks.nth(1)).to_have_attribute("aria-pressed", "true")
        expect(page.locator(".pjbar b")).to_have_text("Booth builders")                # and not in a new chat outside of the project
        waits.set()
        page.click(".pjmain .cht")
        expect(report).to_have_count(3)
        expect(page.locator(".pjsum")).to_have_count(1)

        # The main chat asks, too, and its own row says so.
        expect(page.locator("#chatScroll .chatWait")).to_have_count(0)
        app.ai.says("Which colour", (scope.ASK_TOOL, {"question": "Which one?", "options": ["Blue", "Yellow"]}))
        _send(page, "Which colour for the walls?")
        expect(picks).to_have_count(2)
        expect(page.locator(".pjmain")).to_contain_text("Needs your reply")
        expect(page.locator("#nProjects")).not_to_have_class(re.compile("hasans|busy"))        # you have it in front of you
        app.ai.says("Yellow", "Yellow it is.")
        picks.last.click()
        expect(page.locator("#chatScroll .answer").last).to_have_text("Yellow it is.")
        expect(page.locator(".pjmain")).not_to_contain_text("Needs your reply")
        assert app.api.chat_get(app.main)["turns"][-1]["q"] == "Yellow"


def test_elsewhere_in_the_app(browser, tmp_path, monkeypatch):  # noqa: F811
    """What needs the user is said on every page, and leads to the chat."""
    with _fair(browser, tmp_path, monkeypatch, notify="all") as app:
        page, waits = app.page, [threading.Event(), threading.Event()]
        app.ai.says("Compare the offers", waits[0], "18 or 36 square metres?\n[ask]")
        app.ai.says("Add up the hall", waits[1], RuntimeError("Relay 400: no"))
        _give(app, PLAN[:2])
        page.click("#nChats")
        expect(page.locator("#nProjects")).to_have_class(re.compile("busy"))
        waits[0].set()
        toast = page.locator(".say.tl")
        expect(toast).to_have_text("“Booth builders” needs your replyReply")
        toast.locator("button").click()
        expect(page.locator(".pjbar b")).to_have_text("Booth builders")
        expect(page.locator("#chatScroll .answer")).to_have_text("18 or 36 square metres?")
        page.click("#nProjects")
        card = page.locator(".pjcard .pjpills")
        expect(card).to_have_text(re.compile("1 waiting for you.*1 working"))
        waits[1].set()
        expect(card).to_have_text(re.compile("2 waiting for you"))
        expect(toast).to_have_text("“Hall and transport” couldn’t be finishedOpen")
        expect(page.locator("#nProjects")).to_have_class(re.compile("hasans"))
        page.click("[data-project]")                                     # the chat that was open last
        expect(page.locator(".pjbar b")).to_have_text("Booth builders")
        page.click(".pjmain .cht")
        failed = page.locator(".pjreport").last
        expect(failed.locator(".meta")).to_contain_text("“Hall and transport” couldn’t be finished")
        expect(failed.locator(".answer")).to_have_text("The service is temporarily unavailable. Please try again later.")
        # Now you have seen all of it. Both still wait for you.
        expect(page.locator("#nProjects")).not_to_have_class(re.compile("hasans|busy"))
        page.click("#nProjects")
        expect(card).to_have_text("2 waiting for you")


def test_a_project_that_is_paused(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, waits = app.page, threading.Event()
        app.ai.says("Compare the offers", waits, "Go with Muster & Holz.", "Go with Muster & Holz.")
        _give(app, PLAN[:1])
        expect(page.locator(".pjteam .foundKind")).to_have_text(["Working"])
        page.evaluate("projSend('set', { set: { paused: true } }).then(() => renderChat())")
        waits.set()
        expect(page.locator(".pjteam .foundKind")).to_have_text(["In line"])
        page.click(".pjteam button")
        expect(page.locator(".pjwait")).to_contain_text("This project is paused.")
        page.click("#pjGoOn")
        expect(page.locator("#chatScroll .answer")).to_have_text("Go with Muster & Holz.")
        expect(page.locator(".pjstop")).to_have_count(0)


# ---- scheduled tasks
def _schedule(page, words, **pick):
    page.click('#pjTabs [data-v="tasks"]')
    page.click("#pjAddTask")
    page.fill("#pjtText", words)
    for seg, v in pick.items():
        page.click(f'.pjbox [data-seg="{seg}"] [data-v="{v}"]')
    page.click("#pjGo")
    expect(page.locator(".pjrow")).to_have_count(1)


def test_a_scheduled_task_is_tried_at_once(browser, tmp_path, monkeypatch):  # noqa: F811
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, gate = app.page, threading.Event()
        app.ai.says("Sum up the week", gate, "Two things are done.")
        _schedule(page, "Sum up the week")
        page.get_by_role("button", name="Run now").click()
        expect(page.locator("#chatScroll .me")).to_have_text("Scheduled taskSum up the week")               # it opens the chat
        expect(page.locator(".pjbar b")).to_have_text(f"{datetime.now():%m-%d} Sum up the week")
        expect(_row(page, "Sum up the week")).to_contain_text("Answering")
        gate.set()
        expect(page.locator("#chatScroll .answer")).to_have_text("Two things are done.")
        assert scope.TIMED in app.ai.seen[-1] and "asks it every Monday at 09:00." in app.ai.seen[-1]
        # It is a chat like any other.
        _send(page, "Which two?")
        expect(page.locator("#chatScroll .answer")).to_have_count(2)
        assert scope.TIMED not in app.ai.seen[-1]


def test_a_scheduled_task_runs_by_itself(browser, tmp_path, monkeypatch):  # noqa: F811
    """In a project where nobody has asked anything yet."""
    with _fair(browser, tmp_path, monkeypatch) as app:
        page, api = app.page, app.api
        app.ai.says("Sum up the week", "Two things are done.")
        api.team.all = True                                                                                   # like the one in the tray
        _schedule(page, "Sum up the week", every="day", chat="main")
        expect(page.locator(".pjwhen")).to_contain_text("Every day 09:00 · In the main chat · Next: ")
        page.wait_for_timeout(300)
        assert page.evaluate("teamTimer !== 0") and app.ai.seen == []                                      # the page looks again now and then
        task, = projects.items(api.store, kind="task")
        projects.update(api.store, task["id"], last=time.time() - 2 * 86400)
        page.evaluate("pj.tasks[0].next = 1; renderChat()")
        expect(page.locator(".pjwhen")).to_contain_text("Next: 1970-01-01")
        api.team.wake()
        _until(lambda: "Two things" in str(api.chat_get(app.main)))
        page.evaluate("watchTeam()")
        expect(page.locator(".pjwhen")).not_to_contain_text("1970")
        expect(page.locator("#nProjects")).to_have_class(re.compile("hasans"))
        page.click('#pjTabs [data-v="chats"]')
        expect(page.locator("#chatScroll .me .by")).to_have_text("Scheduled task")
        expect(page.locator("#chatScroll .answer")).to_have_text("Two things are done.")
        expect(page.locator("#nProjects")).not_to_have_class(re.compile("hasans"))
