"""AI memory in a real page: what an answer used, what was noted down and taken back, and the window to manage it."""
import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace

from deskmemory import __main__ as cli
from deskmemory import memories
from deskmemory.ask import Asker
from server import memory_scope as scope
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

PRO = ["assistant", "auto_web", "memory"]
MAX = PRO + ["auto_memory", "past_chats"]
expect = playwright.expect


@contextmanager
def _page(browser, tmp_path, monkeypatch, features=MAX, lang="en"):
    """The app with an AI that answers `ai.steps` and notes down `ai.notes`."""
    ai = SimpleNamespace(steps=[], notes=[], hold=threading.Event())
    ai.hold.set()

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            reply = ai.steps.pop(0) if ai.steps else "Fine."
            part = {"text": reply} if isinstance(reply, str) else {"functionCall": {"name": reply[0], "args": reply[1]}}
            return {"role": "model", "parts": [part]}
        return Asker(store, SimpleNamespace(model="demo", step=step, spent=2)), ""

    def remember(body):
        if body["task"] == "cues":
            return {"cues": [["x"]] * len(body["memories"])}
        if body["task"] == "titles":
            return {"titles": [""] * len(body["chats"])}
        ai.hold.wait(8)
        return scope.learned(body, json.dumps({"changes": ai.notes.pop(0) if ai.notes else []}))
    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        settings = api._settings()
        settings.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: settings)
        monkeypatch.setattr(api, "_me_real", lambda **kw: {"signed_in": True, "user": "fixture", "plan": "max", "ai": True,
                                                          "features": features})
        api.memory.connect = lambda asked: (SimpleNamespace(remember=remember), features)
        page.evaluate("([f, lang]) => { me.features = f; setPref('webMode', 'off'); LANG = lang; applyLang(); fillModels(); renderChat(); }",
                      [features, lang])
        try:
            yield page, api, ai
        finally:
            api.memory.close()


def _ask(page, text):
    page.fill("#cIn", text)
    page.click("#cSend")


def test_a_busy_server_breaks_nothing(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, ai):
        memories.add(api.store, "Mom doesn't eat spicy food", "person", "chat", cues="dinner")
        ai.steps = ["A place without spicy dishes. [mem1]"]
        _ask(page, "Where should we take Mom for dinner?")
        page.click(".drew [data-drew]")
        page.evaluate("window.fetch = async () => Response.json({ error:'busy' })")
        page.get_by_role("button", name="Manage").click()
        expect(page.locator(".say")).to_contain_text("try again later")
        page.evaluate("openSettings('general')")
        expect(page.locator("#mmSet")).to_be_visible()
        expect(page.locator("#mmWait")).to_have_text("")


def test_what_an_answer_used_and_noted(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, ai):
        memories.add(api.store, "Mom <img src=x onerror=alert(1)> doesn't eat spicy food", "person", "import:chatgpt", cues="dinner")
        ai.steps = ["Try the steamed fish.\n[mem1]"]
        ai.notes = [[{"op": "add", "text": "Dinner with Mom on Friday", "kind": "project", "quote": "dinner with Mom on Friday"},
                     {"op": "add", "text": "Allergic to peanuts", "kind": "me", "quote": "I'm allergic to peanuts"}]]
        ai.hold.clear()
        _ask(page, "Where should I have dinner with Mom on Friday? I'm allergic to peanuts")
        used = page.locator("[data-drew]")
        expect(used).to_have_text("Used 1 memory")
        expect(page.locator("#ans0")).to_have_text("Try the steamed fish.")
        assert not page.locator(".webTurns").is_visible() and not page.locator(".memLine").count()
        used.click()
        expect(page.locator(".webTurns")).to_contain_text("Mom <img src=x onerror=alert(1)> doesn't eat spicy food · Imported from ChatGPT")

        # The rest arrives a moment later, without touching what is being typed.
        page.fill("#cIn", "And on Sat")
        ai.hold.set()
        lines = page.locator(".memLine")
        expect(lines).to_have_count(2)
        assert page.input_value("#cIn") == "And on Sat"
        expect(lines.nth(0)).to_contain_text("Remembered: Dinner with Mom on Friday")
        expect(lines.nth(1)).to_contain_text("Remember “Allergic to peanuts”?")
        assert [r["text"] for r in memories.rows(api.store, "pending")] == ["Allergic to peanuts"]
        lines.nth(1).get_by_role("button", name="Remember").click()
        expect(lines.nth(1)).to_contain_text("Remembered: Allergic to peanuts")
        lines.nth(0).get_by_role("button", name="Undo").click()
        expect(lines).to_have_count(1)
        assert {r["text"][:3] for r in memories.rows(api.store)} == {"Mom", "All"}

        # The same after opening the chat again, and from there to the window.
        page.evaluate("chatList = []; const id = chatId; newChat(); showChats(id)")
        expect(page.locator(".memLine")).to_have_count(1)
        page.locator(".memLine .said").click()
        row = page.locator(".mmrow.flash")
        expect(row).to_contain_text("Allergic to peanuts")
        row.get_by_role("button", name="Delete").click()
        expect(page.locator(".mmrow")).to_have_count(1)
        page.click("#mmDone")
        expect(page.locator(".memLine")).to_have_count(0)


def test_told_to_change_and_forget(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch, PRO, "zh-Hans") as (page, api, ai):
        memories.add(api.store, "住在城东", "me", "chat", source_date="2026-01-05", cues="搬家")
        ai.steps = [("save_memory", {"text": "住在城西", "kind": "me", "replaces": "mem1"}), "更新了。"]
        _ask(page, "记住我搬到城西了")
        line = page.locator(".memLine")
        expect(line).to_contain_text("更新了：住在城西")
        line.get_by_role("button", name="撤销").click()
        expect(line).to_have_count(0)
        assert [r["text"] for r in memories.rows(api.store)] == ["住在城东"]
        ai.steps = [("forget_memory", {"ids": ["mem1"]}), "忘掉了。"]
        _ask(page, "忘掉我住在哪里")
        expect(line).to_contain_text("忘掉了：住在城东")
        assert not memories.rows(api.store)
        line.get_by_role("button", name="撤销").click()
        expect(line).to_have_count(0)
        assert [r["text"] for r in memories.rows(api.store)] == ["住在城东"]


def test_the_window(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, _):
        page.evaluate("memoryBox()")
        expect(page.locator(".mmempty")).to_contain_text("Nothing yet")
        assert not page.locator("#mmClear").is_visible()
        page.click("#mmAdd")
        page.keyboard.type("My password is hunter2024")
        page.keyboard.press("Enter")
        toast = page.locator(".say")
        expect(toast.first).to_contain_text("can’t be saved as memories")
        assert page.input_value("#mmNew input") == "My password is hunter2024", "to put right, not lost"
        for text in ("My boss is Gao", "Likes strong coffee", "Works in Leeds"):
            page.fill("#mmNew input", text)
            page.keyboard.press("Enter")
            expect(page.locator(".mmrow", has_text=text)).to_be_visible()
        assert page.locator("#mmList h2").all_inner_texts() == ["ABOUT ME · 1", "PREFERENCES · 1", "PEOPLE · 1"]

        # Changing one: saved when you click elsewhere, left alone with Escape, which doesn't close the window.
        gao = page.locator(".mmrow", has=page.get_by_text("Gao"))
        gao.get_by_role("button", name="Edit").click()
        page.locator(".mmrow textarea").fill("Something else")
        page.keyboard.press("Escape")
        expect(gao).to_contain_text("My boss is Gao")
        gao.get_by_role("button", name="Edit").click()
        page.locator(".mmrow textarea").fill("My boss is Guo")
        page.locator(".mmbox h1").click()
        expect(page.locator(".mmrow", has_text="My boss is Guo")).to_have_count(1)
        assert "My boss is Guo" in [r["text"] for r in memories.rows(api.store)]

        page.locator(".mmrow", has_text="coffee").get_by_role("button", name="Pin").click()
        expect(page.locator("#mmList h2").first).to_have_text("Pinned · 1")
        assert [r["text"] for r in memories.rows(api.store) if r["pinned"]] == ["Likes strong coffee"]
        page.click("#mmFind")
        page.keyboard.type("lee WORK")
        expect(page.locator(".mmrow")).to_have_count(1)
        page.fill("#mmQ", "nothing like it")
        expect(page.locator(".mmempty")).to_have_text("No matching memories.")
        page.click("#mmFind")
        expect(page.locator(".mmrow")).to_have_count(3)

        page.locator(".mmrow", has_text="Leeds").get_by_role("button", name="Delete").click()
        expect(page.locator(".mmrow")).to_have_count(2)
        page.locator(".say.tl button").click()
        expect(page.locator(".mmrow")).to_have_count(3)

        page.click("#mmClear")
        page.click("dialog [data-no]")
        assert len(memories.rows(api.store)) == 3
        page.click("#mmClear")
        expect(page.locator("dialog p")).to_contain_text("All 3 memories")
        page.click("dialog [data-yes]")
        expect(page.locator(".mmempty")).to_be_visible()
        assert not memories.rows(api.store)


def test_the_switches(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, _):
        page.evaluate("memoryBox()")
        use, learn, diary = (page.locator(f"[data-pref={k}]") for k in ("use", "learn", "diary"))
        assert use.is_checked() and learn.is_checked() and not diary.is_checked()
        diary.click()
        expect(diary).to_be_checked()
        use.click()
        expect(learn).to_be_disabled()
        assert not learn.is_checked() and memories.prefs(api.store) == {"use": False, "learn": False, "diary": False}
        use.click()
        expect(diary).to_be_enabled()
        assert memories.prefs(api.store) == {"use": True, "learn": True, "diary": True}


def test_max_only_switches_lead_to_the_plans(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch, PRO) as (page, api, _):
        page.evaluate("memoryBox()")
        learn = page.locator("[data-pref=learn]")
        assert not learn.is_checked() and page.locator("[data-pref=use]").is_checked()
        learn.click()
        expect(page.locator("#sSub")).to_have_class("on")
        assert not page.locator(".mmbox").is_visible() and memories.prefs(api.store)["learn"], "unchanged for when they have Max"


def test_importing_from_the_window_comes_back_to_it(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, _):
        page.evaluate("memoryBox()")
        page.click("#mmImport")
        page.click("#imBack")
        expect(page.locator(".mmbox")).to_be_visible()
        page.click("#mmImport")
        page.click("#imPaste")
        page.fill("#imText", "DESKMEMORY-MEMORY-1\nme | 2025-06-01 | Lives in Leeds\nperson | 2025-07-01 | Boss: Gao")
        page.click("#imRead")
        page.click("#imSave")
        expect(page.locator(".mmrow")).to_have_count(2)
        expect(page.locator(".mmrow").first).to_contain_text("Imported from another AI")


def test_many_memories_and_chats(browser, tmp_path, monkeypatch):
    with _page(browser, tmp_path, monkeypatch) as (page, api, _):
        memories.add_many(api.store, [{"text": f"Fact number {i}", "kind": "other", "cues": "x"} for i in range(450)], "manual")
        last = memories.rows(api.store)[-1]["id"]
        page.evaluate("memoryBox()")
        expect(page.locator(".mmrow")).to_have_count(200)
        page.locator("[data-act=more]").click()
        expect(page.locator(".mmrow")).to_have_count(400)
        page.evaluate("id => memoryBox(id)", last)
        expect(page.locator(".mmrow.flash")).to_be_in_viewport()
        page.click("#mmDone")
        with api.store.lock, api.store.conn as conn:
            conn.executemany("INSERT INTO chats VALUES (?, 'An earlier chat', 1, ?, '[]')", [(f"old{i}", i) for i in range(700)])
        page.evaluate("showChats()")
        expect(page.locator(".chi")).to_have_count(300)
        page.click("#chOlder")
        expect(page.locator(".chi")).to_have_count(600)
        page.click("#chOlder")
        expect(page.locator(".chi")).to_have_count(700)
        expect(page.locator("#chOlder")).to_have_count(0)
