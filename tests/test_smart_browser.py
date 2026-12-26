"""Run the real desktop storage settings against a disposable encrypted profile."""
import shutil
import threading
from datetime import timedelta

from PIL import Image

from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import KEY, OLD, TODAY, api, shot  # noqa: F401

from deskmemory import crypto, preview, retention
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


def test_the_first_choice_does_not_wait_for_the_others(api, browser, monkeypatch):
    """12-25: with a lot of screenshots each choice takes seconds. The dialog opens with the first one and
    the others follow. Starting waits for the one being worked out: together both would take longer."""
    _disk_space(monkeypatch, api, 20)
    for days in (12, 5, 2):
        for name in ("one", "repeat"):
            shot(api, f"{days}-{name}", at=TODAY - timedelta(days=days))
    ui = WebUI(Config(api.data_dir), port=19682).start()
    page = browser.new_page(viewport={"width": 900, "height": 800}, reduced_motion="reduce")
    page.set_default_timeout(8000)
    errors, log = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    ready = {3: threading.Event(), 1: threading.Event()}
    broken = set()
    plan, clean = ui.api.storage_plan, ui.api.storage_clean

    def slow_plan(keep=None, at=0):
        log.append(f"asked {keep}")
        if keep:
            assert ready[keep].wait(8)
        if keep in broken:
            raise RuntimeError("no answer")
        result = plan(keep, at)
        log.append(f"answered {keep}")
        return result

    def noted_clean(body):
        log.append(f"clean {body['keep']}")
        return clean(body)
    monkeypatch.setattr(ui.api, "storage_plan", slow_plan)
    monkeypatch.setattr(ui.api, "storage_clean", noted_clean)
    rows = page.locator(".spopt")
    expect = playwright.expect
    counting = "正在估算可释放空间…"
    try:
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
        go = page.locator(".spgo").first
        go.click()
        page.locator("#spYes").wait_for()
        assert rows.locator("span").all_text_contents() == ["保留最近 7 天", "保留最近 3 天", "只保留最近 1 天"]
        numbers = rows.locator("b")
        assert numbers.nth(0).inner_text().startswith("约释放 ")
        assert numbers.all_text_contents()[1:] == [counting] * 2
        assert rows.nth(0).locator("input").is_checked()
        assert rows.nth(1).locator("input").is_disabled() and rows.nth(2).locator("input").is_disabled()

        # Closed: what is being worked out is finished, and no more is asked for.
        page.locator("#spNo").click()
        ready[3].set()
        page.wait_for_timeout(300)
        assert log == ["asked 0", "answered 0", "asked 3", "answered 3"]
        del log[:]
        ready[3].clear()

        # One that gets no answer goes away. The others stay.
        broken.add(1)
        go.click()
        page.locator("#spYes").wait_for()
        ready[3].set()
        expect(numbers.nth(1)).to_contain_text("约释放 ")
        expect(rows.nth(1).locator("input")).to_be_enabled()
        ready[1].set()
        expect(rows).to_have_count(2)
        page.locator("#spNo").click()
        del log[:]
        broken.clear()
        ready[1].clear()

        # Choose the second while the third is still being worked out.
        go.click()
        page.locator("#spYes").wait_for()
        rows.nth(1).click()
        assert rows.nth(1).locator("input").is_checked() and rows.nth(2).locator("input").is_disabled()
        page.locator("#spYes").click()
        expect(go).to_be_disabled()
        page.wait_for_timeout(300)
        assert log == ["asked 0", "answered 0", "asked 3", "answered 3", "asked 1"]
        with page.expect_response("**/api/storage/clean") as response:
            ready[1].set()
        assert log[-2:] == ["answered 1", "clean 3"]
        result = response.value.json()
        assert (result["keyframes"], result["dropped"]) == (2, 2)      # one of the two of each day
        assert not errors
    finally:
        for event in ready.values():
            event.set()
        page.close()
        ui.stop()


def test_picture_quality_is_a_choice(api, browser, monkeypatch):
    """12-22: originals unless the user picks the other one. It asks first if that replaces pictures they have."""
    _disk_space(monkeypatch, api, 20)
    retention.default_on(api.store)
    ui = WebUI(Config(api.data_dir), port=19681).start()
    page = browser.new_page(viewport={"width": 900, "height": 900}, reduced_motion="reduce")
    page.set_default_timeout(6000)
    pressed = lambda: page.locator('#autoCard [data-kept][aria-pressed="true"]').all_text_contents()     # noqa: E731
    try:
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
        page.locator("#kqRow").wait_for()
        assert page.locator("#kqRow button").all_text_contents() == ["原图", "省空间"] and pressed() == ["原图"]
        page.locator('[data-kept="small"]').click()                     # no kept pictures yet: nothing to ask
        playwright.expect(page.locator('[data-kept="small"]')).to_have_attribute("aria-pressed", "true")
        assert api._settings().kept_pictures == "small"
        page.locator('[data-kept="original"]').click()
        playwright.expect(page.locator('[data-kept="original"]')).to_have_attribute("aria-pressed", "true")
        assert api._settings().kept_pictures == "original"

        cid, rel, _ = shot(api)
        kept = rel.replace(".webp.enc", ".thumb.webp.enc")
        (api.data_dir / rel).rename(api.data_dir / kept)
        with api.store.conn:
            api.store.conn.execute("UPDATE captures SET image_path=? WHERE id=?", (kept, cid))
        ui.api._storage = None
        page.evaluate("showStorage()")
        playwright.expect(page.locator("#spaceCard")).to_contain_text("关键截图")
        page.locator('[data-kept="small"]').click()
        assert "无法恢复成原图" in page.locator("#modalBody").inner_text()
        page.locator("#cbNo").click()
        assert pressed() == ["原图"] and api._settings().kept_pictures == "original"
        page.locator('[data-kept="small"]').click()
        page.locator("#cbYes").click()
        playwright.expect(page.locator('[data-kept="small"]')).to_have_attribute("aria-pressed", "true")
        assert api._settings().kept_pictures == "small"
        page.set_viewport_size({"width": 420, "height": 900})
        assert page.locator("#autoCard").evaluate("card => card.scrollWidth <= card.clientWidth")
        with page.expect_response("**/api/storage/settings"):           # screenshots kept in full for good: no such choice
            page.evaluate("saveStorage('keep_shots', 30)")
        page.evaluate("spaceCache.keep_shots = 0; drawStorageCards()")
        assert page.locator("#kqRow").count() == 0
    finally:
        page.close()
        ui.stop()


def test_storage_page_fits_a_narrow_window_and_follows_the_free_space(api, browser, monkeypatch):
    _disk_space(monkeypatch, api, 6)
    retention.default_on(api.store)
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
        page.locator("#kpOpen").wait_for()
        assert page.locator("#spSmartPressure").inner_text()
        _only_cleanup_badges(page, "推薦開啟", "推薦")
        _disk_space(monkeypatch, api, 20)
        page.locator('#autoCard [data-every="3"]').click()
        playwright.expect(page.locator('#autoCard [data-every="3"]')).to_have_attribute("aria-pressed", "true")
        _only_cleanup_badges(page, "推薦開啟", "推薦")
        assert not page.locator("#spSmartPressure").text_content()
        for card in ["ceCard", "autoCard", "spaceCard", "daysCard", "whereCard"]:
            assert page.locator("#" + card).evaluate("card => card.scrollWidth <= card.clientWidth"), card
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
