"""Run the real desktop storage settings against a disposable encrypted profile."""
import json
import shutil
from datetime import date, timedelta

from PIL import Image

from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import KEY, OLD, api, shot  # noqa: F401

from deskmemory import crypto, preview, retention, storage_metrics
from deskmemory.config import Config
from deskmemory.web import WebUI


def _disk_space(monkeypatch, api, free_gb):
    # CI may use a small RAM disk for tmp_path. Exercise both policy tiers deterministically.
    usage = shutil.disk_usage(api.data_dir)
    free = free_gb * 1_000_000_000
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage._replace(total=usage.used + free, free=free))


def _only_cleanup_badges(page, on="推荐开启", adaptive="推荐"):
    assert page.locator(".storageRec").count() == 2
    assert page.locator("#autoCard label:has(#spAutoOn) .storageRec").inner_text() == on
    assert page.locator("#spAdaptive .storageRec").inner_text() == adaptive


def test_storage_preview_and_commit_in_browser(api, browser, monkeypatch):
    _disk_space(monkeypatch, api, 20)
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
                || (String(url) === "/api/settings" && opts?.method === "POST")
                ? localFetch(url, opts) : new Promise(() => {});
        """)
        page.goto(ui.url)
        page.evaluate("""() => {
            LANG = "zh-Hans"; applyLang(); document.body.classList.remove("boot");
            openSettings("storage");
        }""")
        page.locator("#ceOpen").wait_for()
        assert api._settings().smart_storage
        assert page.locator("#spSmartOn, #spSmartRecent, #spSmartTarget, #spSmartKeys, #spSmartDailyCap").count() == 0
        assert page.locator("#ceOpen").inner_text() == "截图间隔 · 5 秒"
        assert page.locator("#spAdaptive").get_attribute("aria-pressed") == "true"
        assert page.locator("#spSchedule").inner_text().startswith("每 3 天 · 磁盘可用 20.0 GB")
        _only_cleanup_badges(page)
        page.locator("#ceOpen").click()
        assert page.locator("#ceChoices button").all_text_contents() == ["3 秒", "5 秒", "10 秒"]
        _only_cleanup_badges(page)
        page.locator('[data-seconds="3"]').click()
        page.locator("#ceNo").click()
        assert api._settings().capture_every == 5
        page.locator("#ceOpen").click()
        page.locator('[data-seconds="3"]').click()
        page.locator("#ceGo").click()
        playwright.expect(page.locator("#ceOpen")).to_have_text("截图间隔 · 3 秒")
        assert api._settings().capture_every == 3
        page.locator("#ceOpen").click()
        page.locator('[data-seconds="5"]').click()
        page.locator("#ceGo").click()
        playwright.expect(page.locator("#ceOpen")).to_have_text("截图间隔 · 5 秒")
        _only_cleanup_badges(page)
        page.locator('#autoCard [data-every="14"]').click()
        playwright.expect(page.locator('#autoCard [data-every="14"]')).to_have_attribute("aria-pressed", "true")
        assert ui.api.storage()["every"] == 14
        assert page.locator("#spAdaptive").get_attribute("aria-pressed") == "false"
        assert "已固定" in page.locator("#spSchedule").inner_text()
        _only_cleanup_badges(page)
        _disk_space(monkeypatch, api, 55)
        page.locator("#spAdaptive").click()
        playwright.expect(page.locator("#spAdaptive")).to_have_attribute("aria-pressed", "true")
        assert ui.api.storage()["every"] == 7
        _only_cleanup_badges(page)
        assert page.locator("#spSchedule").inner_text().startswith("每 7 天 · 磁盘可用 55.0 GB")
        assert "可用 55.0 GB" in page.locator("#spaceCard").inner_text()
        page.locator("#kpOpen").click()
        assert page.locator(".kprow option:checked").all_text_contents() == ["7 天", "5 年", "永久"]
        assert "推荐" not in page.locator("#modalBody").text_content()
        _only_cleanup_badges(page)
        page.locator("#kpShots").select_option("3")
        page.locator("#kpSave").click()
        page.locator("#cbNo").click()
        assert ui.api.storage()["keep_shots"] == 7
        page.locator("#kpOpen").click()
        page.locator("#kpShots").select_option("3")
        page.locator("#kpText").select_option("365")
        page.locator("#kpSave").click()
        with page.expect_response("**/api/storage/settings") as save:
            page.locator("#cbYes").click()
        assert save.value.request.post_data_json == {"keep_shots": 3, "keep_text": 365}
        assert ui.api.storage()["keep_shots"] == 3 and ui.api.storage()["keep_text"] == 365
        page.locator("#spAutoOn").click()
        page.locator("#cbNo").click()
        assert page.locator("#spAutoOn").is_checked() and ui.api.storage()["tidy"]
        page.locator(".spgo").first.click()
        page.locator("#spYes").wait_for()
        _only_cleanup_badges(page)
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


def test_encrypted_counters_are_newest_first_and_fit_narrow_windows(api, browser, monkeypatch):
    _disk_space(monkeypatch, api, 6)
    retention.default_on(api.store)
    today = date.today()
    rows = {}
    for age in range(2):
        day = storage_metrics._empty()
        day.update(webp=3, dmr=1, delta=3, duplicate=1, preview=8, ocr_only=4,
                   image_bytes=2_000_000 + age * 1_000_000)
        day["times"][0] = 20
        rows[(today - timedelta(days=age)).isoformat()] = day
    api.store.set_meta(storage_metrics.KEY, json.dumps(rows))
    ui = WebUI(Config(api.data_dir), port=19679).start()
    page = browser.new_page(viewport={"width": 520, "height": 760}, reduced_motion="reduce")
    page.set_default_timeout(6000)
    try:
        page.add_init_script("""
            const localFetch = window.fetch.bind(window);
            window.fetch = (url, opts) => String(url).startsWith("/api/storage")
                ? localFetch(url, opts) : new Promise(() => {});
        """)
        page.goto(ui.url)
        page.evaluate("""() => {
            LANG = "zh-Hant"; applyLang(); document.body.classList.remove("boot");
            openSettings("storage");
        }""")
        page.locator("#spSmartHistory").wait_for()
        assert page.locator("#spSmartPressure").inner_text()
        _only_cleanup_badges(page, "推薦開啟", "推薦")
        assert page.locator("#smartCard input, #smartCard select, #spSmartDailyCap").count() == 0
        assert page.locator("#spSmartCoverage").inner_text() == "有圖紀錄佔 80%（含預覽圖）"
        assert page.locator("#spSmartCounts strong").all_text_contents() == ["16", "16", "8"]
        page.locator("#spSmartBreakdown summary").click()
        first = page.locator("#spSmartDays tr").first
        assert first.locator("time").get_attribute("datetime") == today.isoformat()
        assert first.locator("td").all_text_contents() == ["2 MB", "8", "8", "4", "3", "1"]
        assert page.locator("#smartCard").evaluate("card => card.scrollWidth <= card.clientWidth")
        _disk_space(monkeypatch, api, 20)
        page.locator('#autoCard [data-every="3"]').click()
        playwright.expect(page.locator('#autoCard [data-every="3"]')).to_have_attribute("aria-pressed", "true")
        _only_cleanup_badges(page, "推薦開啟", "推薦")
        assert not page.locator("#spSmartPressure").text_content()
        assert page.locator("#spSmartBreakdown").evaluate("details => details.open")
        assert page.locator("#spSmartDays tr").count() == 2
        for card in ["ceCard", "autoCard", "smartCard"]:
            assert page.locator("#" + card).evaluate("card => card.scrollWidth <= card.clientWidth")
    finally:
        page.close()
        ui.stop()


def test_preview_badge_survives_search_and_clears_on_next_native_image(api, browser):
    native, _, _ = shot(api)
    rel = f"shots/{OLD.date()}/sample.preview.webp.enc"
    small = preview.encode(Image.new("RGB", (3840, 2160), "white"))
    assert small
    crypto.write_encrypted(KEY, api.data_dir / rel, small)
    cid = api.store.add(ts=OLD.timestamp() + 55, image_path=rel, dhash="4", app="Calc",
                        window_title="Summary", size=(3840, 2160), text="Sheet 19428")
    ui = WebUI(Config(api.data_dir), port=19680).start()
    ui.api._local_ocr = lambda: None
    page = browser.new_page(viewport={"width": 460, "height": 650}, reduced_motion="reduce")
    page.set_default_timeout(6000)
    try:
        page.add_init_script(r"""
            const localFetch = window.fetch.bind(window);
            window.fetch = (url, opts) => /^\/api\/(capture|search)/.test(url)
                ? localFetch(url, opts) : new Promise(() => {});
        """)
        page.goto(ui.url)
        page.evaluate("""() => {
            LANG = "zh-Hans"; applyLang(); document.body.classList.remove("boot");
            return search("19428");
        }""")
        assert page.locator(".hit .previewOnly").inner_text() == "仅预览图"
        assert page.locator("#spv .previewOnly").inner_text() == "仅预览图"
        page.locator(".hit").first.dblclick()
        page.locator("#vPreviewOnly").wait_for()
        assert page.evaluate("cur.id") == cid
        image = page.locator("#vImg .vphoto img")
        image.wait_for()
        assert image.evaluate("pic => pic.naturalWidth") == preview.EDGE
        assert "19428" in page.locator("#vPre").text_content()
        page.evaluate("""() => { LANG = "en"; applyLang(); }""")
        assert page.locator("#vPreviewOnly").inner_text() == "Preview only"
        assert "smaller" in page.locator("#vPreviewOnly").get_attribute("title")
        page.evaluate("id => openViewer(id)", native)
        assert page.locator("#vPreviewOnly").is_hidden()
    finally:
        page.close()
        ui.stop()
