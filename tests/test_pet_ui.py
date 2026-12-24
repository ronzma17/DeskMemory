"""The little brain on the real page, on a stepped clock: its idle scenes. Needs Chromium, like test_phone_ui.py."""
import os
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.fixture
def brain(browser, tmp_path):
    from deskmemory.web import page_html

    pages, errors = [], []

    def open_page(lang="en", **options):
        page = browser.new_page(viewport={"width": 1280, "height": 800}, **options)
        pages.append(page)
        page.set_default_timeout(15000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.clock.install()
        # Only the flags answer. Everything else the page asks for stays pending.
        page.add_init_script("""
            window.flags = {};
            window.fetch = (url, opts) => {
                const saved = url === "/api/flag" && JSON.parse(opts.body);
                if (saved) flags[saved.name] = saved.value;
                const name = saved ? saved.name : url.startsWith("/api/flag?name=") && url.split("=")[1];
                return name ? Promise.resolve(Response.json({name, on: !!flags[name], value: flags[name] || ""}))
                  : new Promise(() => {});
            };""")
        page.route("**/*", lambda route: route.fulfill(body=page_html(tmp_path),
                                                       content_type="text/html; charset=utf-8"))
        page.goto("http://localhost:8412/?t=fixture")
        page.evaluate("""lang => {
            LANG = lang; applyLang(); document.body.classList.remove("boot");
            petInit(); clearTimeout(actT);      // the start of the app waits forever: put the brain there
        }""", lang)
        page.clock.pause_at(page.evaluate("Date.now()") + 1000)
        return page

    yield open_page
    for page in pages:
        page.close()
    assert not errors


def test_idle_scenes_paint_and_come_back_to_rest(brain):
    # A scene that doesn't begin and end as the resting brain makes it jump in its corner.
    wrong = brain().evaluate("""() => {
        const draw = (act, part) => {
            const cv = document.createElement("canvas"), wide = act in RARE_ACTS;
            cv.width = wide ? 1256 : 320; cv.height = wide ? 688 : 320;
            paintIdleAct(cv, act, ACT_MS[act] * part);
            const data = cv.getContext("2d").getImageData(0, 0, cv.width, cv.height).data;
            let sum = 5381;
            for (let i = 0; i < data.length; i++) sum = (Math.imul(sum, 33) ^ data[i]) >>> 0;
            return sum;
        };
        const scenes = new Set([...ACTS, ...Object.keys(RARE_ACTS)]);
        return Object.keys(ACT_MS).filter(act => {
            const rest = draw(act, 0), middle = [.2, .35, .5, .65, .8].map(part => draw(act, part));
            return !scenes.has(act) || draw(act, 1) !== rest || new Set([rest, ...middle]).size < 3;
        }).concat([...scenes].filter(act => !(act in ACT_MS)));
    }""")
    assert wrong == []
