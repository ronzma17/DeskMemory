"""The little brain on the real page, on a stepped clock: its idle scenes, and what 100, 250, 500
and 1000 clicks do. Needs Chromium, like test_phone_ui.py."""
import os
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
LANGS = ("en", "zh-Hans", "zh-Hant")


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


STATE = """({count: combo, mode: petMode, gear: $("pet").dataset.gear || "", stage: !!$("tapStage"),
  show: !!$("luckScene"), hidden: $("pet").classList.contains("staged"),
  waits: !!$("pet").querySelector(".combo .rest")})"""


def click(page):
    """A real press and release on the brain."""
    x, y = page.evaluate("""() => { const r = $("pet").getBoundingClientRect();
        return [r.left + r.width * .5, r.top + r.height * .6]; }""")
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.up()


def click_number(page, n):
    """The n-th click, without the ones before it."""
    page.evaluate("n => { combo = n; lastPet = Date.now(); }", n - 1)
    click(page)
    assert page.evaluate("combo") == n


def watch(page, limit=15000):
    """Let a scene play to its end. Returns everything the brain said, fully typed."""
    said = []
    for _ in range(limit // 100):
        page.clock.run_for(100)
        busy, text = page.evaluate("""[petBusy(), [...document.querySelectorAll(".bubble")]
            .map(b => b.firstChild.data).pop() || ""]""")
        if said and text.startswith(said[-1]):
            said[-1] = text                     # still typing
        elif text and text not in said:
            said.append(text)
        if not busy:
            return said
    raise AssertionError("the scene never ended")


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


def test_every_line_is_there_in_three_languages(brain):
    words = brain().evaluate("({lines: tapLines, cheers: tapCheers, title: Object.fromEntries("
                             "Object.keys(I18N).map(l => [l, I18N[l].boredBig]))})")
    for lang in LANGS:
        grab, crash, bored = (words["lines"][lang][k] for k in ("grab", "crash", "bored"))
        assert (len(grab), len(crash)) == (5, 3) and all([*grab, *crash, bored, words["title"][lang]])
        assert words["cheers"][lang].keys() == words["cheers"]["en"].keys()
        if lang != "en":
            assert not {*grab, *crash, bored} & {*words["lines"]["en"]["grab"], *words["lines"]["en"]["crash"]}
            assert not {*words["cheers"][lang].values()} & {*words["cheers"]["en"].values()}


def test_the_count_goes_on_after_a_hundred(brain):
    page = brain()
    click(page)
    page.clock.run_for(700)
    click(page)
    assert page.evaluate("combo") == 1                      # under 100 a pause starts it again
    click_number(page, 100)
    assert page.evaluate("petMode") == "flag"
    click(page)
    assert page.evaluate("combo") == 100                    # clicks during a scene don't count
    watch(page)
    state = page.evaluate(STATE)
    assert (state["count"], state["mode"], state["waits"]) == (100, "idle", True)
    page.clock.run_for(9000)
    click(page)
    state = page.evaluate(STATE)
    assert (state["count"], state["mode"], state["waits"]) == (101, "fed", True)
    page.clock.run_for(9900)
    assert page.evaluate("combo") == 101
    page.clock.run_for(200)
    state = page.evaluate(STATE)
    assert (state["count"], state["mode"]) == (0, "idle")


@pytest.mark.parametrize("lang", LANGS)
def test_250_and_500(brain, lang):
    page = brain(lang)
    lines = page.evaluate("tapLines[LANG]")
    click_number(page, 250)
    state = page.evaluate(STATE)
    assert state["stage"] and state["hidden"]
    click(page)
    assert page.evaluate("combo") == 250
    assert watch(page) == [lines["grab"][i] for i in (0, 1, 2, 4)]
    state = page.evaluate(STATE)
    assert state == {"count": 250, "mode": "fed", "gear": "helmet", "stage": False, "show": False,
                     "hidden": False, "waits": True}

    click_number(page, 400)
    assert page.evaluate("$('pet').dataset.gear") == "cracked"
    click_number(page, 500)
    assert watch(page) == lines["crash"]
    state = page.evaluate(STATE)
    assert (state["count"], state["gear"], state["stage"]) == (500, "plaster", False)
    page.clock.run_for(10100)
    state = page.evaluate(STATE)
    assert (state["count"], state["mode"], state["gear"]) == (0, "idle", "")


def test_pulling_the_mouse_back(brain):
    page = brain()
    click_number(page, 250)
    page.clock.run_for(2600)                                # it holds the pointer up now
    page.mouse.move(1000, 200)
    assert "OK, you win." in watch(page)


@pytest.mark.parametrize("stop", ["Escape", "blur", "resize"])
def test_anything_that_interrupts_gives_the_mouse_back(brain, stop):
    page = brain()
    for count, moment in ((250, 2600), (500, 300), (500, 2600)):
        click_number(page, count)
        page.clock.run_for(moment)
        assert page.evaluate(STATE)["stage"]
        if stop == "Escape":
            page.keyboard.press("Escape")
        else:
            page.evaluate("name => window.dispatchEvent(new Event(name))", stop)
        state = page.evaluate(STATE)
        assert (state["count"], state["mode"], state["stage"], state["hidden"]) == (count, "fed", False, False)
        assert not page.evaluate("document.documentElement.style.getPropertyValue('--luck-jolt')")
        page.clock.run_for(1500)
        assert page.evaluate(STATE)["waits"]                # and the counter is still there


def test_a_thousand_makes_a_king_of_boredom(brain):
    page = brain("zh-Hans")
    page.evaluate("flags.luck = todayStr(); stampLuck();")
    click_number(page, 1000)
    page.clock.run_for(1000)
    assert page.evaluate(STATE)["show"]
    assert watch(page) == [page.evaluate("tapLines[LANG].bored")]
    state = page.evaluate(STATE)
    assert (state["count"], state["mode"], state["gear"], state["show"]) == (0, "idle", "", False)
    assert page.evaluate("flags.bored === todayStr()")
    assert page.evaluate("$('boredStamp').textContent.trim()") == "KING OF BOREDOM"
    # Both kings on one day: neither stamp covers the other.
    apart = page.evaluate("""() => { const [a, b] = ["luckStamp", "boredStamp"].map(id => $(id).getBoundingClientRect());
        return a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top; }""")
    assert apart
    page.evaluate("async () => { flags.bored = '2020-01-01'; await checkLuck(); }")
    assert page.evaluate("[!!$('luckStamp'), !!$('boredStamp')]") == [True, False]


def test_without_motion_it_only_speaks_and_dresses(brain):
    page = brain(reduced_motion="reduce")
    lines = page.evaluate("tapLines.en")
    for count, gear, said in ((250, "helmet", [lines["grab"][0], lines["grab"][4]]),
                              (500, "plaster", lines["crash"]), (1000, "", [lines["bored"]])):
        click_number(page, count)
        assert not page.evaluate(STATE)["stage"]
        assert watch(page) == said
        state = page.evaluate(STATE)
        assert (state["gear"], state["show"]) == (gear, False)
    assert page.evaluate("[combo, !!$('boredStamp')]") == [0, True]
