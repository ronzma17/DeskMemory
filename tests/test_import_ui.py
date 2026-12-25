"""The import window: nothing is saved until you confirm, and pages you left don't come back."""
import re
import time
from pathlib import Path

import pytest

from deskmemory import web
from deskmemory.store import Store
from test_found_ui import page  # noqa: F401
from test_phone_ui import browser  # noqa: F401

SETUP = """(lang) => { LANG = lang; window.sent = []; window.answers = {}; window.opened = [];
    settings = {...settings, capture_supported: true, capture_enabled: true};
    api = async (path, body) => { if (!["/api/import", "/api/system/open"].includes(path)) return {};
        sent.push([path, body]); const r = answers[body?.action];
        if (r instanceof Error) throw r; return typeof r === "function" ? r(body) : r ?? {}; };
    openExternal = (url) => opened.push(url); welcoming = false;
    Object.defineProperty(navigator, "clipboard", {configurable: true, value: {writeText: async x => { window.copied = x; }}});
    document.body.className = ""; importHub(); }"""
ITEMS = [{"text": "Has a cat <img src=x onerror=boom()>", "kind": "me", "source_date": "2025-11-02", "have": False},
         {"text": "Short answers", "kind": "preference", "source_date": "", "have": False},
         {"text": "Speaks Spanish", "kind": "me", "source_date": "", "have": True},
         {"text": "Site password: [SECRET]", "kind": "other", "source_date": "", "have": False, "cut": True}]


def test_every_sentence_is_in_all_three_languages():
    html = (Path(web.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    block = html[html.index("const IMPORT_TEXT = {"):html.index("Object.entries(IMPORT_TEXT)")]
    keys = [re.findall(r"^    (\w+): ", part, re.M) for part in re.split(r'^  "(?:en|zh-Hans|zh-Hant)": \{', block, flags=re.M)[1:]]
    assert len(keys) == 3 and keys[0] == keys[1] == keys[2] and len(set(keys[0])) == len(keys[0]) > 50


@pytest.mark.parametrize("lang, title, save", [("en", "Memories found: 4", "Import 2"),
                                               ("zh-Hans", "找到 4 条记忆", "导入 2 条"), ("zh-Hant", "找到 4 項記憶", "匯入 2 項")])
def test_from_another_ai_to_saved(page, lang, title, save):  # noqa: F811
    page.evaluate(SETUP, lang)
    page.evaluate("items => { answers.clipboard = {items: []}; window.found = {items, removed: 1}; }", ITEMS)
    page.click("[data-do=ai]")
    page.wait_for_timeout(1500)
    assert not page.evaluate("sent.some(x => x[1].action === 'clipboard')")     # not looked at yet
    page.click('[data-ai="chatgpt"]')
    assert page.evaluate("[copied === t('imPrompt'), opened]") == [True, ["https://chatgpt.com/"]]
    page.wait_for_function("() => sent.some(x => x[1].action === 'clipboard')")
    page.evaluate("answers.clipboard = found")
    page.wait_for_selector(".imitem")
    assert page.inner_text(".imbox h1") == title and page.inner_text("#imSave") == save
    assert page.locator(".imitem img").count() == 0
    assert not page.evaluate("sent.some(x => x[1].action === 'memories')")
    page.locator("#imx1").fill("Very short answers")
    page.evaluate("() => { answers.memories = b => ({import_id: 'ab', added: b.items.length}); }")
    page.click("#imSave")
    page.wait_for_selector(".say.tl")
    asked = page.evaluate("sent.filter(x => x[1].action === 'memories').map(x => x[1])")
    assert len(asked) == 1 and asked[0]["source"] == "chatgpt"
    assert [x["text"] for x in asked[0]["items"]] == [ITEMS[0]["text"], "Very short answers"]
    assert not page.evaluate("$('modal').classList.contains('on')")
    page.click(".say.tl button")
    page.wait_for_function("() => sent.some(x => x[1].action === 'undo' && x[1].import_id === 'ab')")


def test_the_rest_of_a_long_answer_joins_what_is_there(page):  # noqa: F811
    page.evaluate(SETUP, "zh-Hans")
    fact = lambda text, **kw: {"text": text, "kind": "me", "source_date": "", "have": False, **kw}      # noqa: E731
    first = {"items": [fact("住在杭州"), fact("养猫"), fact("在一家做户")], "removed": 0, "more": True}
    page.evaluate("r => { answers.clipboard = r; importAI(); }", first)
    page.click('[data-ai="other"]')
    page.wait_for_selector(".imrest")
    page.locator("#imx0").fill("住在杭州滨江")
    page.locator('[data-i="1"]').uncheck()
    page.evaluate("n => { sent = []; }", 0)
    page.wait_for_function("() => sent.some(x => x[1].action === 'clipboard')")          # still the same part: nothing moves
    assert page.inner_text(".imbox h1") == "找到 3 条记忆"
    page.evaluate("r => { answers.clipboard = r; }", {"items": [fact("在一家做户外服装的公司上班"), fact("养猫"), fact("密码：[SECRET]", cut=1)],
                                                      "removed": 1, "more": False})
    page.wait_for_function("() => !document.querySelector('.imrest')")
    assert page.inner_text(".imbox h1") == "找到 4 条记忆" and page.inner_text("#imSave") == "导入 2 条"
    assert page.locator(".imitem [contenteditable]").all_inner_texts() == ["住在杭州滨江", "养猫", "在一家做户外服装的公司上班", "密码：[SECRET]"]
    assert page.locator(".imitem input").evaluate_all("x => x.map(b => b.checked)") == [True, False, True, False]
    page.evaluate("() => { sent = []; answers.memories = b => ({import_id: 'ab', added: b.items.length}); }")
    page.wait_for_timeout(1500)
    assert not page.evaluate("sent.length")                                             # it has everything: no more looking
    page.click("#imSave")
    page.wait_for_function("() => sent.some(x => x[1].action === 'memories')")
    assert [x["text"] for x in page.evaluate("sent[0][1].items")] == ["住在杭州滨江", "在一家做户外服装的公司上班"]


def test_closing_stops_looking_at_the_clipboard(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    page.evaluate("answers.clipboard = {items: []}")
    page.click("[data-do=ai]")
    page.click('[data-ai="other"]')
    page.wait_for_function("() => sent.length > 0")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    n = page.evaluate("sent.length")
    page.wait_for_timeout(2700)
    assert page.evaluate("[sent.length, opened.length]") == [n, 0]


def test_a_failed_save_is_taken_back(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    page.evaluate("""() => { const items = Array.from({length: 150}, (_, i) => ({text: 'n' + i, kind: 'other', source_date: '', have: false}));
        let n = 0; answers.memories = () => { if (n++) throw new Error('x'); return {import_id: 'cd', added: 100}; };
        importPreview({items, removed: 0}, 'other'); }""")
    page.click("#imSave")
    page.wait_for_function("() => sent.some(x => x[1].action === 'undo' && x[1].import_id === 'cd')")
    page.wait_for_function("() => !$('imSave').disabled")


CARD = """() => { delete PREFS.importOff; imState = {offer: ["apple"], connected: {}, job: {}}; importClose(); $("x")?.remove();
    document.body.insertAdjacentHTML("beforeend", '<div id="x" style="position:fixed;inset:0;z-index:9999">' + importCard() + '</div>'); wireImportCard(); }"""
DONE = {"since": 5, "at": 5, "state": "ok", "denied": [], "todos": 33, "events": 58}


def state(page, **kw):  # noqa: F811
    page.evaluate("s => { window.server = {offer: ['apple'], connected: {}, job: {}, ...s}; answers.sources = () => server; }", kw)


@pytest.mark.parametrize("lang, title, note", [
    ("en", "Imported reminders: 33, events: 58", "New ones are added automatically"),
    ("zh-Hans", "已导入 33 条提醒事项、58 个日程", "以后有新的，会自动更新"), ("zh-Hant", "已匯入 33 項提醒事項、58 個行程", "以後有新的，會自動更新")])
def test_one_click_on_a_mac(page, lang, title, note):  # noqa: F811
    page.evaluate(SETUP, lang)
    state(page)
    page.evaluate(CARD)
    page.evaluate("""done => { answers.connect = b => { server.job = {source: b.source, running: true, state: ''};
        setTimeout(() => { server.connected = {apple: done}; server.job = {source: b.source, running: false, state: 'ok'}; }, 300); return server; }; }""", DONE)
    page.click("#imCard .dark")
    assert page.locator("#imCard button").count() == 0                                   # nothing more to click
    page.wait_for_function("() => !imState.job.running && $('imCard').querySelector('button')")
    assert [page.inner_text("#imCard b"), page.inner_text("#imCard .meta")] == [title, note]
    assert page.evaluate("sent.filter(x => x[1].action === 'connect').map(x => x[1].source)") == ["apple"]
    page.evaluate("() => { answers.undo = () => { server.connected = {}; return {...server, kept: 2}; }; }")
    page.locator("#imCard button").last.click()
    page.wait_for_function("() => $('imCard').querySelector('.dark')")
    assert page.evaluate("sent.at(-1)[1]") == {"action": "undo", "source": "apple"}


def test_the_card_says_what_is_missing(page):  # noqa: F811
    page.evaluate(SETUP, "zh-Hans")
    state(page, job={"source": "apple", "running": False, "state": "denied"})
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').querySelectorAll('button').length === 3")
    page.click("#imCard button >> nth=0")
    assert "权限" in page.inner_text("#imCard .meta") and page.evaluate("sent.at(-1)") == ["/api/system/open", {"what": "mac_reminders"}]
    state(page, connected={"apple": {**DONE, "denied": ["calendar"], "events": 0}})
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').innerText.includes('33')")
    page.click("#imCard button >> nth=0")
    assert page.inner_text("#imCard .meta") == "日历没有导入，需要在系统设置里允许。"
    assert page.evaluate("sent.at(-1)[1]") == {"what": "mac_calendar"}


def test_the_window_offers_only_what_works(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    rows = lambda: page.locator(".imsrc b").all_inner_texts()  # noqa: E731
    assert rows() == ["Memories from other AIs"]                                          # Windows, no Microsoft or iPhone yet
    state(page, offer=["microsoft"])
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=microsoft]")
    page.evaluate("() => { answers.connect = b => (server.job = {source: b.source, running: false, state: 'denied'}, server); }")
    page.click("[data-what=microsoft]")
    page.wait_for_function("() => $('modalBody').innerText.includes('Sign-in didn’t finish')")
    # signed in, but Microsoft doesn't let us read: say what is missing
    both = ["reminders", "calendar"]
    for connected, job, says, login in (
            (None, {"state": "denied", "denied": both}, "Couldn’t read To Do and Outlook calendar in this account.", 1),
            ({**DONE, "denied": ["calendar"], "events": 0}, {"state": "ok"}, "Couldn’t read Outlook calendar in this account.", 0),
            ({**DONE, "denied": ["reminders"], "todos": 0}, {"state": "ok"}, "Couldn’t read To Do in this account.", 0),
            ({**DONE, "state": "denied"}, {}, "Couldn’t read To Do and Outlook calendar in this account.", 1),
            ({**DONE, "state": "signin", "denied": ["calendar"]}, {}, "Sign in again to keep it up to date", 1)):
        state(page, offer=["microsoft"], connected={"microsoft": connected} if connected else {}, job={"source": "microsoft", "running": False, **job})
        page.evaluate("importHub()")
        page.wait_for_function("says => document.querySelector('.imsrc span').innerText === says", arg=says)
        assert page.locator("[data-do=connect]").count() == login
    state(page, offer=["microsoft"], connected={"microsoft": DONE})
    page.evaluate("importHub()")
    page.wait_for_selector("[data-do=stop]")
    page.evaluate("() => { answers.stop = answers.undo = () => (server.connected = {}, server); }")
    page.click("[data-do=stop]")
    page.wait_for_function("() => !document.querySelector('[data-do=stop]')")
    assert page.evaluate("sent.at(-1)[1]") == {"action": "stop", "source": "microsoft"}


SIGN_IN = ["dida", "ticktick", "todoist"]


@pytest.mark.parametrize("lang, note, login, got", [("en", "To-dos", "Sign in", "Updating automatically · Imported to-dos: 12"),
                                                    ("zh-Hans", "待办", "登录", "自动更新中 · 已导入 12 条待办"), ("zh-Hant", "待辦", "登入", "自動更新中 · 已匯入 12 項待辦")])
def test_apps_you_sign_in_to(page, lang, note, login, got):  # noqa: F811
    page.evaluate(SETUP, lang)
    rows = lambda: [x.split("\n") for x in page.locator(".imsrc").all_inner_texts()]  # noqa: E731
    state(page, offer=SIGN_IN)
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=todoist]")
    names = [*(["滴答清单"] if lang == "zh-Hans" else []), "TickTick", "Todoist"]           # 滴答清单 is for mainland China
    assert rows()[:-1] == [[x, note, login] for x in names]
    page.evaluate("() => { answers.connect = b => (server.job = {source: b.source, running: true, state: ''}, server); }")
    page.click("[data-what=todoist]")
    page.wait_for_function("() => document.querySelectorAll('.imsrc .loading, .imsrc .ld').length || !document.querySelector('[data-what=todoist]')")
    assert rows()[-2][1] == page.evaluate("t('imRunMS')") and page.locator("[data-what=todoist]").count() == 0
    page.evaluate("done => { server.connected = {todoist: done}; server.job = {source: 'todoist', running: false, state: 'ok'}; }", {**DONE, "todos": 12, "events": 0})
    page.wait_for_selector("[data-do=undo]")
    assert rows()[-2][1] == got
    state(page, offer=SIGN_IN, connected={"dida": {**DONE, "todos": 1, "events": 0, "state": "signin"}})     # connected: shown in any language
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=dida][data-do=undo]")
    assert rows()[0][:3] == ["滴答清单", page.evaluate("t('imAgainLogin')"), login]
    state(page, offer=["google", *SIGN_IN], connected={"google": {**DONE, "denied": ["calendar"], "events": 0}})
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=google][data-do=undo]")
    assert rows()[0][:3] == ["Google", page.evaluate("t('imMSNo', t('imGoogleCal'))"), login]                # you can still tick that box
    state(page, offer=SIGN_IN, connected={"todoist": {**DONE, "state": "denied"}})
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=todoist][data-do=undo]")
    assert rows()[-2][1] == page.evaluate("t('imMSNo', t('imTodos'))")


def test_the_whole_window_can_be_reached_when_the_app_is_small(page):  # noqa: F811
    page.set_viewport_size({"width": 420, "height": 520})
    page.evaluate(SETUP, "en")
    state(page, offer=["microsoft", "iphone", *SIGN_IN], connected={x: DONE for x in ("microsoft", "iphone", *SIGN_IN)})
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=todoist][data-do=undo]")
    box = page.evaluate("(() => { const r = $('modalBody').getBoundingClientRect(); return [r.top >= 0, r.bottom <= innerHeight, $('modalBody').scrollWidth <= $('modalBody').clientWidth]; })()")
    assert box == [True, True, True]
    page.click("#imClose")
    assert not page.evaluate("$('modal').classList.contains('on')")


def test_the_iphone_shows_once_there_is_an_app_for_it(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    for shows, kw in ((False, {}), (False, {"offer": ["microsoft"]}), (True, {"scan": True}), (True, {"offer": ["microsoft"], "scan": True}),
                      (True, {"offer": ["iphone"]}), (True, {"connected": {"iphone": DONE}})):
        state(page, **{"offer": [], **kw})
        page.evaluate("importHub()")
        page.wait_for_function("() => JSON.stringify(imState) === JSON.stringify(server)")
        assert ("iPhone" in page.locator(".imsrc b").all_inner_texts()) == shows, kw
        assert ("calendar" in page.evaluate("imWhat()")) == (shows or "microsoft" in kw.get("offer", [])), kw


def test_an_iphone_is_scanned_first_then_waited_for(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    row = page.locator(".imsrc").first
    state(page, offer=[], scan=True)
    page.evaluate("() => { phonePage.open = () => opened.push('phone'); importHub(); }")
    page.wait_for_selector("[data-do=phone]")
    assert row.locator("button").all_inner_texts() == ["Scan code"]
    row.locator("button").click()
    assert page.evaluate("[opened, $('modal').classList.contains('on')]") == [["phone"], False]
    state(page, offer=["iphone"])
    page.evaluate("importHub()")
    page.wait_for_selector("[data-what=iphone][data-do=connect]")
    page.evaluate("() => { answers.connect = b => (server.job = {source: b.source, running: true, state: ''}, server); }")
    row.locator("button").click()
    page.wait_for_function("() => imState.offer.length && imState.job.running")
    assert "tap “Import now”" in row.inner_text() and row.locator("button").count() == 0
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').innerText.includes('Now tap once on your iPhone')")
    page.click("#imCard button")                                                         # or something else, meanwhile
    page.evaluate("$('x').remove()")
    page.evaluate("done => { server.connected = {iphone: done}; server.job = {source: 'iphone', running: false, state: 'ok'}; }", DONE)
    page.wait_for_selector("[data-do=stop]")
    assert row.locator("button").all_inner_texts() == ["Stop updating", "Undo"]
    assert row.inner_text().split("\n")[1] == "Updates when you open the iPhone app · Imported reminders: 33, events: 58"
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').innerText.includes('33')")
    # nobody opened it: the button is back. And without the phone: scan it again, or take everything back
    state(page, offer=["iphone"], job={"source": "iphone", "running": False, "state": ""})
    page.evaluate("() => { $('x').remove(); importHub(); }")
    page.wait_for_selector("[data-what=iphone][data-do=connect]")
    state(page, offer=[], connected={"iphone": DONE})
    page.evaluate("importHub()")
    page.wait_for_selector("[data-do=undo]")
    assert row.locator("button").all_inner_texts() == ["Scan code", "Undo"] and "Updates when" not in row.inner_text()


def test_what_came_with_another_computers_backup(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    undo = "() => { answers.undo = () => (server.connected = {}, server); }"
    # a Mac's reminders on Windows: nothing updates them there, but they can be taken back
    state(page, offer=[], connected={"apple": DONE})
    page.evaluate(undo)
    page.evaluate(CARD)
    page.wait_for_function("() => imState.connected.apple")
    assert "33" not in page.inner_text("#imCard")
    page.evaluate("() => { $('x').remove(); importHub(); }")
    page.wait_for_selector("[data-what=apple]")
    row = page.locator(".imsrc").first
    assert row.locator("button").all_inner_texts() == ["Undo"] and "33" in row.inner_text() and "Updating" not in row.inner_text()
    row.locator("button").click()
    page.wait_for_function("() => !document.querySelector('[data-what=apple]')")
    assert page.evaluate("sent.at(-1)[1]") == {"action": "undo", "source": "apple"}
    # on another Mac: one more click, because that Mac has to ask you first
    state(page, connected={"apple": {**DONE, "state": "ask"}})
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').innerText.includes('33')")
    assert page.inner_text("#imCard .meta") == "Not allowed on this Mac yet. Import again to keep it up to date."
    page.locator("#imCard button").first.click()
    page.wait_for_function("() => sent.some(x => x[1].action === 'connect' && x[1].source === 'apple')")


def test_waiting_survives_the_app_lock(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    state(page, offer=["microsoft"], job={"source": "microsoft", "running": True, "state": ""})
    page.evaluate(CARD)
    page.wait_for_function("() => $('imCard').innerText.includes('Sign in in your browser')")
    page.evaluate("() => { answers.sources = () => new Promise(() => {}); }")              # locked: that answer never comes
    page.wait_for_timeout(900)
    state(page, offer=["microsoft"], connected={"microsoft": DONE}, job={"source": "microsoft", "running": True, "state": ""})
    page.evaluate(CARD)
    page.evaluate("server.job = {source: 'microsoft', running: false, state: 'ok'}")
    page.wait_for_function("() => $('imCard').innerText.includes('33')")


EVENTS = [{"title": "Trip <img src=x onerror=boom()>", "place": "", "url": "", "calendar": "Home", "color": "#34a853", "all_day": True,
           "from": "2026-12-24", "to": "2026-12-26", "time": "", "end": ""},
          {"title": "Standup", "place": "Room 5", "url": "https://www.example.com/m?a=1&b=2", "calendar": "Work", "color": "", "all_day": False,
           "from": "2026-12-24", "to": "2026-12-24", "time": "09:30", "end": "10:00"},
          {"title": "Third", "place": "", "url": "", "calendar": "", "color": "", "all_day": False, "from": "2026-12-24", "to": "2026-12-24", "time": "11:00", "end": ""}]


def test_events_are_in_the_month_the_day_and_the_search(page):  # noqa: F811
    page.set_viewport_size({"width": 1100, "height": 800})
    page.evaluate(SETUP, "en")
    page.evaluate("""events => { importClose(); window.asked = []; const before = api;
        api = async (path, body) => { if (!path.startsWith('/api/events')) return before(path, body); asked.push(path); return {events}; };
        const o = {day: '2026-12-20', id: 'a', who: '', text: 'Pay rent', status: 'open', due: '2026-12-24', time: '10:00', by: 'you', priority: 0, tags: [], subtasks: [], attachments: [], added: 1};
        loopData = {open: [o], done: [], archived: [], suggestions: [], ignored: [], lists: []};
        setPage('todos'); todoView = 'calendar'; tdDay = ''; tdMonth = '2026-12-01'; renderTodos(); }""", EVENTS)
    page.wait_for_selector(".tdEvent[data-cal-day]")
    cell = page.locator(".tdCell", has=page.locator("[data-cal-day='2026-12-24'].tdDate"))
    assert [" ".join(x.split()) for x in cell.locator(".tdEvent").all_inner_texts()] == ["Trip <img src=x onerror=boom()>", "09:30 Standup"]
    assert "+2" in cell.inner_text() and page.locator(".tdGrid img").count() == 0
    page.locator(".tdEvent[data-cal-day='2026-12-24']").first.click()
    assert page.locator(".evrow").count() == 3 and page.locator(".rrow").count() == 1
    assert page.inner_text(".rtop .meta") == "4 item(s)"
    page.click(".evrow .sbtn")
    assert page.evaluate("opened") == ["https://www.example.com/m?a=1&b=2"]
    page.evaluate("() => { $('rqIn').value = 'half a sentence'; tdEvents.list = []; tdLoadEvents(true); }")
    page.wait_for_timeout(200)
    assert page.locator(".evrow").count() == 3 and page.input_value("#rqIn") == "half a sentence"     # typing isn't disturbed
    assert set(page.evaluate("asked")) == {"/api/events?from=2026-11-24&to=2027-01-14"}
    page.click("#tdListMode")
    page.fill("#tdQ", "stand&up")
    page.wait_for_function("() => asked.at(-1) === '/api/events?q=stand%26up'")
    page.wait_for_selector("#tdEvents .evrow")
    assert page.evaluate("dueDay('2026-12-24')") in page.locator(".evrow").nth(1).inner_text() and page.evaluate("document.activeElement.id") == "tdQ"


def test_it_only_names_what_this_computer_can_bring_in(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<p id=says></p>')")
    for offer, what in (([], "Memories from other AIs"), (["todoist"], "To-dos and memories from other AIs"),
                        (["microsoft"], "To-dos, calendar, and memories from other AIs"), (["apple"], "Reminders, calendar, and memories from other AIs")):
        state(page, offer=offer)
        page.evaluate("importHub(); imSayWhat('says')")
        page.wait_for_function("what => $('says').textContent === what", arg=what)
        assert page.inner_text("#modalBody .meta") == page.evaluate("k => t(k)", "imPick" if offer else "imSafe")


@pytest.mark.parametrize("lang, width", [("en", 420), ("en", 1100), ("zh-Hans", 1100), ("zh-Hant", 420)])
def test_how_to_import(page, lang, width):  # noqa: F811
    page.set_viewport_size({"width": width, "height": 700})
    page.evaluate(SETUP, lang)
    state(page, offer=["apple", "microsoft", "ticktick"], scan=True)
    page.evaluate("importHub()")
    page.wait_for_function("() => JSON.stringify(imState) === JSON.stringify(server)")
    page.click("#imGuide")
    words = page.evaluate("Object.fromEntries(['imOne', 'imAllow', 'imLogin', 'imAgree', 'copy'].map(k => [k, t(k)]))")
    tapped = {"apple": [words["imOne"], words["imAllow"]], "microsoft": [words["imLogin"], words["imAgree"]], "ticktick": [words["imLogin"], words["imAgree"]],
              "iphone": [words["imOne"]], "ai": ["ChatGPT", "\u2191", words["copy"]]}
    apps = page.evaluate("[...document.querySelectorAll('[data-app]')].map(x => x.dataset.app)")
    assert sorted(apps) == sorted(tapped)
    for app in apps:
        page.click(f'[data-app="{app}"]')
        assert page.get_attribute(f'[data-app="{app}"]', "aria-pressed") == "true" and page.locator(".imshots > li").count() == 3
        assert page.locator(".impic .k.d").all_inner_texts() == tapped[app]             # the words on the real buttons
        assert page.locator(".impic .day").count() == (app in ("apple", "microsoft", "iphone"))     # TickTick only has to-dos
        assert page.evaluate("""() => { const inside = (a, b) => a.left >= b.left && a.right <= b.right && a.top >= b.top && a.bottom <= b.bottom;
            const box = $('modalBody'), pictures = [...document.querySelectorAll('.impic')];
            return [box.scrollWidth <= box.clientWidth, box.getBoundingClientRect().bottom <= innerHeight, inside($('imNow').getBoundingClientRect(), box.getBoundingClientRect()),
                pictures.every(p => [...p.querySelectorAll('.w,.k,.p')].every(x => inside(x.getBoundingClientRect(), p.getBoundingClientRect())))]; }""") == [True] * 4, app
    assert page.locator(".imfaq details").count() == 5 and "Mac" in page.locator(".imfaq p").last.text_content()
    page.click("#imBack")
    assert page.locator("#imHub").count() == 1


def test_the_tutorial_starts_it(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    state(page, offer=["apple"], scan=True)
    page.evaluate("""async () => { await imLoad(); phonePage.open = () => { window.phone = true; };
        answers.connect = b => (server.job = {source: b.source, running: true, state: ''}, server); importGuide('iphone'); }""")
    page.click("#imNow")
    assert page.evaluate("[phone, $('modal').classList.contains('on')]") == [True, False]                  # the page with the code
    page.evaluate("importGuide('ai')")
    page.click("#imNow")
    assert page.locator("[data-ai]").count() == 4 and page.locator("[aria-pressed=true]").count() == 0
    page.evaluate("importGuide('apple')")
    page.click("#imNow")
    assert page.locator("#imHub").count() == 1 and page.evaluate("sent.filter(x => x[1].action === 'connect').map(x => x[1].source)") == ["apple"]
    state(page, connected={"apple": DONE})
    page.wait_for_selector("[data-do=undo]")
    page.evaluate("importGuide()")
    page.click("#imNow")                                                                                   # it's here already: only shown
    page.wait_for_selector("[data-do=undo]")
    assert page.evaluate("sent.filter(x => x[1].action === 'connect').length") == 1


def test_the_tutorial_is_the_first_answer_in_help(page):  # noqa: F811
    page.set_viewport_size({"width": 1100, "height": 800})
    page.evaluate(SETUP, "en")
    state(page, offer=[])
    page.evaluate("() => { importClose(); setPage('set:help'); showHelp(); }")
    page.wait_for_function("() => $('imHelp').textContent.startsWith('Memories from other AIs: choose')")
    page.locator("main details summary").first.click()
    page.click("#imHelpGo")
    assert page.locator("[data-app]").all_inner_texts() == ["Memories from other AIs"]
    assert page.locator(".imfaq details").count() == 4 and "Stop" not in page.locator(".imfaq").text_content()
    assert page.inner_text("#imBack") == "Close"
    page.click("#imBack")
    assert not page.evaluate("$('modal').classList.contains('on')")


def test_new_users_hear_about_it_right_after_the_welcome(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    page.evaluate("() => { importClose(); me = null; const after = setTimeout; window.setTimeout = (f, ms) => after(f, ms === 900 ? 0 : ms); }")
    state(page, offer=["apple", "microsoft", "todoist"])
    hello = lambda: (page.wait_for_timeout(150), page.locator(".imhi").count())[1]  # noqa: E731
    page.evaluate("endWelcome()")
    assert hello() == 0                                                                      # the app was opened before
    page.evaluate("() => { justWelcomed = true; $('modalBody').textContent = 'something else'; $('modal').classList.add('on'); endWelcome(); }")
    assert hello() == 0
    page.evaluate("() => { $('modal').classList.remove('on'); me = {memory: {by: 'Old PC'}}; endWelcome(); }")
    assert hello() == 0                                                                      # that one comes along by itself
    page.evaluate("() => { me = null; endWelcome(); }")
    page.wait_for_selector(".imhi")
    assert page.locator("[data-go]").all_inner_texts() == ["Import now", "Microsoft To Do", "Outlook", "Todoist", "ChatGPT", "Claude", "Gemini", "Other"]
    page.click("#imGuide")
    page.click("#imBack")
    page.click("text=Claude")
    page.wait_for_function("() => opened.length")
    assert page.evaluate("[opened, copied === t('imPrompt'), document.querySelector('[data-ai=claude]').getAttribute('aria-pressed')]") == [["https://claude.ai/new"], True, "true"]
    page.evaluate("() => { answers.connect = b => (server.job = {source: b.source, running: true, state: ''}, server); importHello(); }")
    page.click("text=Outlook")
    assert page.evaluate("sent.at(-1)[1]") == {"action": "connect", "source": "microsoft"} and page.locator("#imHub").count() == 1
    page.evaluate("importHello()")
    page.click("#imClose")
    assert not page.evaluate("$('modal').classList.contains('on')")


@pytest.mark.parametrize("lang, title", [("en", "No need to start from scratch"), ("zh-Hans", "不用从头开始"), ("zh-Hant", "不用從頭開始")])
def test_the_first_window_fits(page, lang, title):  # noqa: F811
    page.evaluate(SETUP, lang)
    for offer in ([], ["apple", "microsoft", "iphone", "dida", "ticktick", "todoist"]):
        state(page, offer=offer)
        page.evaluate("async () => { await imLoad(); importHello(); }")
        assert page.inner_text("#modalBody h1") == title and page.locator("[data-go]").count() == (4 if not offer else 11 if lang == "zh-Hans" else 10)
        assert page.locator(".imh").count() == (2 if offer else 1)
        assert page.evaluate("(() => { const b = $('modalBody'), r = b.getBoundingClientRect(); return b.scrollWidth <= b.clientWidth && r.top >= 0 && r.bottom <= innerHeight; })()")


def test_an_empty_list_offers_to_bring_yours(page):  # noqa: F811
    page.set_viewport_size({"width": 1100, "height": 800})
    page.evaluate(SETUP, "en")
    page.evaluate("""() => { importClose(); window.loops = {open: [], done: [], archived: [], suggestions: [], ignored: [], lists: []}; const before = api;
        api = async (path, body) => path === '/api/loops' ? structuredClone(loops) : before(path, body);
        window.show = async (view) => { todoView = view; await showTodos(); }; setPage('todos'); }""")
    state(page, offer=[])
    page.evaluate("show('today')")
    page.wait_for_timeout(200)
    assert page.locator(".fempty").count() == 1 and page.locator("#tdImport").count() == 0       # no app on this computer has to-dos for us
    state(page, offer=["microsoft"])
    page.evaluate("show('today')")
    page.wait_for_selector("#tdImport")                                                          # found out while the list was open
    page.evaluate("show('flag')")
    assert page.locator("#tdImport").count() == 0
    page.evaluate("show('all')")
    page.click("#tdImport")
    assert page.locator("#imHub").count() == 1
    page.evaluate("""() => { importClose(); loops.done = [{day: '2026-12-20', id: 'a', who: '', text: 'Pay rent', status: 'done', due: '', time: '', by: 'you', priority: 0,
        tags: [], subtasks: [], attachments: [], added: 1, done_at: 1}]; }""")
    page.evaluate("show('today')")
    assert page.locator("#tdImport").count() == 0                                                # you know your way around


def test_the_card_stays_away_once_dismissed(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    assert page.evaluate("""() => { delete PREFS.importOff; document.body.innerHTML = '<div id="x">' + importCard() + '</div>'; wireImportCard();
        $("imCard").querySelectorAll("button")[1].click(); return [document.querySelectorAll('.imcard').length, importCard(), pref('importOff', false)]; }""") == [0, "", True]


# ---- its window is closed: the little speaker goes on with it ----
@pytest.fixture
def spoken(page, tmp_path):  # noqa: F811
    """The page with the real code behind it for the speaker's notes and for importing."""
    store = Store(tmp_path / "notes.db", bytes(range(32)), threads=True)
    app = web.Api(store, tmp_path)
    app.memory.close()                                                                 # nothing goes on in the background here
    page.set_viewport_size({"width": 1100, "height": 800})
    page.expose_function("behind", lambda path, body: app.import_data(body) if path == "/api/import" else {} if path != "/api/notices"
                         else app.notice_op(body) if body else app.notices())
    page.evaluate(SETUP, "zh-Hans")
    page.evaluate("""() => { importClose(); me = {signed_in: true, user: "fixture", plan: "pro"}; renderAccount(); popReady = true;
        api = (path, body) => behind(path, body ?? null); }""")
    yield page
    store.close()


def welcome(page):  # noqa: F811
    page.evaluate("importWelcome()")
    page.wait_for_selector(".imhi")
    page.wait_for_function("() => $('bellBtn').classList.contains('hasnew')")


@pytest.mark.parametrize("lang, words", [
    ("en", ["No need to start from scratch", "Memories from other AIs can come with you.", "Open settings", "Not now"]),
    ("zh-Hans", ["不用从头开始", "其他 AI 的记忆都可以带过来。", "去设置", "以后再说"]),
    ("zh-Hant", ["不用從頭開始", "其他 AI 的記憶都可以帶過來。", "去設定", "以後再說"])])
def test_the_window_goes_on_in_the_speaker(spoken, lang, words):
    spoken.evaluate("l => { LANG = l; }", lang)
    welcome(spoken)
    spoken.evaluate("loadNotices()")
    assert spoken.locator("#wkPop").count() == 0                                       # not beside its own window
    spoken.click("#imClose")
    spoken.wait_for_selector("#wkPop")
    assert [x for x in spoken.inner_text("#wkPop").split("\n") if x.strip()] == words
    spoken.evaluate("$('wkPop').remove()")
    spoken.evaluate("loadNotices()")
    assert spoken.locator("#wkPop").count() == 0 and spoken.locator("#bellBtn.hasnew").count() == 1          # once, then the dot stays
    spoken.click("#bellBtn")
    assert [x for x in spoken.inner_text("#npanel .ni").split("\n") if x.strip()][:2] == words[:2]
    assert spoken.locator("#npanel .ni button").all_inner_texts() == words[2:]


@pytest.mark.parametrize("where", ["bubble", "list"])
def test_later_in_the_speaker_and_once_more(spoken, where):
    spoken.evaluate("() => { delete PREFS.importOff; document.querySelector('main').innerHTML = importCard(); wireImportCard(); }")
    welcome(spoken)
    spoken.keyboard.press("Escape")
    spoken.wait_for_selector("#wkPop")
    if where == "bubble":
        spoken.click("#wkPop [data-later]")
    else:
        spoken.click("#bellBtn")
        spoken.click("#npanel [data-later]")
        assert spoken.locator("#npanel").count() == 1 and spoken.locator("#npanel .ni").count() == 0
        spoken.evaluate("closeNotices()")
    spoken.wait_for_function("() => !$('bellBtn').classList.contains('hasnew')")
    assert spoken.locator("#imCard").count() == 0 and spoken.evaluate("pref('importOff', false)")            # the card says the same
    assert spoken.locator(".say").inner_text() == "以后可在「设置 → 通用」里再打开"
    spoken.wait_for_function("() => !$('wkPop')")
    now = time.time()
    with pytest.MonkeyPatch.context() as clock:
        clock.setattr(time, "time", lambda: now + 7.1 * 86400)
        spoken.evaluate("loadNotices()")
        spoken.wait_for_selector("#wkPop")
        spoken.click("#wkPop [data-later]")
        spoken.wait_for_function("() => !$('bellBtn').classList.contains('hasnew')")
        clock.setattr(time, "time", lambda: now + 30 * 86400)
        spoken.wait_for_function("() => !$('wkPop')")
        spoken.evaluate("loadNotices()")
        assert spoken.locator("#wkPop").count() == 0 and spoken.evaluate("notices.items") == []


def test_the_bubble_waits_until_it_can_be_seen(spoken):
    welcome(spoken)
    spoken.evaluate("() => { document.body.classList.add('locked'); importClose(); }")
    spoken.wait_for_timeout(200)
    assert spoken.locator("#wkPop").count() == 0
    spoken.evaluate("() => { document.body.classList.remove('locked'); loadNotices(); }")
    spoken.wait_for_selector("#wkPop")
    spoken.click("#bellBtn")                                                           # the list has it too: the bubble makes room
    spoken.wait_for_function("() => !$('wkPop')")
    assert spoken.locator("#npanel .ni").count() == 1


def test_the_speaker_leads_to_the_card_in_settings(spoken):
    spoken.evaluate("() => { window.went = []; goSetting = (...a) => went.push(a); }")
    welcome(spoken)
    spoken.click("#imClose")
    spoken.click("#wkPop .btn.dark")
    spoken.wait_for_function("() => !$('bellBtn').classList.contains('hasnew')")
    spoken.click("#bellBtn")
    spoken.click("#npanel .ni .btn >> nth=0")
    assert spoken.evaluate("went") == [["general", "imSet"]] * 2


def test_nothing_in_the_speaker_after_an_import(spoken):
    welcome(spoken)
    spoken.click("#imGuide")
    spoken.click("#imBack")                                                            # the same window again, not a second note
    spoken.click("text=ChatGPT")
    spoken.evaluate("""() => { importPreview({items: [{text: "养猫", kind: "me", source_date: ""}], removed: 0}, "chatgpt"); }""")
    spoken.click("#imSave")
    spoken.wait_for_function("() => !$('bellBtn').classList.contains('hasnew')")
    spoken.wait_for_timeout(300)
    assert spoken.locator("#wkPop").count() == 0 and spoken.evaluate("notices.items") == []
