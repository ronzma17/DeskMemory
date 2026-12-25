"""Temporary, never merged: pictures of the new pages in WebKit, with made-up data."""
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_chat_ui_memory import _desktop

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
OFFER = ["gmail", "icloud", "qq", "163", "gcal", "icloudcal", "dida", "ticktick", "todoist", "notion", "github", "linear", "airtable", "txdocs"]
says = {"offer": OFFER, "connected": [], "job": {}}
BOX = "(async () => { await new Promise(r => setTimeout(r, 450)); const r = $('modalBody').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()"
with sync_playwright() as p:
    kind = p.chromium if sys.argv[2:] == ["chromium"] else p.webkit
    browser = kind.launch(**({"executable_path": "/opt/pw-browsers/chromium"} if sys.argv[2:] == ["chromium"] else {}))
    with _desktop(browser, Path(tempfile.mkdtemp())) as (page, api):
        page.set_viewport_size({"width": 1120, "height": 1080})
        page.route("**/api/connect", lambda route: route.fulfill(json=says))

        def shot(name, clip=None):
            page.evaluate("document.activeElement.blur()")
            page.mouse.move(5, 5)
            page.wait_for_timeout(300)
            page.screenshot(path=str(out / f"{name}.jpg"), type="jpeg", quality=70, **({"clip": clip} if clip else {}))

        def window(name):
            x, y, w, h = page.evaluate(BOX)
            shot(name, {"x": max(0, x - 14), "y": max(0, y - 14), "width": w + 28, "height": min(h + 28, 1066)})

        for lang in ("zh-Hans", "en"):
            says.update(connected=[], job={})
            says.pop("error", None)
            page.evaluate("l => { LANG = l; applyLang(); openSettings('conn'); }", lang)
            shot(f"{lang}-page")
            for what in ("gmail", "icloud", "gcal", "github"):
                page.click(f'[data-do=go][data-what="{what}"]')
                window(f"{lang}-{what}")
                if what == "gcal":
                    says["error"] = "password"
                    page.fill("#cnKey", "https://example.com/x")
                    page.click("#cnYes")
                    window(f"{lang}-{what}-wrong")
                    says.pop("error")
                page.evaluate("$('modal').classList.remove('on', 'top')")
            says["connected"] = [{"id": "c1", "source": "icloud", "name": "xiaoyu.lin@icloud.com", "state": "ok"},
                                 {"id": "c2", "source": "gcal", "name": "工作" if lang != "en" else "Work", "state": "ok"},
                                 {"id": "c3", "source": "todoist", "name": "Todoist", "state": "sign_in"}]
            page.evaluate("openSettings('conn')")
            shot(f"{lang}-connected")
            page.click('[data-do=go][data-what="icloudcal"]')
            window(f"{lang}-icloudcal-same")
            page.evaluate("$('modal').classList.remove('on', 'top')")
    browser.close()
print(*sorted(x.name for x in out.iterdir()))
