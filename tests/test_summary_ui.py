"""A daily or weekly summary comes out bit by bit when the AI has just written it. In a real page, with a stand-in
for the AI and a clock that only moves when told to."""
import json
from datetime import datetime

import pytest

from test_chat_ui_memory import _desktop
from test_phone_ui import browser, playwright  # noqa: F401

DAY = "2026-11-25"
REPLY = {
    "day": {"day": DAY, "activities": [], "open_loops": [],
            "summary": "上午在改春季活动方案 `v3.docx`，核对了 **Harbor Line** 的 2 份报价 🎉👩‍💻。下午和 Dana 开会，确认 40HQ 周五上午装柜，"
                       "随后把会议记录发给了团队，又查了几条航线的船期，还有一份保险文件没有收到。"},
    "week": {"week_of": "2026-11-23", "done": ["Finished version 3 of the spring campaign plan, within a budget of $48,000",
                                               "Compared quotes from two suppliers and chose Harbor Line"],
             "next": ["Ask Omar for the insurance certificate"]},
}
WORDS = {"day": REPLY["day"]["summary"].replace("**", "").replace("`", ""),
         "week": "本周完成\n· " + "\n· ".join(REPLY["week"]["done"]) + "\n\n下周计划\n· " + REPLY["week"]["next"][0]}
SHOW = {"day": "setPage('today'); showToday('%s')" % DAY, "week": "setPage('week'); showWeek('%s')" % DAY}
AGAIN = {"day": "renderToday(todayR, false)", "week": "api('/api/week?d=%s').then(w => renderWeek(w, false))" % DAY}


class Writer:
    model = "demo"

    def __init__(self, task):
        self.reply = json.dumps(REPLY[task], ensure_ascii=False)

    def step(self, *args, **kwargs):
        return {"role": "model", "parts": [{"text": self.reply}]}


@pytest.fixture
def desk(browser, tmp_path, monkeypatch):  # noqa: F811
    with _desktop(browser, tmp_path) as (page, api):
        start = datetime.strptime(DAY + " 09:00", "%Y-%m-%d %H:%M").timestamp()
        for n in range(24):                                          # 40 minutes: enough for a weekly report
            api.store.add(ts=start + n * 100, image_path="", dhash=str(n), app="WINWORD.EXE", window_title="Campaign plan.docx - Word",
                          size=(1, 1), text=f"Spring campaign plan, page {n}")
        monkeypatch.setattr(api, "_diary_provider", lambda task: (Writer(task), ""))
        monkeypatch.setattr(api, "_ai_ok", lambda: True)
        real = {"/api/today": api.today, "/api/today/summary": api.today_summary, "/api/week": api.week, "/api/week/report": api.week_report}
        page.expose_function("answer", lambda path, day, body: api.edit_week(body) if body else real[path](day))
        page.emulate_media(reduced_motion="no-preference")
        page.evaluate(r"""() => {
            window.fetch = async (url, opts) => {
                const [path, day] = url.split("?d=");
                return /^\/api\/(today|week)/.test(path) ? Response.json(await answer(path, day, opts.body && JSON.parse(opts.body))) : new Promise(() => {});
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
        yield page


def half(shown, words):
    """Does it end in the middle of a word?"""
    return shown != words and shown[-1:].isascii() and shown[-1:].isalnum() and words[len(shown)].isascii() and words[len(shown)].isalnum()


@pytest.mark.parametrize("what,box", [("day", "#tSum"), ("week", "#wSum")])
def test_a_new_summary_comes_out_bit_by_bit(desk, what, box):
    words, seen, places, box = WORDS[what], [], [], desk.locator(box)
    desk.evaluate(SHOW[what])
    box.wait_for(state="attached")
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
    expect, box = playwright.expect, desk.locator("#wSum")
    desk.evaluate(SHOW["week"])
    box.wait_for(state="attached")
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
    box = desk.locator("#tSum")
    expect(box).to_have_text(WORDS["day"], use_inner_text=True)
    assert not box.locator("span").count()
