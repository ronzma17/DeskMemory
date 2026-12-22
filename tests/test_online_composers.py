"""The two Online buttons share a mode, never approval for a public query."""
import json
import re

from deskmemory.web import page_html
from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import api  # noqa: F401


def test_online_buttons_share_the_setting_and_still_require_review(browser, api):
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
        window.fetch = async (url, opts) => {
            if (url === "/api/flag?name=prefs") return Response.json(await readPrefs());
            if (url === "/api/flag" && JSON.parse(opts.body).name === "prefs") {
                const result = await writePrefs(JSON.parse(opts.body));
                window.saved = JSON.parse(result.value);
                return Response.json(result);
            }
            if (url === "/api/chats") return Response.json({chats:[]});
            if (url === "/api/ask") {
                sent.push(JSON.parse(opts.body));
                return Response.json({answer:"Test",online:sent.at(-1).online});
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

    try:
        launch()
        selected(False)
        page.fill("#q", "Today's prices")
        page.fill("#cIn", "A separate draft")
        page.click("#webBtn")
        selected(True)
        assert page.input_value("#q") == "Today's prices"
        assert page.input_value("#cIn") == "A separate draft"
        assert not page.locator(".webQuery").count()
        assert page.evaluate("sent") == []
        page.press("#q", "Enter")
        page.locator(".webQuery").wait_for()
        assert page.input_value(".webQuery textarea") == "Today's prices"
        assert {"20", "40"} <= set(re.findall(r"\d+", page.inner_text(".webQuery")))
        page.click(".webQuery [data-no]")
        assert page.evaluate("sent") == []
        page.wait_for_function("window.saved?.webSearch === true")
        # Reopen without WebView's transient localStorage. The encrypted DB must suffice.
        assert json.loads(api.flag("prefs")["value"])["webSearch"] is True
        page.evaluate("localStorage.clear()")
        launch()
        selected(True)
        page.evaluate('attachment = {name:"draft.txt", text:"private attachment"}')
        page.fill("#cIn", "unreviewed words")
        page.click("#cSend")
        page.fill(".webQuery textarea", "approved words")
        page.click(".webQuery [data-yes]")
        page.wait_for_function("sent.length === 1 && !asking[chatId]")
        query = page.evaluate("sent[0]")
        assert query["online"] is True and query["q"] == "approved words" and "attach" not in query
        selected(True)
        page.fill("#cIn", "another question")
        page.press("#cIn", "Enter")
        page.locator(".webQuery").wait_for()
        page.click(".webQuery [data-no]")
        assert page.evaluate("sent.length") == 1
        page.click("#cWeb")
        selected(False)
        page.fill("#q", "今日新闻")
        page.press("#q", "Enter")
        page.wait_for_function("sent.length === 2 && window.saved?.webSearch === false")
        assert page.evaluate("sent[1].online") is False
        assert page.evaluate("sent.every(message => message.interactive === true)")
        assert page.evaluate("settings.ai_enabled") is False
        assert not page.locator(".webQuery").count()
        page.emulate_media(reduced_motion="no-preference")
        for rim in page.locator(".webToggle .webRim rect").all():
            assert "stroke-dasharray" in rim.evaluate("r => getComputedStyle(r).transitionProperty")
            assert rim.evaluate("r => getComputedStyle(r).transitionDuration") != "0s"
        assert not errors
    finally:
        page.close()
