"""Exercise the built site in Chromium with local files only."""
import os
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tools import build_site, export_changelog

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser_site(tmp_path_factory):
    site = tmp_path_factory.mktemp("offline") / "site"
    shutil.copytree(Path(__file__).parents[1] / "site", site)
    export_changelog.export(site)
    build_site.build(site)
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        browser = pw.chromium.launch(executable_path=executable)
        yield browser, site
        browser.close()


@pytest.fixture
def open_site(browser_site):
    browser, site = browser_site
    errors = []
    pages = []

    def local_response(route):
        url = urlsplit(route.request.url)
        if url.hostname != "preview.invalid":
            return route.abort()
        path = site / url.path.lstrip("/")
        if path.is_dir():
            path /= "index.html"
        route.fulfill(path=path)

    def new_page(width, locale):
        page = browser.new_page(viewport={"width": width, "height": 780}, locale=locale, reduced_motion="reduce")
        pages.append(page)
        page.set_default_timeout(15000)          # GitHub's Windows machines are slow at times
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", local_response)
        return page

    yield new_page
    for page in pages:
        page.close()
    assert not errors


def _switch(page, lang, *, guide=False):
    assert page.locator("html").get_attribute("lang") == build_site.PAGES[lang][1]
    assert page.locator("#langs :is(select, button, a)").count() == 1
    switch = page.locator("#langs a" if guide else "#langs button")
    assert switch.inner_text().strip() == ("中文" if lang == "en" else "English")
    assert "image/svg+xml" in switch.evaluate("el => getComputedStyle(el, '::before').backgroundImage")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Playwright's click scrolls into view. Check the actual position and hit
    # target first so a header which scrolls offscreen cannot pass this test.
    assert switch.evaluate("""el => {
        const header = el.closest('header').getBoundingClientRect();
        const r = el.getBoundingClientRect();
        return scrollY > 0 && Math.abs(header.top) < 1 && r.top >= 0 &&
          el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
    }""")
    return switch


def _uncovered(page, selector):
    page.wait_for_function("""selector => {
        const target = document.querySelector(selector)?.getBoundingClientRect();
        const header = document.querySelector("header").getBoundingClientRect();
        return target && target.top >= header.bottom - 1 && target.top < innerHeight;
    }""", arg=selector)


@pytest.mark.parametrize("width", (390, 1280))
@pytest.mark.parametrize("locale,home", [("en-US", "/"), ("zh-CN", "/zh/")])
def test_header_tracks_scrolling_without_rewriting_the_anchor(open_site, width, locale, home):
    page = open_site(width, locale)
    url = f"https://preview.invalid{home}?ref=preview"
    current = page.locator('header [aria-current="location"]')

    def check_current(target):
        playwright.expect(current).to_have_attribute("href", target)
        assert current.count() == 1

    page.goto(url)
    check_current("#demo")
    page.click('header a[href="#download"]')
    page.wait_for_url(url + "#download")
    check_current("#download")

    # Manual scrolling must take precedence over the last clicked link.
    for target in ("#privacy", "#pricing", "#faq", "#pricing", "#privacy", "#download"):
        page.locator(target).evaluate("el => el.scrollIntoView()")
        check_current(target)
        assert page.url == url + "#download"
    page.evaluate("window.scrollTo(0, 0)")
    check_current("#demo")
    assert page.url == url + "#download"


@pytest.mark.parametrize("width,locale,initial", [(360, "zh-TW", "zhs"), (1280, "en-US", "en"), (390, "zh-CN", "zhs")])
def test_switching_home_pricing_and_documents(open_site, width, locale, initial):
    page = open_site(width, locale)
    page.goto("https://preview.invalid/?ref=preview#pricing")
    other = "zhs" if initial == "en" else "en"
    for lang in (initial, other):
        home = build_site.PAGES[lang][0]
        page.wait_for_url(f"https://preview.invalid{home}?ref=preview#pricing")
        page.wait_for_selector("#planPicker .plan.pro")
        _uncovered(page, "#pricing")
        _switch(page, lang)
        assert page.locator("header nav a[data-t=navGuides]").get_attribute("href").endswith(home + "guides/")
        assert not page.locator("section.online").count()
        assert "$8.99" in page.inner_text(".pro .pprice")
        page.click("[data-cycle=year]")
        assert "$179.88" in page.inner_text(".pro .dp-note")
        if lang == initial:
            _switch(page, lang).click()

    page.click("footer a[data-t=terms]")
    for lang in (other, initial):
        page.locator("#doc").wait_for()
        assert "35" in page.inner_text("#doc")
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        switch = _switch(page, lang)
        if lang == other:
            switch.click()
    page.click("footer a[href*='privacy.html']")
    assert page.locator("html").get_attribute("lang") == build_site.PAGES[initial][1]
    assert "Gemini" in page.inner_text("#doc")

    # Removing the homepage promotion must not break existing pricing links.
    page.goto("https://preview.invalid" + build_site.PAGES[initial][0] + "#online-cost")
    assert "40" in page.inner_text("details.faq[open]")
    _uncovered(page, "#online-cost")
    _switch(page, initial)


@pytest.mark.parametrize("width", (360, 1280))
def test_old_preference_direct_link_and_guide_switch(open_site, width):
    page = open_site(width, "en-US")
    page.goto("https://preview.invalid/404.html")
    page.evaluate("localStorage.setItem('deskmemory-lang', 'zht')")
    page.goto("https://preview.invalid/#download")
    page.wait_for_url("https://preview.invalid/zh/#download")
    _uncovered(page, "#download")
    _switch(page, "zhs")

    page.goto("https://preview.invalid/zh-hant/#faq")
    _uncovered(page, "#faq")
    _switch(page, "zht").click()
    page.wait_for_url("https://preview.invalid/#faq")
    _uncovered(page, "#faq")
    _switch(page, "en")

    slug = next(iter(build_site.GUIDES))
    page.goto("https://preview.invalid" + build_site.guide_path("en", slug))
    for lang in ("en", "zhs"):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        switch = _switch(page, lang, guide=True)
        if lang == "en":
            switch.click()
            page.wait_for_url("https://preview.invalid" + build_site.guide_path("zhs", slug))
