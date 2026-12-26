"""A daily or weekly summary comes out bit by bit: while the AI writes it, or when it is there all at once. In a real page,
with a stand-in for the AI and a clock that only moves when told to."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from deskmemory import diary
from deskmemory.draft import Draft
from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

DAY = "2026-11-25"
REPLY = {
    "day": {"day": DAY, "summary": "上午在改春季活动方案 `v3.docx`，核对了 **Harbor Line** 的 2 份报价 🎉👩‍💻。下午和 Dana 开会，确认 40HQ 周五上午装柜，"
                       "随后把会议记录发给了团队，又查了几条航线的船期，还有一份保险文件没有收到。", "activities": [], "open_loops": []},
    "week": {"week_of": "2026-11-23", "done": ["Finished version 3 of the spring campaign plan, within a budget of $48,000",
                                               "Compared quotes from two suppliers and chose Harbor Line"],
             "next": ["Ask Omar for the insurance certificate"]},
}
WORDS = {"day": REPLY["day"]["summary"].replace("**", "").replace("`", ""),
         "week": "本周完成\n· " + "\n· ".join(REPLY["week"]["done"]) + "\n\n下周计划\n· " + REPLY["week"]["next"][0]}
SHOW = {"day": "setPage('today'); showToday('%s')" % DAY, "week": "setPage('week'); showWeek('%s')" % DAY}
BOX = {"day": "[data-sum^=day]", "week": "[data-sum^=week]"}
AGAIN = {"day": "renderToday(todayR, false)", "week": "api('/api/week?d=%s').then(w => renderWeek(w, false))" % DAY}


class Writer:
    model = "demo"

    def __init__(self, task):
        self.reply = json.dumps(REPLY[task], ensure_ascii=False)

    def step(self, *args, **kwargs):
        return {"role": "model", "parts": [{"text": self.reply}]}


@pytest.fixture
def app(browser, tmp_path, monkeypatch):  # noqa: F811
    with _desktop(browser, tmp_path) as (page, api):
        start = datetime.strptime(DAY + " 09:00", "%Y-%m-%d %H:%M").timestamp()
        for n in range(24):                                          # 40 minutes: enough for a weekly report
            api.store.add(ts=start + n * 100, image_path="", dhash=str(n), app="WINWORD.EXE", window_title="Campaign plan.docx - Word",
                          size=(1, 1), text=f"Spring campaign plan, page {n}")
        monkeypatch.setattr(api, "_diary_provider", lambda task: (Writer(task), ""))
        monkeypatch.setattr(api, "_ai_ok", lambda *a: True)
        real = {"/api/today": api.today, "/api/today/summary": api.today_summary, "/api/week": api.week, "/api/week/report": api.week_report}
        page.expose_function("answer", lambda path, day, body: api.edit_week(body) if body else real[path](day))
        page.expose_function("progress", api.summary_progress)
        page.emulate_media(reduced_motion="no-preference")
        page.evaluate(r"""() => {
            window.written = null;                                  // a promise: the AI needs that long
            window.fetch = async (url, opts) => {
                const {pathname: path, searchParams: q} = new URL(url, location);
                if (path === "/api/summary/progress") return Response.json(await progress(q.get("what"), q.get("d")));
                if (/summary$|report$/.test(path)) await written;
                return /^\/api\/(today|week)/.test(path) ? Response.json(await answer(path, q.get("d"), opts.body && JSON.parse(opts.body))) : new Promise(() => {});
            };
            LANG = "zh-Hans"; applyLang();
            let now = 5000, waiting = [];
            performance.now = () => now;
            window.requestAnimationFrame = f => waiting.push(f);
            window.pass = ms => { now += ms; waiting.splice(0).forEach(f => f(now)); };
            // How tall the card is, and where in it every letter is, also those that can't be seen yet.
            window.places = box => {
                const card = box.closest(".card").getBoundingClientRect(), at = [[card.height, 0]];
                const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), r = document.createRange();
                while (walk.nextNode()) for (let i = 0; i < walk.currentNode.data.length; i++) {
                    r.setStart(walk.currentNode, i); r.setEnd(walk.currentNode, i + 1);
                    const b = r.getBoundingClientRect();
                    at.push(/\s/.test(r) ? null : [b.left - card.left, b.top - card.top]);
                }
                return at;
            };
        }""")
        yield page, api


@pytest.fixture
def desk(app):
    return app[0]


@pytest.fixture
def ai(app):
    """The AI writes a summary: ai(what) opens its page, and then .writes(so much of its reply) and .is_done()."""
    page, api = app

    def begin(what):
        reply, draft, box = json.dumps(REPLY[what], ensure_ascii=False), Draft(diary.so_far), page.locator(BOX[what])
        api._drafts[what] = {"day": DAY, "week": REPLY["week"]["week_of"]}[what], draft
        page.evaluate("() => { written = new Promise(done => window.finish = done); }")
        page.evaluate(SHOW[what] + "; 0")                           # don't wait for it
        playwright.expect(box.locator(".thinking")).to_have_count(1)

        def writes(until):
            """Comes back when the page has got it, with the words it knows."""
            draft.hear({"text": reply[len("".join(draft.words)):reply.index(until) if isinstance(until, str) else until]})
            known = page.evaluate("([what, so]) => { const x = document.createElement('p'); x.innerHTML = (what === 'day' ? dayHtml : weekHtml)(so); return x.textContent; }",
                                  [what, draft.so_far()])
            playwright.expect(box).to_have_text(known)
            return known

        def is_done():
            api._drafts.pop(what)
            page.evaluate("finish()")
            playwright.expect(page.locator({"day": "#tAgain", "week": "#wCopy"}[what])).to_have_count(1)
        return SimpleNamespace(box=box, writes=writes, is_done=is_done, draft=draft, shows=lambda: box.inner_text().rstrip("\n"))
    return begin


def half(shown, words):
    """Does it end in the middle of a word?"""
    return shown != words and shown[-1:].isascii() and shown[-1:].isalnum() and words[len(shown)].isascii() and words[len(shown)].isalnum()


@pytest.mark.parametrize("what", ["day", "week"])
def test_a_new_summary_comes_out_bit_by_bit(desk, what):
    words, seen, places, box = WORDS[what], [], [], desk.locator(BOX[what])
    desk.evaluate(SHOW[what])
    box.locator(".caret").wait_for(state="attached")
    for n in range(26):
        seen.append(box.inner_text().rstrip("\n"))
        places.append(box.evaluate("places"))
        assert box.locator(".caret").count() == (n < 25 and seen[-1] != words)
        if n == 9:                                                  # drawn again meanwhile: it goes on from there
            desk.evaluate(AGAIN[what])
        desk.evaluate("pass(100)")
    assert all(words.startswith(x) and not half(x, words) for x in seen), seen
    assert [len(x) for x in seen] == sorted(len(x) for x in seen)
    assert len(seen[0]) < 6 and len(set(seen)) > 12 and len(seen[10]) < len(words) and seen[-1] == words
    for at in places:                                               # nothing moves meanwhile
        assert max(abs(a[i] - b[i]) for a, b in zip(at, places[-1], strict=True) if a and b for i in (0, 1)) < 1
    assert not box.locator("span").count()

    desk.evaluate(SHOW["week" if what == "day" else "day"])         # come back later: it is simply there
    desk.evaluate(SHOW[what])
    playwright.expect(box).to_have_text(words, use_inner_text=True)
    assert not box.locator("span").count()


def test_what_is_shown_at_once(desk):
    """The numbers of the day (not from the AI), your own version of a report, and everything with reduced motion."""
    expect, box = playwright.expect, desk.locator(BOX["week"])
    desk.evaluate(SHOW["week"])
    box.locator(".caret").wait_for(state="attached")
    desk.click("#wEdit")                                            # in the middle of it
    assert desk.input_value("#wText") == WORDS["week"]
    desk.evaluate("pass(3000)")
    desk.click("#wCancel")
    expect(box).to_have_text(WORDS["week"], use_inner_text=True)
    assert not box.locator("span").count()
    desk.click("#wEdit")
    desk.fill("#wText", "My own words")
    desk.click("#wSave")
    expect(desk.locator("aside .card")).to_have_text("My own words")
    assert not box.count()

    desk.emulate_media(reduced_motion="reduce")
    desk.evaluate(SHOW["day"])
    box = desk.locator(BOX["day"])
    expect(box).to_have_text(WORDS["day"], use_inner_text=True)
    assert not box.locator("span").count()


@pytest.mark.parametrize("what", ["day", "week"])
def test_words_appear_while_the_ai_writes_them(desk, ai, what):
    words, seen, now = WORDS[what], [""], ai(what)
    for until in (45, 60, 61, 80, 100, 125, 145):
        known = now.writes(until)
        assert words.startswith(known) and not half(known, words)
        for n in range(4):
            seen.append(now.shows())
            assert known.startswith(seen[-1]) and seen[-1].startswith(seen[-2]) and not half(seen[-1], words)
            if n == 2 and until == 100:                             # drawn again meanwhile: it goes on from there
                desk.evaluate({"day": "renderToday(todayR, true)", "week": "showWeek('%s')" % DAY}[what])
                playwright.expect(now.box).to_have_text(known)
            desk.evaluate("pass(60)")
        assert now.box.locator(".caret").count() == 1               # there is more to come
        places = now.box.evaluate("places")
    desk.evaluate("pass(2000)")
    assert now.shows() == known and now.box.locator(".caret").count() == 1

    now.writes('"activities"' if what == "day" else 500)
    after = now.box.evaluate("places")
    assert all(max(abs(a[i] - b[i]) for i in (0, 1)) < 1 for a, b in zip(places[1:len(known)], after[1:]) if a and b)      # nothing moves
    desk.evaluate("pass(2000)")
    if what == "day":                                               # the AI goes on with the names of the activities
        assert now.shows() == words and not now.box.locator("span").count()
    shown = now.shows()
    now.is_done()
    assert now.shows().startswith(shown)                            # it doesn't begin again
    desk.evaluate("pass(2000)")
    assert now.shows() == words and not now.box.locator("span").count()


def test_the_rest_comes_when_the_summary_is_there(desk, ai):
    """The AI was faster than the page asks."""
    now = ai("week")
    known = now.writes('Compared')
    desk.evaluate("pass(3000)")
    assert now.shows() == known
    now.is_done()
    seen = [now.shows()]
    while seen[-1] != WORDS["week"] and len(seen) < 30:
        desk.evaluate("pass(50)")
        seen.append(now.shows())
    assert seen[0].startswith(known) and 5 < len(seen) < 30 and seen == sorted(seen, key=len)
    assert not now.box.locator("span").count()


def test_a_summary_that_begins_again(desk, ai, monkeypatch):
    now = ai("day")
    now.writes(100)
    desk.evaluate("pass(3000)")
    assert len(now.shows()) > 20
    now.draft.hear({"again": True})                                 # a mistake, or a lost connection
    playwright.expect(now.box.locator(".thinking")).to_have_count(1)
    now.writes(100)
    assert len(now.shows()) < 6

    monkeypatch.setattr(Writer, "step", lambda *_, **__: {"parts": []})
    desk.evaluate("pass(3000)")
    desk.evaluate("finish()")                                       # and then it fails
    playwright.expect(desk.locator("#tRetry")).to_be_visible()
    assert not now.box.count() and desk.evaluate("Object.keys(typed)") == []


def test_leaving_the_page_while_the_ai_writes(desk, ai):
    now, expect = ai("day"), playwright.expect
    known = now.writes(100)
    desk.evaluate(SHOW["week"] + "; 0")
    expect(now.box).to_have_count(0)
    desk.evaluate("pass(4000)")
    desk.evaluate(SHOW["day"])
    expect(now.box).to_have_text(known)
    assert now.shows() == known and now.box.locator(".caret").count() == 1
    desk.evaluate(SHOW["week"] + "; 0")
    expect(now.box).to_have_count(0)
    now.draft.over = True
    desk.evaluate("finish()")                                       # it gets ready while the page isn't open: it is simply there then
    desk.wait_for_function("() => !writingDay['%s']" % DAY)         # as a function: the page doesn't allow eval
    desk.evaluate(SHOW["day"])
    expect(now.box).to_have_text(WORDS["day"], use_inner_text=True)
    assert not now.box.locator("span").count()
