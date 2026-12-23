"""The import window: nothing is saved until you confirm, and pages you left don't come back."""
import re
from pathlib import Path

import pytest

from deskmemory import web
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
    page.click("#imGoAI")
    page.wait_for_timeout(1500)
    assert not page.evaluate("sent.length")                         # the clipboard isn't looked at yet
    page.click('[data-ai="chatgpt"]')
    assert page.evaluate("[copied === t('imPrompt'), opened]") == [True, ["https://chatgpt.com/"]]
    page.wait_for_function("() => sent.some(x => x[1].action === 'clipboard')")
    page.evaluate("answers.clipboard = found")
    page.wait_for_selector(".imitem")
    assert page.inner_text(".imbox h1") == title and page.inner_text("#imSave") == save
    assert page.locator(".imitem img").count() == 0
    assert page.evaluate("sent.every(x => x[1].action === 'clipboard')")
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


def test_closing_stops_looking_at_the_clipboard(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    page.evaluate("answers.clipboard = {items: []}")
    page.click("#imGoAI")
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


def test_reminders_choose_lists_or_say_why_not(page):  # noqa: F811
    page.evaluate(SETUP, "zh-Hans")
    page.evaluate("answers.reminders = {state: 'denied', lists: []}; importReminders()")
    page.click("#imAllow")
    assert page.evaluate("sent.at(-1)") == ["/api/system/open", {"what": "mac_reminders"}]
    page.evaluate("""answers.reminders = {state: 'ok', lists: [{id: 'a', name: '工作', new: 9}, {id: 'b', name: '家', new: 2}, {id: 'c', name: '旧', new: 0}]};
        answers.save_reminders = {state: 'ok', import_id: 'ef', added: 9}; importReminders()""")
    page.wait_for_selector("#imr1")
    assert page.locator(".imitem").count() == 2 and page.inner_text("#imSave") == "导入 11 条"
    page.uncheck("#imr1")
    page.click("#imSave")
    page.wait_for_selector(".say.tl")
    assert page.evaluate("sent.find(x => x[1].action === 'save_reminders')[1].lists") == ["a"]


def test_the_card_stays_away_once_dismissed(page):  # noqa: F811
    page.evaluate(SETUP, "en")
    assert page.evaluate("""() => { delete PREFS.importOff; document.body.innerHTML = '<div id="x">' + importCard() + '</div>'; wireImportCard();
        $("imCardNo").click(); return [document.querySelectorAll('.imcard').length, importCard(), pref('importOff', false)]; }""") == [0, "", True]
