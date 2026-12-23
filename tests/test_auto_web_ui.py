"""The web search choice, the ask-first card and the sources under an answer, in a real page."""
from types import SimpleNamespace

from deskmemory import __main__ as cli
from deskmemory.ask import Asker
from server import memory_scope as scope
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401


def test_choice_confirmation_and_sources(browser, tmp_path, monkeypatch):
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
        account = {"signed_in": True, "user": "fixture", "plan": "pro", "ai": True,
                   "features": ["assistant", "auto_web"]}
        real = api._settings()
        real.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: real)
        monkeypatch.setattr(api, "_me_real", lambda **kw: account)
        page.evaluate("me.features = ['assistant','auto_web']; fillModels()")

        def send(text):
            page.fill("#cIn", text)
            page.click("#cSend")

        # Explained once, before the first question leaves the page.
        send("When does Example close?")
        page.locator(".webMode").wait_for()
        assert not page.locator("#chatScroll .me").count()
        page.locator(".webMode input[value=ask]").check()
        page.click(".webMode [data-yes]")
        card = page.locator(".webConfirm")
        playwright.expect(card.locator("b")).to_have_text("example <b>hours</b>")
        assert not queries
        card.locator("[data-yes]").click()
        links = page.locator(".webTurns a")
        playwright.expect(links).to_have_text("example.org")
        assert links.get_attribute("href") == "https://www.example.org/a" and len(queries) == 1
        assert page.locator("#cWeb").inner_text().strip() == "Web: Ask first"

        send("And tomorrow?")
        card.locator("[data-no]").click()
        playwright.expect(page.locator("#ans1")).to_contain_text("21:30")
        assert len(queries) == 1 and page.locator(".webTurns").count() == 1

        page.click("#cWeb")
        page.locator(".webMode input[value=auto]").check()
        page.click(".webMode [data-yes]")
        send("And on Sunday?")
        playwright.expect(page.locator("#ans2")).to_contain_text("21:30")
        assert len(queries) == 2
        send("不要联网，周一呢？")
        playwright.expect(page.locator("#ans3")).to_contain_text("21:30")
        assert len(queries) == 2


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
