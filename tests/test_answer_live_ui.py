"""An answer on the page while the AI writes it. In a real page, with a stand-in for the server (test_live.py)."""
import re

import pytest

from deskmemory import live
from test_live import WRITES, Following, looks, says
from test_live_ui import LONG, chat, order, send, settled  # noqa: F401
from test_phone_ui import browser, playwright  # noqa: F401

NOON = "Lunch was at **noon**, in the small place on the corner that Dana likes. They have two kinds of soup, and `bread` for free."
SEEN = "Lunch was at noon, in the small place on the corner that Dana likes. They have two kinds of soup, and bread for free."
MORE = " On Saturdays there is a line, so come early."


@pytest.fixture
def writer(chat):  # noqa: F811
    """The server says how far the AI is, as far as the test has given it."""
    chat.relay.me["features"].append("live")
    chat.live, chat.wait, chat.label = (chat.locator("#chatScroll " + name) for name in (".live", ".chatWait", ".waitLabel"))
    return chat


def test_the_words_take_the_place_of_the_bubble(writer):
    relay, expect = writer.relay, playwright.expect
    first, second = relay.replies = [Following({"title": "Looking for Monday"}), Following()]
    send(writer, "When was lunch?")
    expect(writer.label).to_have_text("Looking for Monday")         # what it is thinking about
    first.tell({"title": "<b>Tuesday"})
    expect(writer.label).to_have_text("<b>Tuesday")
    first.end(looks(query="lunch"))
    assert relay.began.acquire(timeout=10)
    expect(writer.label).to_have_text("Reviewing results")
    second.tell(WRITES, {"text": NOON[:30]})
    expect(writer.label).to_have_text("Writing the answer")         # it may only be saying what it looks up next
    writer.wait_for_timeout(600)
    assert not writer.live.count()
    second.tell({"text": NOON[30:] + " [#100] **On Sat"})
    expect(writer.live).to_have_text(SEEN + " [#100] On Sat")
    expect(writer.wait).to_be_hidden()
    assert writer.live.locator("b").all_inner_texts() == ["noon", "On Sat"] and writer.live.locator("a").get_attribute("data-id") == "100"
    second.end(says(NOON + " [#100] **On Saturdays** there is a line."))
    expect(writer.words).to_have_text([SEEN + " [#100] On Saturdays there is a line."])
    settled(writer)
    assert not writer.live.count()
    expect(writer.get_by_role("button", name="Took 1 step", exact=True)).to_be_visible()


def test_a_line_in_bold_may_be_a_title(writer):
    expect = playwright.expect
    answer, = writer.relay.replies = [Following(WRITES, {"text": NOON + "\n\n**Where"})]
    send(writer, "When was lunch?")
    expect(writer.live).to_have_text(SEEN)
    answer.tell({"text": " it was**"})
    writer.wait_for_timeout(700)
    assert writer.live.inner_text().strip() == SEEN
    answer.tell({"text": "\nOn the"})
    expect(writer.live.locator(".ah")).to_have_text("Where it was")
    answer.end(says(NOON + "\n\n**Where it was**\nOn the corner."))
    expect(writer.words.locator(".ah")).to_have_text("Where it was")
    settled(writer)


def test_words_before_a_lookup_are_not_the_answer(writer):
    relay, expect = writer.relay, playwright.expect
    first, second = relay.replies = [Following(WRITES, {"text": NOON}), Following()]
    send(writer, "When was lunch?")
    expect(writer.live).to_be_visible()
    first.end(looks(query="lunch"))
    assert relay.began.acquire(timeout=10)
    expect(writer.live).to_have_count(0)
    expect(writer.wait).to_be_visible()
    expect(writer.locator("#chatScroll .steps li")).to_have_text(["Searched screen history “lunch” 1 found"])
    second.tell(WRITES, {"text": NOON})
    expect(writer.live).to_have_text(SEEN)
    second.end(says(NOON))
    expect(writer.words).to_have_text([SEEN])
    settled(writer)


@pytest.mark.parametrize("lang, thinking, writing", [("zh-Hans", "正在思考", "正在写回答"), ("zh-Hant", "正在思考", "正在寫回答")])
def test_a_title_in_another_language_is_left_out(writer, lang, thinking, writing):
    expect = playwright.expect
    writer.evaluate("l => { LANG = l; renderChat(); }", lang)
    answer, = writer.relay.replies = [Following({"title": "Looking for Monday"})]
    send(writer, "午饭是几点？")
    writer.wait_for_timeout(1200)
    assert writer.label.inner_text() == thinking
    answer.tell({"title": "看看星期一"})
    expect(writer.label).to_have_text("看看星期一")
    answer.tell(WRITES)
    expect(writer.label).to_have_text(writing)
    text = "午饭是**中午十二点**，在街角那家小店，Dana 很喜欢。汤有两种，面包免费。周六人多，要早点去。"
    answer.tell({"text": text})                                     # fewer characters than in English say as much
    expect(writer.live).to_have_text(text.replace("*", ""))
    answer.end(says(text))
    expect(writer.wait).to_have_count(0)


def test_the_view_is_yours_once_you_scroll(writer):
    expect = playwright.expect
    writer.set_viewport_size({"width": 700, "height": 520})
    writer.evaluate("""() => { thread = [...Array(6)].map((_, i) => ({q:"question " + i, answer:"A few words. ".repeat(60), model:"demo", s:5, points:1}));
                               renderChat(); }""")
    answer, = writer.relay.replies = [Following(WRITES, {"text": LONG[:200]})]
    send(writer, "When was lunch?")
    expect(writer.live).to_be_visible()
    place = writer.locator("#chatScroll")
    sees = "sc => [Math.round(sc.scrollTop), sc.scrollHeight - sc.scrollTop - sc.clientHeight < 2]"
    assert place.evaluate(sees)[1]                                  # at first the end is in view
    said = LONG
    answer.tell({"text": LONG[200:]})
    expect(writer.live).to_have_text(said.strip())
    assert abs(writer.said.last.bounding_box()["y"] - place.bounding_box()["y"] - 8) < 2 and not place.evaluate(sees)[1]      # then the question stays

    def goes_on():
        nonlocal said
        said += LONG
        answer.tell({"text": LONG})
        expect(writer.live).to_have_text(said.strip())
        return place.evaluate(sees)
    place.evaluate("sc => { sc.scrollTop = 40; }")
    assert goes_on() == [40, False]
    place.evaluate("sc => { sc.scrollTop = 1e6; }")
    assert goes_on()[1]
    place.evaluate("sc => { sc.scrollTop -= 200; }")
    top = place.evaluate(sees)[0]
    answer.end(says(said))
    expect(writer.words).to_have_count(7)
    settled(writer)
    assert place.evaluate(sees) == [top, False]


def test_another_page_and_back(writer):
    expect = playwright.expect
    answer, = writer.relay.replies = [Following(WRITES, {"text": NOON})]
    send(writer, "When was lunch?")
    expect(writer.live).to_have_text(SEEN)
    writer.evaluate("setPage('notes')")
    answer.tell({"text": MORE})
    writer.click("#nChats")
    expect(writer.live).to_have_text(SEEN + MORE)
    writer.evaluate("cid => { delete asking[cid]; thread = []; chatId = ''; $('main').innerHTML = ''; return showChats(cid); }",      # a reload
                    writer.evaluate("chatId"))
    expect(writer.live).to_have_text(SEEN + MORE)
    assert order(writer) == ["me", "bot"]
    answer.end(says(NOON + MORE))
    expect(writer.words).to_have_text([SEEN + MORE])
    settled(writer)


def test_the_words_stop_with_the_button(writer, monkeypatch):
    monkeypatch.setattr(live, "PATIENCE", 1.5)
    writer.relay.knows = False                                      # the server is slow, and says nothing about the cost
    answer, = writer.relay.replies = [Following(WRITES, {"text": NOON})]
    send(writer, "When was lunch?")
    expect = playwright.expect
    expect(writer.live).to_have_text(SEEN)
    writer.button.click()
    answer.tell({"text": MORE})
    writer.wait_for_timeout(700)
    assert writer.live.inner_text() == SEEN
    settled(writer)
    assert writer.words.inner_text().startswith(SEEN)               # what you have seen stays
    assert re.match(r"Stopped · [\d.]+ s", writer.locator("#chatScroll .meta").inner_text())
    answer.end()


TEXT = """**Corner Kitchen**, Dana wrote on Monday [#100, #7].

**Tables**
- **Saturday 11:30**: free
- Saturday `17:00`: free, *but call them*
* Parking: 3*4=12 places

## How to reach them
| Name | Phone |
|:---|---:|
| Corner Kitchen | `555-0134` |
| **小院** | 555-0135 |

---
1. Call first, see [the page](https://one.example.com/a?x=1) and https://two.example.com/menu
2. 说「四位」，**周六早一点**去

```python
def book(time):   # | not a table |
    return `x` ** 2
```
Then **all of you** are *done*."""


def test_nothing_that_is_there_goes_away(writer):
    """The words come evenly, and the finished answer goes on from there."""
    writer.emulate_media(reduced_motion="no-preference")
    writer.evaluate("""() => {
        window.seen = [];
        const look = () => {
            const answer = [...document.querySelectorAll("#chatScroll .answer")].at(-1), copy = answer?.cloneNode(true);
            copy?.querySelectorAll(".caret").forEach(c => c.remove());
            const now = [(copy?.textContent || "").replace(/\\s+/g, ""), [...(copy?.childNodes || [])].slice(0, -1).map(x => x.outerHTML || x.data.trim())];
            if (now[0] && now[0] !== seen.at(-1)?.[0]) seen.push(now);
            requestAnimationFrame(look);
        };
        look(); }""")
    answer, = writer.relay.replies = [Following(WRITES)]
    send(writer, "When was lunch?")
    for at in range(0, len(TEXT) - 60, 23):
        answer.tell({"text": TEXT[at:at + 23]})
        writer.wait_for_timeout(70)
    answer.end(says(TEXT))
    settled(writer)
    playwright.expect(writer.locator("#chatScroll .after")).to_be_visible()
    seen = writer.evaluate("seen")
    whole, pieces = seen[-1]
    assert whole.startswith("CornerKitchen,") and whole.endswith("Thenallofyouaredone.") and len(seen) > 20
    for (before, _), (after, drawn) in zip(seen, seen[1:]):
        assert after.startswith(before), (before[-30:], after[-30:])
        assert drawn == pieces[:len(drawn)], (after[-30:], drawn)       # only the last piece grows


def test_wherever_it_is_cut_it_looks_like_the_whole(writer):
    odd, same = writer.evaluate("""text => {
        const el = document.createElement("div"), whole = drawnAnswer({answer:text}), all = whole.textContent, odd = [];
        for (let n = 0; n < all.length; n++) {
            redraw(el, upTo(whole, n));
            const shown = el.textContent;
            if (!all.startsWith(shown) || shown.length < n && all.slice(shown.length, n).trim() || shown.length > n + 40) odd.push([n, shown.slice(-30)]);
            if (/[a-z]$/.test(shown) && /^[a-z]/.test(all.slice(shown.length)) && !shown.endsWith("Copy")) odd.push([n, "half a word", shown.slice(-30)]);
            if ([...el.querySelectorAll("*:not(.caret, .arule)")].some(x => !x.textContent)) odd.push([n, "nothing in it"]);
            [...el.childNodes].slice(0, -2).forEach((x, i) => { if (!x.isEqualNode(whole.childNodes[i])) odd.push([n, i, x.textContent]); });
        }
        redraw(el, whole);
        return [odd, el.innerHTML === drawnAnswer({answer:text}).innerHTML];
    }""", TEXT)
    assert odd == [] and same
