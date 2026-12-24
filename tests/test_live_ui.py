"""The message box while the AI works on an answer: stop, add something, interrupt. In a real page, with a stand-in
for the server (test_live.py)."""
import urllib.request

import pytest

from deskmemory import ask, live, privacy
from server import memory_scope as scope
from test_chat_ui_memory import _desktop
from test_live import Relay, looks, says
from test_phone_ui import browser, playwright  # noqa: F401

LONG = "Lunch was at noon, in the small place on the corner. " * 40


@pytest.fixture
def chat(browser, tmp_path, monkeypatch):  # noqa: F811
    relay = Relay()
    privacy.save_settings(tmp_path, privacy.Settings(ai_provider="relay", ai_relay_url="https://example.invalid"))
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "login")
    monkeypatch.setattr(urllib.request, "urlopen", relay)
    monkeypatch.setattr(ask.Asker, "_run_tool", lambda *_: {"results": [{"id": 100, "text": "Lunch at noon"}]})
    with _desktop(browser, tmp_path) as (page, api):
        monkeypatch.setattr(api.memory, "wake", lambda **_: None)
        page.evaluate("me.features = ['assistant','stop','auto_web']; me.web = {searches:5, pages:5}; fillModels()")
        page.relay, page.api, page.box, page.button = relay, api, page.locator("#cIn"), page.locator("#cSend")
        page.now, page.said, page.words = page.locator("#cNow"), page.locator("#chatScroll .me"), page.locator("#chatScroll .answer")
        yield page


def send(page, question):
    """Ask, and wait until the request that is held has arrived."""
    page.box.fill(question)
    page.box.press("Enter")
    assert page.relay.began.acquire(timeout=10)


def settled(page):
    playwright.expect(page.locator("#chatScroll .chatWait")).to_have_count(0)
    playwright.expect(page.button).to_have_attribute("aria-label", "Send")


def test_the_button_stops_the_answer(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch was at", 7, stopped=True)), relay.held(None, says("", 0, stopped=True))]
    expect(chat.button).to_have_attribute("aria-label", "Send")
    arrow = chat.button.inner_html()
    chat.box.fill("When was lunch?")
    chat.button.dblclick()                                          # the second click must not stop it
    assert relay.began.acquire(timeout=10)
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    assert chat.button.inner_html() != arrow and chat.box.input_value() == "" and not relay.stops
    chat.box.press("Enter")                                         # nor an Enter too many
    chat.wait_for_timeout(600)
    assert not relay.stops and chat.said.all_inner_texts() == ["When was lunch?"]
    relay.knows = False                                             # the server takes a moment
    chat.button.click()
    expect(chat.locator(".waitLabel")).to_have_text("Stopping")
    expect(chat.button).to_be_disabled()
    relay.now.set()
    expect(chat.words).to_have_text(["Lunch was at"])
    assert chat.locator("#chatScroll .meta").inner_text().startswith("Stopped · claude-opus-5-6 · ") and "7 Credits" in chat.locator("#chatScroll .meta").inner_text()
    settled(chat)

    relay.knows = True
    send(chat, "And dinner?")
    chat.wait_for_timeout(600)
    chat.button.focus()
    chat.keyboard.press("Enter")                                    # from the keyboard, too
    settled(chat)
    assert chat.locator("#chatScroll .meta").all_inner_texts()[1] == "Stopped · 0 Credits" and chat.words.count() == 1
    assert chat.evaluate("chatText(chatId).then(x => x.text)").count("Stopped") == 2


def test_the_cost_comes_later_when_the_ai_had_not_begun(chat, monkeypatch):
    monkeypatch.setattr(live, "PATIENCE", .1)
    relay, expect = chat.relay, playwright.expect
    relay.replies, relay.knows = [relay.held(None, says("", 3, stopped=True))], False
    send(chat, "When was lunch?")
    chat.wait_for_timeout(600)
    chat.button.click()
    settled(chat)
    assert chat.locator("#chatScroll .meta").inner_text() == "Stopped"      # not "0 Credits": nobody knows yet
    relay.now.set()
    expect(chat.locator("#chatScroll .meta")).to_have_text("Stopped · 3 Credits")


def test_adding_something_without_interrupting(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(looks(query="lunch")), relay.held(says("Both at noon."))]
    send(chat, "When was lunch?")
    assert chat.now.is_hidden()
    chat.box.press_sequentially("And din")
    expect(chat.button).to_have_attribute("aria-label", "Add this without interrupting")
    assert chat.now.inner_text().replace("\n", " ") == "Ctrl + Enter Interrupt and send now"
    chat.box.dispatch_event("keydown", {"key": "Enter", "keyCode": 229, "bubbles": True})              # picks a word in an input method
    chat.box.dispatch_event("keydown", {"key": "Enter", "isComposing": True, "bubbles": True})
    assert chat.said.count() == 1 and chat.box.input_value() == "And din"
    wait = chat.locator(".chatWait").element_handle()
    chat.box.press_sequentially("ner?")
    chat.box.press("Enter")
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?"] and chat.box.input_value() == ""
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    assert chat.now.is_hidden() and wait.evaluate("e => e.isConnected") and not relay.stops
    assert chat.evaluate("document.activeElement.id") == "cIn"
    chat.wait_for_timeout(200)
    relay.go()
    assert relay.began.acquire(timeout=10) and relay.asked()[-1] == scope.ADDED + "And dinner?"

    # The answer comes while the user is typing the next thing: nothing happens to it.
    chat.box.press_sequentially("Thanks a l")
    chat.evaluate("$('cIn').setSelectionRange(3, 5); $('cIn').mine = true")
    relay.go()
    expect(chat.words).to_have_text(["Both at noon."])
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?"]
    assert chat.evaluate("[$('cIn').mine, $('cIn').value, $('cIn').selectionStart, $('cIn').selectionEnd, document.activeElement.id]") == [
        True, "Thanks a l", 3, 5, "cIn"]
    settled(chat)
    assert chat.now.is_hidden()                                     # there is nothing to interrupt any more


def test_what_comes_too_late_is_the_next_question(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(says(LONG)), relay.held(says("At seven."))]
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.button.click()
    chat.wait_for_timeout(200)
    relay.go()
    expect(chat.words).to_have_count(1)
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?"]
    order = chat.locator("#chatScroll > *").evaluate_all("l => l.map(e => e.className)")
    assert order == ["me", "bot", "me", "bot"] and chat.locator(".chatWait").count() == 1
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    assert relay.began.acquire(timeout=10)
    chat.evaluate("$('chatScroll').scrollTop = 30")                 # reading the first answer meanwhile
    chat.wait_for_timeout(2000)
    assert chat.evaluate("$('chatScroll').scrollTop") == 30
    relay.go()
    expect(chat.words).to_have_text([LONG.strip(), "At seven."])
    settled(chat)
    assert [t["q"] for t in chat.api.chat_get(chat.evaluate("chatId"))["turns"]] == ["When was lunch?", "And dinner?"]


@pytest.mark.parametrize("how", ["Control+Enter", "Meta+Enter", "click"])
def test_interrupting(chat, how):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch", 4, stopped=True)), says("At seven.")]
    send(chat, "When was lunch?")
    chat.box.fill("No, dinner")
    chat.now.click() if how == "click" else chat.box.press(how)
    expect(chat.words).to_have_text(["At seven."])
    assert len(relay.stops) == 1 and chat.said.all_inner_texts() == ["When was lunch?", "No, dinner"]
    settled(chat)
    assert chat.evaluate("document.activeElement.id") == "cIn"
    relay.replies = [says("Good night.")]
    chat.box.fill("Bye")
    chat.box.press("Control+Enter")                                 # nothing to interrupt: it is just sent
    expect(chat.words).to_have_text(["At seven.", "Good night."])


def test_after_a_reload_and_from_another_page(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch was", 4, stopped=True)), relay.held(says("At seven."))]
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.wait_for_timeout(200)
    cid = chat.evaluate("chatId")
    # The page knows only what the app has kept.
    chat.evaluate("cid => { delete asking[cid]; thread = []; chatId = ''; $('main').innerHTML = ''; return showChats(cid); }", cid)
    expect(chat.said).to_have_text(["When was lunch?", "And dinner?"])
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    chat.wait_for_timeout(600)
    chat.button.click()
    expect(chat.words).to_have_text(["Lunch was"])
    settled(chat)

    send(chat, "Dinner, please")
    chat.evaluate("setPage('notes')")
    expect(chat.locator("#nChats")).to_have_class("busy")
    relay.go()
    expect(chat.locator("#nChats")).to_have_class("hasans")
    chat.click("#nChats")
    expect(chat.words).to_have_text(["Lunch was", "At seven."])


def test_the_text_comes_back_when_it_was_not_sent(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(says("At noon."))]
    send(chat, "When was lunch?")
    chat.route("**/api/ask/add", lambda route: route.abort())
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    expect(chat.box).to_have_value("And dinner?")
    assert chat.said.all_inner_texts() == ["When was lunch?"]
    relay.go()
    expect(chat.words).to_have_text(["At noon."])
    assert chat.box.input_value() == "And dinner?"


@pytest.mark.parametrize("lang, words", [
    ("zh-Hans", ("停止", "补充给 AI，不打断", "Ctrl + Enter 打断并立刻发送", "正在停止", "已停止")),
    ("zh-Hant", ("停止", "補充給 AI，不打斷", "Ctrl + Enter 打斷並立刻傳送", "正在停止", "已停止"))])
def test_other_languages(chat, lang, words):
    relay, expect = chat.relay, playwright.expect
    chat.evaluate("l => { LANG = l; renderChat(); }", lang)
    relay.replies = [relay.held(None, says("中午", 3, stopped=True))]
    relay.knows = False
    send(chat, "午饭是几点？")
    expect(chat.button).to_have_attribute("title", words[0])
    chat.box.fill("晚饭呢？")
    expect(chat.button).to_have_attribute("title", words[1])
    assert chat.now.inner_text().replace("\n", " ") == words[2]
    chat.box.fill("")
    chat.wait_for_timeout(600)
    chat.button.click()
    expect(chat.locator(".waitLabel")).to_have_text(words[3])
    relay.now.set()
    expect(chat.locator("#chatScroll .meta")).to_contain_text(words[4])
