"""Both Online buttons share a mode. Only submitting a question sends it."""
import json
import re

import pytest

from deskmemory.web import page_html
from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import api  # noqa: F401


@pytest.fixture
def open_composers(browser, api):
    page = browser.new_page(viewport={"width": 980, "height": 720}, reduced_motion="reduce")
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.expose_function("readPrefs", lambda: api.flag("prefs"))
    page.expose_function("writePrefs", api.set_flag)
    page.route("**/*", lambda route: route.fulfill(
        body=page_html(api.data_dir), content_type="text/html; charset=utf-8"))
    page.add_init_script("""
        window.sent = [];
        window.playerLookups = 0;
        window.fetch = async (url, opts) => {
            if (url === "/api/flag?name=prefs") return Response.json(await readPrefs());
            if (url === "/api/flag" && JSON.parse(opts.body).name === "prefs") {
                const result = await writePrefs(JSON.parse(opts.body));
                window.saved = JSON.parse(result.value);
                return Response.json(result);
            }
            if (url === "/api/chats") return Response.json({chats:[]});
            if (url === "/api/recent-players") {
                ++playerLookups;
                return Response.json({players:["Example#NA1"]});
            }
            if (url === "/api/ask") {
                const question = JSON.parse(opts.body);
                sent.push(question);
                if (window.holdAsk) await new Promise(resolve=>{ window.finishAsk=resolve; });
                return Response.json({answer:"Test",online:question.online});
            }
            return new Promise(()=>{});
        };
    """)

    def launch():
        page.goto("http://localhost:8410/?t=fixture")
        page.evaluate("""async () => {
            me = {user:"fixture", signed_in:true, ai:true, plan:"pro", points_limit:1000};
            settings.ai_enabled=false;
            LANG="zh-Hans"; applyLang();
            await loadPrefs();
            document.body.classList.remove("boot");
            setPage("chats"); newChat(); renderChat();
        }""")
        assert page.locator("#webBtn").is_hidden()
        page.click("#mAsk")
        return page

    yield launch
    page.close()
    assert not errors


@pytest.mark.parametrize(("lang", "screenshots", "training"), [
    ("en", "No screenshots", "never used to train AI"),
    ("zh-Hans", "没有截图", "不会用来训练 AI"),
    ("zh-Hant", "沒有截圖", "不會用來訓練 AI"),
])
def test_both_boxes_say_what_a_question_sends(open_composers, lang, screenshots, training):
    page = open_composers()
    page.evaluate("lang => { LANG = lang; applyLang(); }", lang)
    for box in ("#tools .askSharing", "#cForm .askSharing"):
        hint = page.locator(box)
        for words in ("Claude", "Gemini", screenshots, training):
            playwright.expect(hint).to_contain_text(words)
    # With your own Google key Claude is not involved, and Google may train on what a free key sends.
    page.evaluate("() => { me = {...me, own_key:true}; fillModels(); }")
    for box in ("#tools .askSharing", "#cForm .askSharing"):
        hint = page.locator(box)
        for words in ("Gemini", screenshots):
            playwright.expect(hint).to_contain_text(words)
        for words in ("Claude", training):
            playwright.expect(hint).not_to_contain_text(words)


@pytest.mark.parametrize(("field", "tools"), [("#q", "#tools"), ("#cIn", "#cForm")])
def test_online_validation_stays_in_the_composer(open_composers, field, tools):
    page = open_composers()
    page.click("#webBtn")
    oversized = "x" * 1201
    page.fill(field, oversized)
    page.press(field, "Enter")
    hint = page.locator(tools + " .askSharing")
    playwright.expect(hint).to_contain_text(re.compile(r"1,?200"))
    playwright.expect(hint).to_be_in_viewport(ratio=0.95)
    playwright.expect(page.locator(field)).to_be_editable()
    assert page.input_value(field) == oversized
    vague = "上把这个人的段位"
    page.fill(field, vague)
    page.press(field, "Enter")
    playwright.expect(hint.locator("[data-find]")).to_be_visible()
    playwright.expect(hint.locator("[data-find]")).to_be_in_viewport(ratio=0.95)
    assert page.input_value(field) == vague
    assert not page.locator("dialog[open], .webQuery").count()
    assert page.evaluate("playerLookups") == 0  # No automatic local lookup.
    assert page.evaluate("sent") == []
    hint.locator("[data-find]").click()
    hint.locator("[data-ids]").get_by_role("button", name="Example#NA1").click()
    assert page.input_value(field) == vague + " Example#NA1"
    assert page.evaluate("sent") == []
    page.fill(field, "x" * 1200)
    page.press(field, "Enter")
    page.wait_for_function("sent.length === 1 && !asking[chatId]")
    assert page.evaluate("sent[0].online && sent[0].q") == "x" * 1200


def test_quick_search_hands_web_requests_to_an_editable_ask_draft(open_composers):
    page = open_composers()
    page.click("#mSearch")
    page.evaluate('mini.resume(); mini.mode("mini")')
    page.fill("#miniQuery", "Today’s headlines")
    page.press("#miniQuery", "Control+Enter")
    playwright.expect(page.locator("#webBtn")).to_be_visible()
    playwright.expect(page.locator("#q")).to_be_focused()
    assert page.input_value("#q") == "Today’s headlines"
    assert not page.locator("dialog[open], .webQuery").count()
    assert page.evaluate("sent") == []
    page.fill("#q", "Today’s sports headlines")
    page.click("#webBtn")
    page.press("#q", "Enter")
    page.wait_for_function("sent.length === 1 && !asking[chatId]")
    assert page.evaluate("sent[0].online && sent[0].q") == "Today’s sports headlines"


def test_online_buttons_share_the_setting_and_send_typed_text(open_composers, api):
    page = open_composers()

    def selected(enabled):
        controls = page.locator("#f #webBtn, #cForm .crow #cWeb")
        assert controls.count() == 2
        for button in controls.all():
            assert button.is_visible() and button.inner_text().strip() == "Online"
            assert button.get_attribute("aria-pressed") == str(enabled).lower()
            assert button.locator("svg:not(.webRim)").count() == 1  # globe
            assert button.evaluate("b => getComputedStyle(b,'::after').content") == "none"
            rim = button.locator(".webRim rect")
            assert rim.evaluate("r => getComputedStyle(r).strokeDasharray") == (
                "4px, 0px" if enabled else "2px, 2px")
            assert rim.evaluate("r => getComputedStyle(r).transitionDuration") == "0s"

    selected(False)
    page.fill("#q", "Today's prices")
    page.fill("#cIn", "A separate draft")
    page.click("#webBtn")
    selected(True)
    assert page.input_value("#q") == "Today's prices"
    assert page.input_value("#cIn") == "A separate draft"
    assert not page.locator(".webQuery").count()
    assert page.evaluate("sent") == []
    page.evaluate('attachment = {name:"draft.txt", text:"private attachment"}')
    page.press("#q", "Enter")
    page.wait_for_function("sent.length === 1 && !asking[chatId]")
    top, = page.evaluate("sent")
    assert top["online"] is True and top["q"] == "Today's prices" and "attach" not in top
    assert not page.locator("dialog[open], .webQuery").count()
    page.wait_for_function("window.saved?.webSearch === true")
    # Reopen without WebView's transient localStorage. The encrypted DB must suffice.
    assert json.loads(api.flag("prefs")["value"])["webSearch"] is True
    page.evaluate("localStorage.clear()")
    page = open_composers()
    selected(True)
    page.evaluate('attachment = {name:"draft.txt", text:"private attachment"}; window.holdAsk=true')
    page.fill("#cIn", "Exact chat text")
    page.click("#cSend")
    page.wait_for_function("!!window.finishAsk")
    # Re-submit the same text while the first response is still in flight.
    page.fill("#cIn", "Exact chat text")
    page.press("#cIn", "Enter")
    assert page.evaluate("sent.length") == 1
    assert not page.locator("dialog[open], .webQuery").count()
    page.evaluate('window.holdAsk=false; window.finishAsk()')
    page.wait_for_function("!asking[chatId]")
    query, = page.evaluate("sent")
    assert query["online"] is True and query["q"] == "Exact chat text" and "attach" not in query
    selected(True)
    page.fill("#cIn", "another question")
    page.press("#cIn", "Enter")
    page.wait_for_function("sent.length === 2 && !asking[chatId]")
    assert page.evaluate("sent[1].online && sent[1].q") == "another question"
    assert page.evaluate("sent.every(message => !('attach' in message))")
    assert not page.locator("dialog[open], .webQuery").count()
    page.click("#cWeb")
    selected(False)
    page.fill("#q", "今日新闻")
    page.press("#q", "Enter")
    page.wait_for_function("sent.length === 3 && window.saved?.webSearch === false")
    assert page.evaluate("sent[2].online") is False
    page.wait_for_function("!asking[chatId]")
    page.fill("#cIn", "Today's headlines")
    page.press("#cIn", "Enter")
    page.wait_for_function("sent.length === 4 && !asking[chatId]")
    assert page.evaluate("sent[3].online") is False
    assert page.evaluate("sent.every(message => message.interactive === true)")
    assert page.evaluate("settings.ai_enabled") is False
    assert not page.locator(".webQuery").count()
    page.emulate_media(reduced_motion="no-preference")
    for rim in page.locator(".webToggle .webRim rect").all():
        assert "stroke-dasharray" in rim.evaluate("r => getComputedStyle(r).transitionProperty")
        assert rim.evaluate("r => getComputedStyle(r).transitionDuration") != "0s"


def test_chat_scrolls_titles_and_messages_without_moving_composer(open_composers):
    page = open_composers()
    page.evaluate("""() => {
        document.body.classList.add("framed");
        renderAccount();
        chatList = Array.from({length:32}, (_, i) => ({
            id:i ? "chat-"+i : chatId, title:i+" "+ "Long conversation title ".repeat(5), updated:1800000000-i
        }));
        thread = Array.from({length:20}, (_, i) => ({
            q:"Question "+i, answer:"A detailed reply with several lines of text. ".repeat(12)
        }));
        renderChat();
    }""")
    page.click("#webBtn")
    page.fill("#cIn", "A multiline draft.\n" * 12)
    for width, height, font, mode in [
        (1280, 760, "m", "ask"), (680, 720, "m", "ask"),
        (500, 720, "m", "ask"), (680, 720, "m", "search"),
        (420, 520, "xl", "ask"), (1120, 760, "xl", "ask"),
    ]:
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("""async ([font, mode]) => {
            document.documentElement.dataset.font = font;
            setMode(mode);
            await Promise.all($("tools").getAnimations().map(a=>a.finished));
            await document.fonts.ready;
            await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        }""", [font, mode])
        layout = page.evaluate("""() => {
            const list = document.querySelector(".chis"), chat = $("chatScroll"), form = $("cForm");
            const bottom = () => form.getBoundingClientRect().bottom;
            const before = bottom();
            list.scrollTop = chat.scrollTop = 0;
            list.scrollTop = list.scrollHeight;
            const titleOffset = list.scrollTop;
            const onlyList = titleOffset > 0 && !chat.scrollTop && before === bottom();
            chat.scrollTop = chat.scrollHeight;
            return {
                outer:document.body.scrollHeight - document.body.clientHeight,
                moved:document.body.scrollTop,
                gap:innerHeight - bottom(),
                separate:onlyList && chat.scrollTop > 0 && list.scrollTop === titleOffset && before === bottom(),
                overlap:chat.getBoundingClientRect().bottom - form.getBoundingClientRect().top,
                scrollable:[list, chat].every(el=>el.clientHeight > 0 && /auto|scroll/.test(getComputedStyle(el).overflowY))
            };
        }""")
        case = (width, height, font, mode, layout)
        assert layout["outer"] <= 2 and layout["moved"] == 0, case
        assert layout["scrollable"] and layout["separate"], case
        assert layout["overlap"] <= 1 and -1 <= layout["gap"] < 60, case
        assert page.locator("#pgBar").is_hidden(), case
        for selector in (".chis", "#chatScroll", "#cForm", "#cIn", "#cSend", ".composerFoot", "#cForm .askSharing"):
            playwright.expect(page.locator(selector)).to_be_in_viewport(ratio=0.99, timeout=1000)
    # Refreshing the displayed answer must not reset the independent list position.
    before = page.locator(".chis").evaluate("el => {el.scrollTop = 156; return el.scrollTop}")
    assert before > 0
    page.evaluate("renderChat()")
    assert page.locator(".chis").evaluate("el => el.scrollTop") == pytest.approx(before, abs=1)
