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


@pytest.mark.parametrize("width,locale,initial", [(360, "zh-TW", "zht"), (1280, "en-US", "en"), (390, "zh-CN", "zhs")])
def test_switching_home_pricing_and_documents(browser_site, width, locale, initial):
    browser, site = browser_site
    context = browser.new_context(viewport={"width": width, "height": 900}, locale=locale, reduced_motion="reduce")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def local_response(route):
        url = urlsplit(route.request.url)
        if url.hostname != "preview.invalid":
            return route.abort()
        path = site / url.path.lstrip("/")
        if path.is_dir():
            path /= "index.html"
        route.fulfill(path=path)

    page.route("**/*", local_response)
    page.goto("https://preview.invalid/?ref=preview#pricing")
    page.wait_for_selector("#planPicker .plan.max")
    assert page.input_value("#langs select") == initial
    for lang, (home, code, *_) in build_site.PAGES.items():
        if page.input_value("#langs select") != lang:
            page.select_option("#langs select", lang)
        page.wait_for_url(f"https://preview.invalid{home}?ref=preview#pricing")
        page.wait_for_selector("#planPicker .plan.pro")
        assert page.locator("html").get_attribute("lang") == code
        assert page.locator("header nav a[data-t=navGuides]").get_attribute("href").endswith(home + "guides/")
        assert "$8.99" in page.inner_text(".pro .pprice")
        page.click("[data-cycle=year]")
        assert "$179.88" in page.inner_text(".pro .dp-note")
        page.click('a[href="#online-cost"]')
        assert "40" in page.inner_text("details.faq[open]")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.evaluate("location.hash='pricing'")
        page.wait_for_url(f"https://preview.invalid{home}?ref=preview#pricing")

    page.click("footer a[data-t=terms]")
    assert page.locator("html").get_attribute("lang") == "zh-Hant"
    for lang, (_, code, *_) in build_site.PAGES.items():
        page.select_option("#langs select", lang)
        assert page.locator("html").get_attribute("lang") == code
        assert "35" in page.inner_text("#doc")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.click("footer a[href*='privacy.html']")
    assert page.locator("html").get_attribute("lang") == "zh-Hant"
    assert "Gemini" in page.inner_text("#doc")
    assert not errors
    context.close()
