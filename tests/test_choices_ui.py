"""The buttons with what the AI lets the user choose from, in a real page with a stand-in for the server."""
import pytest

from server import memory_scope as scope
from test_live import says
from test_live_ui import chat, settled  # noqa: F401
from test_phone_ui import browser, playwright  # noqa: F401

ASKED = {"question": "How will you get there?", "options": [
    {"label": "By train", "note": "Slower, but you can read", "recommended": True}, {"label": "By car", "note": "You can stop on the way"},
    {"label": "Not at all"}]}
AS_TEXT = ("**How will you get there?**\n1. **By train** (recommended): Slower, but you can read\n2. **By car**: You can stop on the way\n"
           "3. **Not at all**")


def asks(text="Sunday will be dry.", **more):
    reply = says(text, **more)
    reply["response"]["candidates"][0]["content"]["parts"] = [{"text": text}] * bool(text) + [
        {"functionCall": {"name": scope.ASK_TOOL, "args": ASKED, "id": "a1"}}]
    return reply


@pytest.fixture
def page(chat):  # noqa: F811
    chat.relay.me["features"].append("choices")
    chat.rows, chat.hint = chat.locator(".pick button"), chat.locator(".pick > small")
    return chat


def state(page):
    """[(what stands on the button, can it be used, is it the one that was chosen)]"""
    return page.rows.evaluate_all("""l => l.map(b => [
        b.innerText.split("\\n").map(x => x.replace(/\\s+/g, " ").trim()).filter(Boolean), !b.disabled, b.ariaPressed === "true"])""")


def test_a_click_goes_on_with_the_chat(page):
    relay, expect = page.relay, playwright.expect
    relay.replies = [asks(), relay.held(says("Then take the coast road."))]
    page.box.fill("Plan my weekend in Portland")
    page.box.press("Enter")
    expect(page.rows).to_have_count(3)
    assert page.locator("#ans0").inner_text() == "Sunday will be dry." and page.locator(".pick > b").inner_text() == ASKED["question"]
    assert state(page) == [[["1", "By train Recommended", "Slower, but you can read"], True, False],
                           [["2", "By car", "You can stop on the way"], True, False], [["3", "Not at all"], True, False]]
    assert page.hint.inner_text() == "Or type your own answer." and page.locator(".after").is_visible()

    # What you have begun to write, and the file you have attached to it, are for later.
    page.box.fill("By the way,")
    page.evaluate("attachment = {name:'map.txt', text:'a map'}; showAttached()")
    page.rows.nth(1).dblclick()
    assert relay.began.acquire(timeout=10) and relay.asked()[-1] == "By car" and AS_TEXT in str(relay.calls[-1][1]).replace("\\n", "\n")
    assert page.said.all_inner_texts() == ["Plan my weekend in Portland", "By car"]
    assert page.box.input_value() == "By the way," and page.evaluate("attachment.name") == "map.txt"
    chosen = [[["1", "By train Recommended", "Slower, but you can read"], False, False],
              [["✓", "By car", "You can stop on the way"], False, True], [["3", "Not at all"], False, False]]
    assert state(page) == chosen and page.hint.count() == 0       # at once, not only when the answer comes
    relay.go()
    expect(page.words).to_have_count(2)
    settled(page)
    assert state(page) == chosen and len(relay.calls) == 2
    text = page.evaluate("chatText(chatId).then(x => x.text)")
    assert "1. By train (recommended): Slower, but you can read" in text and "**You:** By car" in text

    page.evaluate("thread = []; chatId = ''; showChats(chatList[0].id)")      # the same when it is opened again
    expect(page.rows).to_have_count(3)
    assert state(page) == chosen


@pytest.mark.parametrize("answer, chosen", [("With my sister, so by car", None), ("1", 0), ("By car", 1)])
def test_an_answer_that_is_typed(page, answer, chosen):
    page.relay.replies = [asks(""), says("Good.")]
    page.box.fill("Plan my weekend in Portland")
    page.box.press("Enter")
    playwright.expect(page.rows).to_have_count(3)
    assert page.locator("#ans0").count() == 0                     # the AI had nothing to say before
    page.box.fill(answer)
    page.box.press("Enter")
    playwright.expect(page.words).to_have_count(2)
    assert [(on, mine) for _, on, mine in state(page)] == [(False, i == chosen) for i in range(3)]
    assert page.relay.asked()[-1] == answer


def test_a_choice_that_got_lost_can_be_made_again(page):
    page.relay.replies = [asks(), (502, {"detail": "try again"}), (502, {"detail": "try again"}), says("Have a good trip.")]
    page.box.fill("Plan my weekend in Portland")
    page.box.press("Enter")
    page.rows.first.focus()
    page.keyboard.press("Enter")
    playwright.expect(page.words).to_have_count(2)
    settled(page)
    assert all(on and not mine for _, on, mine in state(page)) and page.said.count() == 2
    page.rows.first.click()
    playwright.expect(page.words.last).to_have_text("Have a good trip.")
    settled(page)
    assert [(on, mine) for _, on, mine in state(page)] == [(False, True), (False, False), (False, False)]


def test_the_buttons_come_when_the_text_is_written(page):
    page.emulate_media(reduced_motion="no-preference")
    page.relay.replies = [asks("Sunday will be dry. " * 40)]
    page.box.fill("Plan my weekend in Portland")
    page.box.press("Enter")
    page.wait_for_selector("#ans0 .caret")
    assert not page.locator(".pick").is_visible() and not page.locator(".after").is_visible()
    playwright.expect(page.rows.first).to_be_visible()
    assert page.locator("#ans0").inner_text() == ("Sunday will be dry. " * 40).strip() and page.locator(".after").is_visible()
    assert page.locator(".pick > b").count() == 1


def test_in_every_language_and_in_a_small_window(page):
    long = {"question": "W" * 60 + " and " + "word " * 40, "options": [
        {"label": "x" * 80, "note": "https://example.com/" + "a" * 200, "recommended": True}, {"label": "<b>bold</b> & more", "note": "<img src=x>"}]}
    for lang, best, hint in (("en", "Recommended", "Or type your own answer."), ("zh-Hans", "推荐", "也可以直接打字回答。"),
                             ("zh-Hant", "推薦", "也可以直接打字回答。")):
        for width in (1100, 420):
            page.set_viewport_size({"width": width, "height": 800})
            page.evaluate("""([lang, choices]) => { LANG = lang;
                thread = [{q:"Where to?", answer:`**${choices.question}**\\n1. …`, choices, model:"demo", s:1, points:1}]; renderChat(); }""", [lang, long])
            assert page.locator(".pick em").all_inner_texts() == [best] and page.hint.inner_text() == hint
            assert page.rows.nth(1).inner_text().split("\n")[1:] == ["<b>bold</b> & more", "<img src=x>"]
            assert page.evaluate("[...document.querySelectorAll('.answer, .pick button')].every(e => e.scrollWidth <= e.clientWidth + 1)")
