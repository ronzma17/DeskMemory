"""The web button, the card before a page is opened and the sources under an answer, in a real page."""
from types import SimpleNamespace

from deskmemory import __main__ as cli
from deskmemory.addresses import Addresses
from deskmemory.ask import Asker
from server import memory_scope as scope
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401


def test_one_button_says_whether_the_ai_may_go_online(browser, tmp_path, monkeypatch):
    queries = []

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            if contents[-1]["parts"][0].get("functionResponse") or scope.WEB_TOOL not in str(tools):
                return {"role": "model", "parts": [{"text": "Open until 21:30."}]}
            return {"role": "model", "parts": [{"functionCall": {
                "name": scope.WEB_TOOL, "args": {"query": "example <b>hours</b>"}}}]}

        def public_search(query):
            queries.append(query)
            return {"text": "21:30", "sources": [{"title": "Example", "url": "https://www.example.org/a"}]}
        return Asker(store, SimpleNamespace(model="demo", step=step, public_search=public_search, spent=21)), ""

    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        account = {"signed_in": True, "user": "fixture", "plan": "max", "ai": True, "web": {"searches": 10, "pages": 10},
                   "features": ["assistant", "auto_web"]}
        real = api._settings()
        real.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: real)
        monkeypatch.setattr(api, "_me_real", lambda **kw: account)
        # The Online switch of an earlier version was on. It never sends a question to the web only again.
        page.evaluate("setPref('webSearch', true); me.features = ['assistant','auto_web']; me.web = {searches:10, pages:10}; fillModels()")
        sent, ask = [], api.ask
        monkeypatch.setattr(api, "ask", lambda *a, **kw: sent.append((kw["online"], kw["web"])) or ask(*a, **kw))

        def send(text):
            page.fill("#cIn", text)
            page.click("#cSend")

        web = page.locator("#cWeb")
        assert (web.inner_text().strip(), web.get_attribute("aria-pressed")) == ("Web", "true")       # on from the start
        about = web.get_attribute("title")
        assert "looks in your own records" in about and "20 Credits" in about and "Up to 10 searches and 10 pages" in about
        send("When does Example close?")                                   # and nothing to answer before the first question
        links = page.locator(".webTurns a")
        playwright.expect(links).to_have_text("example.org")
        assert links.get_attribute("href") == "https://www.example.org/a" and len(queries) == 1
        assert not page.locator("dialog[open]").count()

        web.click()
        assert web.get_attribute("aria-pressed") == "false" and "what it already knows" in web.get_attribute("title")
        assert page.locator("#webBtn").get_attribute("aria-pressed") == "false" and not page.locator("dialog[open]").count()
        send("And tomorrow?")
        playwright.expect(page.locator("#ans1")).to_contain_text("21:30")
        assert len(queries) == 1 and page.locator(".webTurns").count() == 1

        web.click()
        send("不要联网，周一呢？")                                            # said in the question: off just this once
        playwright.expect(page.locator("#ans2")).to_contain_text("21:30")
        assert len(queries) == 1 and web.get_attribute("aria-pressed") == "true"
        send("And on Sunday?")
        playwright.expect(page.locator("#ans3")).to_contain_text("21:30")
        assert len(queries) == 2
        assert sent == [(False, "auto"), (False, "off"), (False, "off"), (False, "auto")]
        for lang, label in (("zh-Hans", "联网"), ("zh-Hant", "聯網")):
            page.evaluate("l => { LANG = l; paintWebButtons(); }", lang)
            assert web.inner_text().strip() == label and "20 " in web.get_attribute("title")


def test_code_tables_and_copying(browser, tmp_path):
    answer = ("Run **`pip list`** first, *not* later. It's [what's new] in C#.\n\n```python\n# not a heading\n"
              "if a > 3 and x != \"a**b\":\n    print(x)  # [#12]\n```\n\n| Plan | Price |\n|---|---:|\n| A | $1 |\n"
              "| <b>B</b> |\n\n- one\n  - two\n\n2 * 3 * 4 = 24, see [site](https://example.org/a) and [#7]")
    with _desktop(browser, tmp_path) as (page, api):
        page.evaluate("a => { thread = [{q:'q', answer:a, s:1, model:'demo'}]; renderChat(); }", answer)
        shown = page.locator("#ans0")
        code = '# not a heading\nif a > 3 and x != "a**b":\n    print(x)  # [#12]'
        assert shown.locator(".acode pre").evaluate("e => e.textContent") == code
        assert shown.locator("th").all_inner_texts() == ["Plan", "Price"]
        assert shown.locator("td").all_inner_texts() == ["A", "$1", "<b>B</b>", ""]
        assert shown.locator("b code").inner_text() == "pip list" and shown.locator("i").inner_text() == "not"
        assert shown.locator("a").all_inner_texts() == ["#7"] and "[what's new] in C#" in shown.inner_text()
        assert "2 * 3 * 4 = 24, see site (https://example.org/a)" in shown.inner_text()
        page.evaluate("navigator.clipboard.writeText = async text => { window.copied = text; }")
        shown.locator("[data-code]").click()
        assert page.evaluate("copied") == code
        page.click('[data-copy="0"]')
        copied = page.evaluate("copied")
        assert code in copied and "2 * 3 * 4 = 24" in copied and "in C#." in copied
        assert "```" not in copied and "**`" not in copied and "[#7]" not in copied


def test_pages_on_the_card_and_under_the_answer(browser, tmp_path, monkeypatch):
    opened = []

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            if contents[-1]["parts"][0].get("functionResponse") or scope.PAGE_TOOL not in str(tools):
                return {"role": "model", "parts": [{"text": "It starts at nine."}]}
            asked = "".join(p.get("text", "") for p in contents[-1]["parts"])
            return {"role": "model", "parts": [{"functionCall": {"name": scope.PAGE_TOOL, "args": {
                "url": url, "look_for": "<i>start</i> time"}}} for url in asked.split() if url.startswith("http")]}

        def open_page(url, look_for):
            opened.append(url)
            return {"text": "" if "members" in url else "Nine.", "sources": [{"title": "The \"news\"", "url": url}]}
        return Asker(store, SimpleNamespace(model="demo", step=step, open_page=open_page, public_search=None, spent=6)), ""

    monkeypatch.setattr(cli, "make_asker", make_asker)
    # As if both addresses came from the browsing history: those need a yes.
    monkeypatch.setattr(Addresses, "page", lambda self, url: (url, True))
    with _desktop(browser, tmp_path) as (page, api):
        account = {"signed_in": True, "user": "fixture", "plan": "max", "ai": True, "web": {"searches": 10, "pages": 10},
                   "features": ["assistant", "auto_web"]}
        real = api._settings()
        real.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: real)
        monkeypatch.setattr(api, "_me_real", lambda **kw: account)
        page.evaluate("me.features = ['assistant','auto_web']; me.web = {searches:10, pages:10}; fillModels()")

        def send(text):
            page.fill("#cIn", text)
            page.click("#cSend")

        size = page.viewport_size
        page.set_viewport_size({"width": 720, "height": 480})
        send("When? http://www.example.org/a https://members.example.com/b")
        card = page.locator(".webConfirm")
        playwright.expect(card.locator("b")).to_have_text(["http://www.example.org/a", "https://members.example.com/b"])
        assert page.evaluate("""() => { const all = document.querySelector("#chatScroll"), low = x => x.getBoundingClientRect().bottom;
            return all.scrollTop > 0 && low(document.querySelector(".webConfirm [data-yes]")) < low(all) }"""), "the buttons are in view"
        page.set_viewport_size(size)
        assert card.locator("small").all_inner_texts() == ["<i>start</i> time"] * 2 and not opened
        assert page.locator(".waitLabel").inner_text() == "Open these pages?"
        assert card.locator("button").all_inner_texts() == ["Open", "Don’t open"]
        card.locator("[data-yes]").click()
        rows = page.locator(".webTurns")
        playwright.expect(rows.locator("div")).to_have_count(2)
        assert page.locator(".drew button").inner_text().strip() == "Read 1 page"
        assert rows.locator("b").all_inner_texts() == ["Pages it read", "members.example.com"]
        link = rows.locator("a")
        assert link.get_attribute("href") == "http://www.example.org/a" and link.get_attribute("title") == 'The "news"'
        assert "It may need a sign-in" in rows.inner_text() and sorted(opened) == ["http://www.example.org/a", "https://members.example.com/b"]

        said = """web => ["en","zh-Hans","zh-Hant"].map(l => { LANG = l; const r = webTurns({web}); return [r[0], r[2]]; })"""
        search, read = {"query": "q", "sites": [{"title": "t", "url": "https://a.example/1"}]}, {
            "page": "https://a.example/1", "query": "q", "sites": [{"title": "t", "url": "https://a.example/1"}]}
        assert page.evaluate(said, [search, search, read, dict(read, query="more"), dict(read, page="https://b.example")]) == [
            ["Searched the web 2 times, read 2 pages", True], ["联网查了 2 次，看了 2 个网页", True], ["聯網查了 2 次，看了 2 個網頁", True]]
        assert page.evaluate(said, [search] * 4)[1] == ["联网查了 4 次", False]                    # a long list starts closed
        assert page.evaluate(said, [dict(read, sites=[], failed="error")])[1][0] == "没能打开网页"
        assert page.evaluate("webTurns({web:[{page:'https://a.example/1', query:'q', sites:[], declined:true}]})") is None
