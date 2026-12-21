"""Exercise the desktop viewer with synthetic 4K images via the local encrypted store."""
import io
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw
from test_phone_ui import browser, playwright  # noqa: F401
from test_smart_storage import KEY, OLD, api  # noqa: F401

from deskmemory import crypto, regions
from deskmemory.config import Config
from deskmemory.web import WebUI


@pytest.fixture
def viewer(api, browser, request):
    data = io.BytesIO()
    pic = Image.new("RGB", (3840, 2160), "white")
    ImageDraw.Draw(pic).text((3000, 1620), "Total 123", fill="black")
    ext = getattr(request, "param", "png")
    if ext == "dmr":
        front = Image.new("RGBA", pic.size)
        front.paste(pic.crop((0, 1600, 3840, 1700)), (0, 1600))
        front.save(data, "WEBP", lossless=True)
        base = io.BytesIO()
        Image.new("RGB", (1920, 1080), "#bfe4ff").save(base, "AVIF", max_threads=1)
        raw = regions.pack(data.getvalue(), base.getvalue())
    else:
        pic.save(data, "PNG")
        raw = data.getvalue()
    rel = f"shots/{OLD.date()}/sheet.{ext}.enc"
    crypto.write_encrypted(KEY, api.data_dir / rel, raw)
    cid = api.store.add(ts=OLD.timestamp(), image_path=rel, dhash="0", app="Calc",
                        window_title="Budget", size=pic.size, text="Total 123")
    ui = WebUI(Config(api.data_dir), port=19811).start()
    # Stub only OS-specific OCR. The response format and image geometry come from the real API.
    ui.api._local_ocr = lambda: SimpleNamespace(best_words=lambda _pic: [
        [("Total", (3000, 1620, 25, 12)), ("１２３", (3028, 1620, 18, 12))]])
    page = browser.new_page(viewport={"width": 980, "height": 720},
                            device_scale_factor=2, reduced_motion="reduce")
    page.set_default_timeout(6000)
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: requests.append(req.url))
    try:
        page.add_init_script("""
            const localFetch = window.fetch.bind(window);
            window.fetch = (url, opts) => String(url).startsWith('/api/capture')
                ? localFetch(url, opts) : new Promise(() => {});
        """)
        page.goto(ui.url)
        page.evaluate("""() => {
            LANG = "zh-Hans"; applyLang(); document.body.classList.remove("boot");
        }""")
        yield page, cid, requests
        assert not errors
    finally:
        page.close()
        ui.stop()


@pytest.mark.parametrize("viewer", ["png", "dmr"], indirect=True)
def test_search_thumbnail_then_native_and_word_geometry(viewer):
    page, cid, requests = viewer
    page.evaluate("""id => search("tOtAl 123", null, {
        hits: [{id, ts: 1700000000, title:"Budget", app:"Calc", image:"key", snippet:"[Total 123]"}],
        web: [], files: [], ms: 1
    })""", cid)
    assert page.locator(".hit .thumb").get_attribute("src").endswith("&w=240")
    assert page.locator("#spv .pic").get_attribute("src").endswith("&w=480")
    assert all("&w=" in url for url in requests if "/api/image/" in url)
    assert not any("/api/capture/words" in url for url in requests)

    held = []
    page.route("**/api/image/*", lambda route: route.continue_() if "&w=" in route.request.url else held.append(route))
    page.locator("#spvOpen").click()
    preview = page.locator("#vImg .vpreview")
    preview.wait_for()
    preview.evaluate("img => img.decode()")
    assert preview.evaluate("img => img.naturalWidth") == 240
    assert page.locator("#zActual").is_hidden()
    assert not any("/api/capture/words" in url for url in requests)
    held[0].continue_()
    mark = page.locator("#vImg .vMatch")
    mark.wait_for()
    assert not preview.count()
    assert page.locator("#vImg .vphoto img").evaluate("img => img.naturalWidth") == 3840
    assert sum("/api/capture/words" in url for url in requests) == 1
    assert page.evaluate("Z.s > 1")
    for action in (None, "#zActual", "#zFit"):
        if action:
            page.locator(action).click()
        rect = page.locator("#vImg .vphoto img").bounding_box()
        target = mark.bounding_box()
        box = page.locator("#vImg").bounding_box()
        for k, p, expected in [("x", "width", 3000 / 3840), ("y", "height", 1620 / 2160)]:
            assert abs(target[k] - rect[k] - expected * rect[p]) < 1
            assert box[k] <= target[k] <= box[k] + box[p] - target[p]
        assert abs(target["width"] - rect["width"] * 46 / 3840) < 1
    page.locator("#vClose").click()
    assert not page.locator("#vImg img, #vImg .vMatch").count()


def test_actual_pixels_dblclick_and_select_are_independent(viewer):
    page, cid, requests = viewer
    page.evaluate("id => openViewer(id)", cid)
    page.locator("#zActual").click()
    pic = page.locator("#vImg .vphoto img")
    assert pic.bounding_box()["width"] * 2 == 3840
    assert page.locator("#zPct").inner_text() == "100%"
    page.locator("#zFit").click()
    rect = pic.bounding_box()
    x, y = (rect["x"] + .6 * rect["width"], rect["y"] + .6 * rect["height"])
    page.mouse.dblclick(x, y)
    playwright.expect(page.locator("#zPct")).to_have_text("100%")
    zoomed = pic.bounding_box()
    assert abs(x - zoomed["x"] - .6 * zoomed["width"]) < 2
    assert abs(y - zoomed["y"] - .6 * zoomed["height"]) < 2
    assert not any("/api/capture/words" in url for url in requests)
    page.locator("#vSel").click()
    page.locator(".edw").first.wait_for()
    page.locator(".edw").first.dblclick()
    assert page.locator(".edw.on").count() == 2
    assert page.evaluate("Z.s === Z.actual")
    assert sum("/api/image/" in url and "&w=" not in url for url in requests) == 1
    assert not page.locator("#zActual").is_visible()


def test_manual_zoom_beats_late_ocr_and_small_viewport(viewer):
    page, cid, _ = viewer
    page.set_viewport_size({"width": 460, "height": 610})
    page.evaluate("""() => {
        LANG = "zh-Hant"; applyLang();
        const baseFetch = window.fetch;
        window.fetch = async (url, opts) => {
            if (!String(url).startsWith('/api/capture/words')) return baseFetch(url, opts);
            return new Promise(resolve => {
                window.reply = () => resolve(Response.json({w:3840,h:2160,
                    lines:[[{t:"Total", x:3000, y:1620, w:25, h:12}]]}));
            });
        };
    }""")
    page.evaluate("id => openViewer(id, 'Total')", cid)
    page.locator("#zActual").click()
    page.evaluate("() => reply()")
    page.evaluate("() => new Promise(requestAnimationFrame)")
    assert page.locator("#zPct").inner_text() == "100%"
    assert not page.locator(".vMatch").count()
    assert page.locator("#zActual").get_attribute("aria-label") == "原始像素 (1:1)"
    page.locator("#zFit").click()
    assert page.locator("#vImg .vphoto img").bounding_box()["width"] <= 460
    assert page.locator(".vzoom").bounding_box()["x"] > 0
    page.evaluate("""() => { document.body.classList.add("framed"); LANG = "en"; applyLang(); }""")
    page.locator("#vText").click()
    page.evaluate("() => new Promise(requestAnimationFrame)")
    selection = page.locator("#vSel").bounding_box()
    assert selection["x"] + selection["width"] <= 460
    assert page.locator(".vtxt").bounding_box()["y"] >= page.locator("#zActual").bounding_box()["y"]


def test_fallback_for_missing_ocr_and_stale_capture(viewer):
    page, cid, requests = viewer
    page.evaluate("""() => {
        LANG = "en"; applyLang();
        const baseFetch = window.fetch;
        window.fetch = (url, opts) => {
            if (url === "/api/capture/424242")
                return new Promise(resolve => { window.release = () =>
                    resolve(Response.json({id:424242, image:"full", ts:1700000000})); });
            if (url.startsWith('/api/capture/words'))
                return Promise.resolve(Response.json({error:"no_ocr", lines:[]}));
            return baseFetch(url, opts);
        };
        window.pending = openViewer(424242, "Total");
    }""")
    page.evaluate("id => openViewer(id, 'Total')", cid)
    page.locator("#zActual").wait_for()
    page.evaluate("() => { release(); return pending; }")
    assert page.evaluate("cur.id") == cid
    assert page.evaluate("Z.s === 1 && !Z.focus")
    assert page.locator("#zActual").get_attribute("aria-label") == "Actual pixels (1:1)"
    assert not page.locator(".vMatch").count()
    assert not any("/api/image/424242" in url for url in requests)
    assert page.evaluate("""() => !viewerMatch({w:3840,h:2160,lines:[
            [{t:"Total",x:100,y:200,w:100,h:10}], [{t:"123",x:100,y:300,w:100,h:10}]
        ]}, "Total123")""")
