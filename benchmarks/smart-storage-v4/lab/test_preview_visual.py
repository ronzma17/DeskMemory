"""Exercise the desktop viewer with synthetic 4K images via the local encrypted store."""
import io
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'tests'))
sys.path.insert(0, str(Path.cwd()))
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
    ui = WebUI(Config(api.data_dir), port=19747).start()
    # Stub only OS-specific OCR. The response format and image geometry come from the real API.
    ui.api._local_ocr = lambda: SimpleNamespace(best_words=lambda _pic: [
        [("Total", (3000, 1620, 25, 12)), ("１２３", (3028, 1620, 18, 12))]])
    page = browser.new_page(viewport={"width": 980, "height": 720},
                            device_scale_factor=1, reduced_motion="reduce")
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



def test_preview_visual(viewer, api):
    from deskmemory import detail, recorder
    from test_smart_detail import LINES, sample
    page, _, _ = viewer
    ts=OLD.timestamp()+200
    pic=sample()
    rel=recorder._write_shot(detail.encode(pic,LINES,16352),".detail.preview.dmr",Config(api.data_dir),ts,api.store.key)
    for offset,path in [(0,rel),(10,"")]:
        api.store.add(ts=ts+offset,image_path=path,app="Calc",window_title="Invoice",
                      size=pic.size,dhash="0",text="Invoice AB-123456")
    response=api.search("AB123456")
    assert response["suggestions"]
    page.evaluate("data=>search('AB123456',null,data)",response)
    page.locator(".hit .previewOnly").wait_for()
    page.screenshot(path=str(api.data_dir / "visual.png"))
    page.locator("#spvOpen").click()
    page.locator("#vPreviewOnly").wait_for()
    page.set_viewport_size({"width":525,"height":620})
    page.wait_for_function('''() => {const pic=document.querySelector("#vImg .vphoto img");return pic && pic.complete && pic.naturalWidth===960 && pic.getBoundingClientRect().width>100;}''')
    page.wait_for_timeout(350)
    page.screenshot(path=str(api.data_dir / "visual-small.png"))
