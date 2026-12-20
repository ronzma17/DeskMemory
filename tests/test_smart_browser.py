"""Run the real desktop storage settings against a disposable encrypted profile."""
from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import api, shot  # noqa: F401

from deskmemory import retention
from deskmemory.config import Config
from deskmemory.web import WebUI


def test_storage_preview_and_commit_in_browser(api, browser):
    retention.default_on(api.store)
    shot(api)
    shot(api, "repeat")
    ui = WebUI(Config(api.data_dir), port=19678).start()
    page = browser.new_page(viewport={"width": 980, "height": 720}, reduced_motion="reduce")
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        # Isolate unrelated boot-time requests. All storage calls use the real local API.
        page.add_init_script("""
            const localFetch = window.fetch.bind(window);
            window.fetch = (url, opts) => String(url).startsWith("/api/storage")
                ? localFetch(url, opts) : new Promise(() => {});
        """)
        page.goto(ui.url)
        page.evaluate("""() => {
            LANG = "zh-Hans"; applyLang(); document.body.classList.remove("boot");
            openSettings("storage");
        }""")
        page.locator("#spSmartOn").check()
        page.locator("#spSmartOptions").wait_for()
        assert api._settings().smart_storage
        assert page.locator("#spSmartYear").inner_text() == "23.6 GB"
        page.locator("#spSmartTarget").select_option("15")
        playwright.expect(page.locator("#spSmartEffective")).to_have_text("30 MB")
        assert page.locator("#spSmartWarning").inner_text()
        assert api._settings().storage_limit_gb == 15
        page.locator(".spgo").first.click()
        with page.expect_response("**/api/storage/clean") as response:
            page.locator("#spYes").click()
        assert response.value.json()["dropped"] == 1
        assert api.storage_plan()["choices"][0]["shots"] == 0
        assert api.store.conn.execute("SELECT COUNT(*) FROM captures WHERE image_path != ''").fetchone()[0] == 1
        assert api.search("ABC009901")["hits"]
        assert not errors
    finally:
        page.close()
        ui.stop()
