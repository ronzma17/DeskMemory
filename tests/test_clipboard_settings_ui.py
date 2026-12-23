"""Exercise both settings windows against the same desktop server."""
import io

import pytest
from PIL import Image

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
            openSettings('keys');
        }""", desktop.api.settings())
        clips.goto(panel.url)
        clips.wait_for_selector("#settings")
        panel.history.add("editor", "text", "live update")
        clips.wait_for_selector(".row .summary")
        assert clips.inner_text(".summary") == "live update"
        clips.click("#settings")
        clips.click(".customKeys")
        assert clips.evaluate("$('#clipKeys').scrollWidth <= $('#clipKeys').clientWidth")
        field = clips.locator("#clipKeys input")
        field.press("Control+v")
        playwright.expect(clips.locator("#clipKeys p")).to_contain_text("unsupported")
        assert field.input_value() == ("⌥⇧1" if mac else "Alt+Shift+1")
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
        playwright.expect(field).to_have_value("⌥⇧1" if mac else "Alt+Shift+1")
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
