"""The message box while the AI works on an answer: stop, send more, interrupt. In a real page, with a stand-in
for the server (test_live.py)."""
import time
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
        page.now, page.said, page.words = page.locator("#chatScroll .askNow"), page.locator("#chatScroll .me"), page.locator("#chatScroll .answer")
        yield page


def send(page, question):
    """Ask, and wait until the request that is held has arrived."""
    page.box.fill(question)
    page.box.press("Enter")
    assert page.relay.began.acquire(timeout=10)


def order(page):
    """What is below each other in the chat, by its class names."""
    return page.locator("#chatScroll > *").evaluate_all("l => l.map(e => e.className)")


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


def test_what_you_send_waits_until_the_ai_is_done_with_its_step(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(looks(query="lunch")), relay.held(says("Both at noon."))]
    send(chat, "When was lunch?")
    chat.box.press_sequentially("And din")
    expect(chat.button).to_have_attribute("aria-label", "Add this without interrupting")
    chat.box.dispatch_event("keydown", {"key": "Enter", "keyCode": 229, "bubbles": True})              # picks a word in an input method
    chat.box.dispatch_event("keydown", {"key": "Enter", "isComposing": True, "bubbles": True})
    assert chat.said.count() == 1 and chat.box.input_value() == "And din" and chat.now.count() == 0
    line = chat.locator(".chatWait").element_handle()
    chat.box.press_sequentially("ner?")
    chat.box.press("Enter")
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?"] and chat.box.input_value() == ""
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    assert order(chat) == ["me", "bot", "me more queued", "queueHint"]
    assert chat.locator(".queueHint").inner_text().split("\n") == ["Sends when the AI finishes this step", "Ctrl + Enter", "Interrupt and send now"]
    chat.box.fill("With whom?")
    chat.box.press("Enter")
    chat.wait_for_timeout(1200)                                     # it looks how far the AI is
    assert order(chat) == ["me", "bot", "me more queued", "me more queued", "queueHint"] and not relay.stops
    assert chat.evaluate("document.activeElement.id") == "cIn"
    relay.go()
    assert relay.began.acquire(timeout=10) and relay.asked()[1:] == [scope.ADDED + "And dinner?", scope.ADDED + "With whom?"]
    expect(chat.locator(".queueHint")).to_have_count(0)             # now the AI has got them
    assert order(chat) == ["me", "me more", "me more", "bot"] and line.evaluate("e => e.isConnected")
    chat.evaluate("renderChat()")
    assert line.evaluate("e => e.isConnected")                      # and nothing has to be drawn again

    # The answer comes while the user is typing the next thing: nothing happens to it.
    chat.box.press_sequentially("Thanks a l")
    chat.evaluate("$('cIn').setSelectionRange(3, 5); $('cIn').mine = true")
    relay.go()
    expect(chat.words).to_have_text(["Both at noon."])
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?", "With whom?"]
    assert chat.evaluate("[$('cIn').mine, $('cIn').value, $('cIn').selectionStart, $('cIn').selectionEnd, document.activeElement.id]") == [
        True, "Thanks a l", 3, 5, "cIn"]
    settled(chat)
    assert order(chat) == ["me", "me more", "me more", "bot"]


def test_two_messages_in_a_row(chat):
    """The second one waits, too, although the app has only just heard of the first."""
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(looks(query="lunch")), says("Both at noon.")]
    chat.route("**/api/ask", lambda route: (time.sleep(.6), route.continue_()))
    for words in ("When was lunch?", "And dinner?", "With whom?"):
        chat.box.fill(words)
        chat.box.press("Enter")
        expect(chat.box).to_have_value("")                          # the first one goes only once the page has the list of chats
    assert order(chat) == ["me", "bot", "me more queued", "me more queued", "queueHint"]
    assert relay.began.acquire(timeout=10) and relay.asked() == ["When was lunch?"]
    chat.wait_for_timeout(500)
    relay.go()
    expect(chat.words).to_have_text(["Both at noon."])
    assert relay.asked() == ["When was lunch?", scope.ADDED + "And dinner?", scope.ADDED + "With whom?"] and not relay.stops
    settled(chat)
    assert len(chat.api.chat_get(chat.evaluate("chatId"))["turns"]) == 1


def test_what_comes_too_late_is_the_next_question(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(says(LONG)), relay.held(says("At seven."))]
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.button.click()
    chat.box.fill("With whom?")
    chat.box.press("Enter")
    chat.wait_for_timeout(200)
    relay.go()
    expect(chat.words).to_have_count(1)
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?", "With whom?"]
    assert order(chat) == ["me", "bot", "me", "me more", "bot"] and chat.locator(".chatWait").count() == 1
    expect(chat.button).to_have_attribute("aria-label", "Stop")
    assert relay.began.acquire(timeout=10)
    # The first answer is what one reads now. The next one doesn't tear the page away from it.
    chat.set_viewport_size({"width": 700, "height": 520})
    expect(chat.words).to_have_text([LONG.strip()])
    chat.wait_for_timeout(300)
    top = chat.evaluate("$('chatScroll').scrollTop")
    assert top < 20 and not chat.evaluate("inView(document.querySelector('.chatWait'))")
    relay.go()
    expect(chat.words).to_have_text([LONG.strip(), "At seven."])
    settled(chat)
    assert chat.evaluate("$('chatScroll').scrollTop") == top and chat.locator(".caret").count() == 0
    assert [t["q"] for t in chat.api.chat_get(chat.evaluate("chatId"))["turns"]] == ["When was lunch?", "And dinner?\n\nWith whom?"]


def test_the_next_answer_comes_into_view_when_you_wait_for_it(chat):
    relay, expect = chat.relay, playwright.expect
    chat.set_viewport_size({"width": 700, "height": 520})
    relay.replies = [relay.held(says("At noon.")), relay.held(says(LONG))]
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.wait_for_timeout(200)
    relay.go()
    expect(chat.words).to_have_text(["At noon."])
    assert relay.began.acquire(timeout=10) and chat.evaluate("inView(document.querySelector('.chatWait'))")
    relay.go()
    expect(chat.words).to_have_text(["At noon.", LONG.strip()])
    assert abs(chat.said.nth(1).bounding_box()["y"] - chat.locator("#chatScroll").bounding_box()["y"] - 8) < 2       # its question at the top


def test_sent_in_the_moment_the_answer_comes(chat):
    """The app gets both messages only after the answer is there. They are the next question, together."""
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(says("At noon.")), relay.held(looks(query="dinner")), says("At seven, with Dana.")]
    send(chat, "When was lunch?")
    chat.route("**/api/chat/progress*", lambda route: route.fulfill(json={}))         # as if the answer was on its way already
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.box.fill("With whom?")
    chat.box.press("Enter")
    chat.wait_for_timeout(300)
    chat.unroute("**/api/chat/progress*")
    chat.route("**/api/chats", lambda route: (time.sleep(.3), route.continue_()))
    relay.go()
    assert relay.began.acquire(timeout=10)
    expect(chat.words).to_have_text(["At noon."])
    expect(chat.said).to_have_text(["When was lunch?", "And dinner?", "With whom?"])
    chat.wait_for_timeout(300)
    relay.go()
    expect(chat.words).to_have_text(["At noon.", "At seven, with Dana."])
    settled(chat)
    assert "With whom?" in relay.asked()[-1] and not relay.stops
    assert chat.said.all_inner_texts() == ["When was lunch?", "And dinner?", "With whom?"]




@pytest.mark.parametrize("how", ["Control+Enter", "Meta+Enter", "click", "elsewhere"])
def test_interrupting_for_what_waits(chat, how):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch", 4, stopped=True)), relay.held(says("At seven."))]
    send(chat, "When was lunch?")
    for words in ("No, dinner", "With whom?"):
        chat.box.fill(words)
        chat.box.press("Enter")
    chat.wait_for_timeout(300)
    assert not relay.stops
    if how == "elsewhere":                                          # the box has lost the focus
        chat.locator("#chatScroll .me").first.click()
        assert chat.evaluate("document.activeElement === document.body")
        chat.keyboard.press("Control+Enter")
    else:
        chat.now.click() if how == "click" else chat.box.press(how)
    assert order(chat) == ["me", "me more", "me more", "bot"]       # at once
    assert relay.began.acquire(timeout=10) and relay.asked() == ["When was lunch?", scope.ADDED + "No, dinner", scope.ADDED + "With whom?"]
    assert len(relay.stops) == 1 and chat.evaluate("document.activeElement.id") == "cIn"
    chat.box.press("Control+Enter")                                 # nothing waits any more
    chat.wait_for_timeout(300)
    assert len(relay.stops) == 1
    relay.go()
    expect(chat.words).to_have_text(["At seven."])
    assert chat.said.all_inner_texts() == ["When was lunch?", "No, dinner", "With whom?"]
    settled(chat)


def test_sending_and_interrupting_at_once(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch", 4, stopped=True)), says("At seven.")]
    send(chat, "When was lunch?")
    chat.box.fill("Or rather")
    chat.box.press("Enter")
    chat.box.fill("dinner")
    chat.box.press("Control+Enter")                                 # what waits already goes along
    assert order(chat) == ["me", "me more", "me more", "bot"]
    expect(chat.words).to_have_text(["At seven."])
    assert len(relay.stops) == 1 and relay.asked() == ["When was lunch?", scope.ADDED + "Or rather", scope.ADDED + "dinner"]
    settled(chat)
    assert chat.evaluate("document.activeElement.id") == "cIn"
    relay.replies = [says("Good night.")]
    chat.box.fill("Bye")
    chat.box.press("Control+Enter")                                 # nothing to interrupt: it is just sent
    expect(chat.words).to_have_text(["At seven.", "Good night."])


def test_stopping_while_something_waits(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch was", 4, stopped=True))]
    relay.knows = False
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.wait_for_timeout(600)
    chat.button.click()
    expect(chat.locator(".waitLabel")).to_have_text("Stopping")
    assert chat.now.count() == 0 and order(chat) == ["me", "bot", "me more queued"]      # nothing to interrupt any more
    chat.box.press("Control+Enter")
    relay.now.set()
    expect(chat.words).to_have_text(["Lunch was"])
    settled(chat)
    assert order(chat) == ["me", "me more", "bot"] and len(relay.calls) == 1


def test_stopping_right_after_sending_something(chat):
    """The message is on its way to the app when the answer is stopped. It must not come after that and start a new one."""
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(None, says("Lunch was", 4, stopped=True))]
    send(chat, "When was lunch?")
    chat.wait_for_timeout(600)
    chat.route("**/api/ask/add", lambda route: (time.sleep(.4), route.continue_()))
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.evaluate("$('cSend').sent = 0")
    chat.button.click()
    expect(chat.words).to_have_text(["Lunch was"])
    settled(chat)
    assert order(chat) == ["me", "me more", "bot"] and len(relay.calls) == 1


def test_after_a_reload_and_from_another_page(chat):
    relay, expect = chat.relay, playwright.expect
    relay.replies = [relay.held(looks(query="lunch")), relay.held(None, says("Lunch was", 4, stopped=True)), relay.held(says("At seven."))]
    send(chat, "When was lunch?")
    chat.box.fill("And dinner?")
    chat.box.press("Enter")
    chat.wait_for_timeout(200)
    relay.go()
    assert relay.began.acquire(timeout=10)
    chat.box.fill("With whom?")
    chat.box.press("Enter")
    chat.wait_for_timeout(200)
    cid = chat.evaluate("chatId")
    # The page knows only what the app has kept: the AI has got one of them, the other one waits.
    chat.evaluate("cid => { delete asking[cid]; thread = []; chatId = ''; $('main').innerHTML = ''; return showChats(cid); }", cid)
    expect(chat.said).to_have_text(["When was lunch?", "And dinner?", "With whom?"])
    assert order(chat) == ["me", "me more", "bot", "me more queued", "queueHint"]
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
    assert chat.said.all_inner_texts() == ["When was lunch?"] and order(chat) == ["me", "bot"]
    relay.go()
    expect(chat.words).to_have_text(["At noon."])
    assert chat.box.input_value() == "And dinner?"


@pytest.mark.parametrize("lang, words", [
    ("zh-Hans", ("停止", "补充给 AI，不打断", "AI 想完这一步就发出去", "打断并立刻发送", "正在停止", "已停止")),
    ("zh-Hant", ("停止", "補充給 AI，不打斷", "AI 想完這一步就傳送", "打斷並立刻傳送", "正在停止", "已停止"))])
def test_other_languages(chat, lang, words):
    relay, expect = chat.relay, playwright.expect
    chat.evaluate("l => { LANG = l; renderChat(); }", lang)
    relay.replies = [relay.held(None, says("中午", 3, stopped=True))]
    relay.knows = False
    send(chat, "午饭是几点？")
    expect(chat.button).to_have_attribute("title", words[0])
    chat.box.fill("晚饭呢？")
    expect(chat.button).to_have_attribute("title", words[1])
    chat.box.press("Enter")
    assert chat.locator(".queueHint").inner_text().split("\n") == [words[2], "Ctrl + Enter", words[3]]
    chat.wait_for_timeout(600)
    chat.button.click()
    expect(chat.locator(".waitLabel")).to_have_text(words[4])
    relay.now.set()
    expect(chat.locator("#chatScroll .meta")).to_contain_text(words[5])
