"""The first start in the app's own window: the sign-in card. Needs Chromium, like test_phone_ui.py."""
import os
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.fixture
def first_start(browser, tmp_path):
    from deskmemory.web import page_html

    page, errors = browser.new_page(viewport={"width": 460, "height": 720}, reduced_motion="reduce"), []
    page.set_default_timeout(15000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda route: route.fulfill(body=page_html(tmp_path), content_type="text/html; charset=utf-8"))
    # Nobody has signed in here. What the first page doesn't need stays pending.
    page.add_init_script("""
        window.fetch = url => {
            const said = {"/api/lock": {on: false}, "/api/settings": {lang: "en"}, "/api/flag": {value: ""},
                          "/api/me": {signed_in: false, has_token: false}}[url.split("?")[0]];
            return said ? Promise.resolve(Response.json(said)) : new Promise(() => {});
        };""")

    def open_page(script=""):
        if script:
            page.add_init_script(script)
        page.goto("http://localhost:8412/?t=fixture")
        return page

    yield open_page
    assert not errors and not page.get_by_text("Something went wrong").count()
    page.close()


def test_the_card_waits_for_the_functions_of_the_window(first_start):
    """pywebview's script comes in two parts: the empty api, then its functions."""
    page = first_start("window.pywebview = {api: {}};")
    page.wait_for_function("document.body.classList.contains('fading')")
    assert not page.query_selector("#lgSkip")
    page.evaluate("""() => {
        window.modes = [];
        pywebview.api.set_mode = async mode => { modes.push(mode); };
        window.dispatchEvent(new CustomEvent("pywebviewready"));
    }""")
    page.wait_for_selector("#lgSkip")
    assert page.evaluate("modes") == ["login"]


def test_the_card_comes_anyway(first_start):
    page = first_start("window.pywebview = {api: {}};")     # its functions never come
    page.wait_for_selector("#lgSkip")


def test_the_card_in_a_web_browser(first_start):
    first_start().wait_for_selector("#lgSkip")
