"""Exercise both settings windows against the same desktop server."""
import io
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from deskmemory import clipboard, hotkey
from test_clipboard_live import desktop  # noqa: F401
from test_phone_ui import browser, playwright  # noqa: F401


@pytest.mark.parametrize("mac", [False, True])
def test_clipboard_refresh_and_shortcuts_in_both_windows(browser, desktop, monkeypatch, mac):
    panel = desktop.api.clips
    main = browser.new_page(reduced_motion="reduce")
    clips = browser.new_page(viewport={"width": 293, "height": 486})
    errors = []
    for p in (main, clips):
        platform = "MacIntel" if mac else "Win32"
        p.add_init_script(f"Object.defineProperty(navigator,'platform',{{value:'{platform}'}})")
        p.set_default_timeout(4000)
        p.on("pageerror", lambda e: errors.append(str(e)))
    main.add_init_script("""const realFetch = window.fetch;
        window.fetch = (url,opts) => opts?.method==='POST' && ['/api/clipboard','/api/settings'].includes(url)
            ? realFetch(url,opts) : new Promise(()=>{});""")
    try:
        main.goto(desktop.url)
        main.evaluate("""s=>{
            settings=s; LANG='zh-Hans'; applyLang();document.body.classList.remove('boot');
            renderAccount(); openSettings('keys');
        }""", desktop.api.settings())
        symbol = "⌥" if mac else "Alt"
        defaults = {"quick": "M", "snip": "`", "pause": "P", "clipboard": "V",
                    **{f"paste{i}": str(i) for i in range(1, 10)}}
        for action, key in defaults.items():
            assert main.inner_text(f".kyrow[data-a={action}] .kykey") == f"{symbol}+{key}"
        assert main.locator(".kyrow.clash").count() == 0
        assert ("⌥M" if mac else "Alt+M") in main.get_attribute("#miniBtn", "title")
        assert ("⌥`" if mac else "Alt+`") in main.get_attribute("#snipBtn", "title")

        # A Mac input source may emit a dead key for Option + grave.
        grave = {"key": "Dead" if mac else "`", "code": "Backquote", "altKey": True}
        snip = main.locator(".kyrow[data-a=snip]")
        snip.locator(".kycl").click()
        playwright.expect(snip.locator(".kycl")).to_be_disabled()
        snip.locator(".kych").click()
        main.dispatch_event(".kywait", "keydown", grave)
        playwright.expect(snip.locator(".kykey")).to_have_text(symbol + "+`")
        assert "snip" not in desktop.api.settings()["shortcuts"]
        clips.goto(panel.url)
        clips.wait_for_selector("#settings")
        panel.history.add("editor", "text", "live update")
        clips.wait_for_selector(".row .summary")
        assert clips.inner_text(".summary") == "live update"
        clips.click("#settings")
        menu = clips.locator(".backgroundKeys")
        playwright.expect(menu).to_contain_text("⌥V" if mac else "Alt+V")
        playwright.expect(menu).to_contain_text("⌥1–9" if mac else "Alt+1–9")
        clips.click(".customKeys")
        assert clips.evaluate("$('#clipKeys').scrollWidth <= $('#clipKeys').clientWidth")
        field = clips.locator("#clipKeys input")
        with clips.expect_request("**/api/settings") as request:
            field.dispatch_event("keydown", grave)
        assert request.value.post_data_json["shortcut"]["value"] == "Alt+`"
        playwright.expect(clips.locator("#clipKeys p")).to_contain_text("unsupported")
        with clips.expect_response("**/api/settings") as rejected:
            field.press("Control+v")
        assert rejected.value.json()["error"] == "shortcut_conflict"
        playwright.expect(field).to_be_enabled()
        assert field.input_value() == ("⌥1" if mac else "Alt+1")
        field.press("Control+Alt+8")
        playwright.expect(field).to_have_value("⌃⌥8" if mac else "Ctrl+Alt+8")
        main.evaluate("() => clipSync()")
        row = main.locator('.kyrow[data-a=paste1]')
        assert row.locator(".kykey").text_content() == ("⌃+⌥+8" if mac else "Ctrl+Alt+8")
        row.locator(".kych").click()
        main.keyboard.press("Alt+Shift+0")
        playwright.expect(field).to_have_value("⌥⇧0" if mac else "Alt+Shift+0")
        clips.click("#clipKeys button:first-child")
        playwright.expect(field).to_have_value("Off")
        clips.click("#clipKeys button:nth-child(2)")
        playwright.expect(field).to_have_value("⌥1" if mac else "Alt+1")
        clips.click("#clipKeys .primary")
        copied = []
        monkeypatch.setattr(panel, "copy", lambda i: copied.append(i) or True)
        clips.evaluate("window.pywebview={api:{allow_paste:async()=>false}}")
        clips.click(".row .summary")
        playwright.expect(clips.locator("#msg")).to_contain_text("⌘V" if mac else "Ctrl+V")
        assert copied == [panel.history.slot_id(1)]
        pasted = []

        def paste(row, handoff):
            pasted.append((row, handoff))
            return {"ok": True, "pasted": True}

        monkeypatch.setattr(panel, "paste", paste)
        clips.evaluate("""window.pywebview.api.allow_paste=async(id,epoch)=>
            id===rows[0].id && epoch===0 ? '1098765432100987' : false""")
        with clips.expect_response(lambda r: r.url.endswith("/api/clipboard") and
                                    r.request.post_data_json["action"] == "paste"):
            clips.click(".row .summary")
        assert pasted == [(panel.history.slot_id(1), "1098765432100987")]
        image = io.BytesIO()
        Image.new("RGB", (40, 20), "red").save(image, "PNG")
        panel.history.add("editor", "image", "preview", image.getvalue())
        thumb = clips.wait_for_selector("img.mini[src]")
        panel.history.add("editor", "text", "next entry")
        playwright.expect(clips.locator(".row .summary").first).to_have_text("next entry")
        assert thumb.evaluate("img=>img.isConnected")
        clips.evaluate("clipVisibility(1,false)")
        assert clips.evaluate("!watchRequest && !rows.length && !$('.row')")
        assert not errors
    finally:
        main.close()
        clips.close()


def test_clipboard_first_open_hint_is_distinct_from_disabled_shortcuts(browser, desktop, monkeypatch):
    history = desktop.api.clips.history
    monkeypatch.setattr(history, "prefs", {})
    main = browser.new_page(reduced_motion="reduce")
    main.add_init_script("""const realFetch = window.fetch;
        window.fetch = (url,opts) => url==='/api/clipboard' ? realFetch(url,opts) : new Promise(()=>{});""")
    try:
        main.goto(desktop.url)
        main.evaluate("""s=>{
            settings=s; LANG='zh-Hans'; applyLang();document.body.classList.remove('boot');
            renderAccount(); openSettings('keys');
        }""", desktop.api.settings())
        first = "首次打开剪贴板会开启记录和 AI 检索"
        playwright.expect(main.locator("body")).to_contain_text(first)
        assert first in main.get_attribute("#clipBtn", "title")
        assert not history.prefs
        history.set_history(False, False)
        main.evaluate("clipSync()")
        assert first not in main.inner_text("body")
        assert "未启用" in main.get_attribute("#clipBtn", "title")
    finally:
        main.close()


def test_taken_warning_goes_away_by_itself_and_never_interrupts_a_new_key(browser, desktop, monkeypatch):
    """12-24: it stayed until the page was opened again, after the other program let the key go."""
    panel = desktop.api.clips
    monkeypatch.setattr(desktop.api, "recorder", NS(state=lambda: {}))
    for action, state in hotkey.BINDINGS.values():
        monkeypatch.setitem(state, "key", hotkey.DEFAULTS[action])
        monkeypatch.setitem(state, "ok", action != "pause")
    request = clipboard.shortcut_request(panel, True)
    panel._report_shortcuts(request, set(range(1, 11)) - {4})
    main = browser.new_page(reduced_motion="reduce")
    main.set_default_timeout(5000)
    main.add_init_script("""const realFetch = window.fetch;
        window.fetch = (url,opts) => ['/api/clipboard','/api/system'].includes(url)
            ? realFetch(url,opts) : new Promise(()=>{});""")
    red = "[...document.querySelectorAll('.kyrow.clash')].map(r=>r.dataset.a+r.querySelector('.kyclash').textContent)"
    try:
        main.goto(desktop.url)
        main.evaluate("""s=>{
            settings=s; LANG='zh-Hans'; prefetched=true; applyLang();document.body.classList.remove('boot');
            renderAccount(); openSettings('keys');
        }""", desktop.api.settings())
        taken = "⚠ 其他程序已占用这个快捷键，请换一个。"
        playwright.expect(main.locator(".kyrow.clash")).to_have_count(2)
        assert main.evaluate(red) == ["pause" + taken, "paste3" + taken]
        main.click(".kyrow[data-a=quick] .kych")
        hotkey.STATE["ok"] = True                    # what hotkey.py says once it is free
        panel._report_shortcuts(request, set(range(1, 11)))
        main.evaluate("() => clipSync()")
        playwright.expect(main.locator(".kyrow.clash, .kyclash")).to_have_count(0)
        playwright.expect(main.locator(".kyrow[data-a=quick] .kywait")).to_be_visible()
        main.keyboard.press("Escape")
        # Back from the other program: looked at right away. Locked, or on another page: not at all.
        hotkey.STATE["ok"] = False
        main.evaluate("clearInterval(keyCheck);window.dispatchEvent(new Event('focus'))")
        playwright.expect(main.locator(".kyrow.clash")).to_have_count(1)
        looks = []
        main.on("request", lambda r: looks.append(r.url))
        main.evaluate("""async()=>{
            document.body.classList.add('locked');await checkKeys();document.body.classList.remove('locked');
            page='today';await checkKeys();
        }""")
        assert not looks
    finally:
        main.close()


def test_narrow_panel_fits_saved_cell_images_and_new_text(browser, desktop):
    panel = desktop.api.clips
    history = panel.history
    for size, app in [((80, 60), "chrome.exe"), ((113, 21), "EXCEL.EXE")]:
        png = io.BytesIO()
        Image.new("RGB", size, "white").save(png, "PNG")
        history.add(app, "image", f"{size[0]} × {size[1]}", png.getvalue())
    history.edit("pin", history.slot_id(1))
    page = browser.new_page(viewport={"width": 270, "height": 480})
    page.set_default_timeout(4000)
    try:
        page.goto(panel.url)
        cell = page.locator(".row.pinned")
        thumb = cell.locator("img.mini[src]")
        thumb.hover()
        playwright.expect(cell.locator(".key")).to_have_text("1")
        playwright.expect(cell.locator(".appName")).to_have_text("Excel")
        playwright.expect(cell.locator(".more")).to_be_visible()
        playwright.expect(cell.locator(".pin")).to_be_visible()
        assert thumb.evaluate("""async img=>{
            await img.decode();
            return img.naturalWidth===113 && img.naturalHeight===21 &&
                img.clientWidth>=113 && img.clientHeight>=21 &&
                getComputedStyle(img).objectFit==='scale-down' &&
                img.getBoundingClientRect().right<=img.closest('.row').querySelector('.more').getBoundingClientRect().left;
        }""")
        # A refresh reuses the loaded image. The text and standard photo stay compact.
        sample = "DOC1234567890123"
        history.add("Excel", "text", sample)
        summary = page.get_by_text(sample, exact=True)
        playwright.expect(summary).to_be_visible()
        assert summary.evaluate("el=>el.scrollWidth<=el.clientWidth && el.clientHeight===parseFloat(getComputedStyle(el).lineHeight)")
        assert cell.locator(".content img.mini[src]").count() == 1
        assert page.locator(".row:not(.pinned) img.mini").evaluate("img=>img.offsetWidth===49")
        assert page.evaluate("scroller.scrollWidth<=scroller.clientWidth")
    finally:
        page.close()
