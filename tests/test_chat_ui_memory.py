"""Exercise desktop Chats across fresh browser, server and SQLCipher sessions."""
from contextlib import contextmanager
from datetime import datetime
from http.server import ThreadingHTTPServer
import json
from threading import Event, Thread
from types import SimpleNamespace

from deskmemory import __main__ as cli, web
from deskmemory.ask import Answer, Asker
from deskmemory.store import Store
from test_phone_ui import browser, playwright


@contextmanager
def _desktop(browser, root):
    store = Store(root / "chat.db", bytes(range(32)), threads=True)
    api = web.Api(store, root)
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            # Leave unrelated boot and account requests pending. All Chats
            # requests use the normal desktop handler and its authentication.
            page.add_init_script(r"""
                const originalFetch = window.fetch.bind(window);
                window.fetch = (url, opts) => /^\/api\/(ask|ask\/(web|stop|add|now)|chat|chats|chats\/\w+|chat\/progress|memories|memories\/noted|import|connect|projects?|uploads?)(\?|$)/.test(url)
                  ? originalFetch(url, opts) : new Promise(() => {});
            """)
            page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only")
            page.evaluate("""() => {
                me = {signed_in:true, user:"fixture", plan:"pro", ai:true,
                      models:[{id:"auto"}, {id:"claude-haiku-5-5"}, {id:"claude-sonnet-5-5"}]};
                settings.ai_enabled = true;
                applyLang(); fillModels(); document.body.classList.remove("boot");
            }""")
            page.click("#nChats")
            page.wait_for_selector("#cIn")
            yield page, api
            assert not errors
        finally:
            page.close()
            server.shutdown()
            thread.join(timeout=5)
            api.memory.close()
            store.close()


def _send(page, model, question):
    page.click("#cModelBtn")
    page.click(f'#ctxBox button[data-id="{model}"]')
    page.fill("#cIn", question)
    page.click("#cSend")


YEAR = datetime.now().year
STEPS = [{"tool": "search_screen", "round": 1, "query": "hotpot", "found": 12},
         {"tool": "search_screen", "round": 1, "query": "<b>Maya", "found": 0},
         {"tool": "read_screen", "round": 2, "program": "Chat.exe", "time": f"{YEAR}-01-05 20:14"},
         {"tool": "read_screen", "round": 2, "failed": "error"},
         {"tool": "search_notes", "round": 2, "since": f"{YEAR}-01-05", "until": f"{YEAR}-01-05", "found": 0},
         {"tool": "search_files", "round": 2, "since": f"{YEAR}-01-05", "found": 3},
         {"tool": "search_web", "round": 2, "since": f"{YEAR}-01-05", "until": f"{YEAR}-01-07", "found": 2},
         {"tool": "search_public_web", "round": 3, "query": "hotpot tables", "failed": "error"},
         {"tool": "search_connected_apps", "round": 3, "app": "gmail", "query": "hotpot", "failed": "enough"},
         {"tool": "open_web_page", "round": 3, "query": "one.example", "failed": "unread"}]
NOW = {"tool": "open_web_page", "round": 4, "query": "two.example", "on": True}


def test_every_step_stays_on_the_page_while_the_ai_works(browser, tmp_path, monkeypatch):
    with _desktop(browser, tmp_path) as (page, api):
        progress = {"stage": "open_web_page", "did": [*STEPS, NOW]}
        monkeypatch.setattr(api, "chat_progress", lambda chat: progress)
        wait = page.locator("#chatScroll .chatWait")
        for lang, lines, now, label in [
                ("en", ["Searched screen history “hotpot” 12 found, “<b>Maya” nothing found", "Read a screen record Chat · Jan 5 20:14",
                        "Searched notes Jan 5 nothing found", "Looked for files since Jan 5 3 found",
                        "Checked browsing history Jan 5 – Jan 7 2 found", "Searched the web “hotpot tables” didn’t work",
                        "Tried a web page one.example couldn’t be read"], "Reading a web page two.example", "Thinking"),
                ("zh-Hans", ["查了屏幕记录「hotpot」12 条，「<b>Maya」没找到", "读了屏幕内容 Chat · 1 月 5 日 20:14", "查了笔记 1 月 5 日 没找到",
                             "查了文件 1 月 5 日起 3 个", "查了浏览记录 1 月 5 日 – 1 月 7 日 2 条", "联网搜了「hotpot tables」没查成", "想看网页 one.example 没读到内容"], "正在看网页 two.example", "正在思考"),
                ("zh-Hant", ["查了螢幕記錄「hotpot」12 筆，「<b>Maya」沒找到", "讀了螢幕內容 Chat · 1 月 5 日 20:14", "查了筆記 1 月 5 日 沒找到",
                             "查了檔案 1 月 5 日起 3 個", "查了瀏覽記錄 1 月 5 日 – 1 月 7 日 2 筆", "聯網搜了「hotpot tables」沒查成", "想看網頁 one.example 沒讀到內容"], "正在看網頁 two.example", "正在思考")]:
            progress["stage"], progress["did"] = "open_web_page", [*STEPS, NOW]
            page.evaluate("""lang => {
                LANG = lang;
                thread = [{q:"hotpot", pending:true, ts:Date.now()/1000 - 25}];
                renderChat();
            }""", lang)
            playwright.expect(wait.locator("li")).to_have_text(lines)
            playwright.expect(wait.locator("li.none")).to_have_count(3)
            playwright.expect(wait.locator(".now")).to_have_text(now)                         # and no seconds
            playwright.expect(wait.locator(".dots")).to_be_visible()
            progress["stage"], progress["did"] = "request", [*STEPS, dict(NOW, found=1)]
            progress["did"][-1].pop("on")
            playwright.expect(wait.locator("li")).to_have_count(8)
            playwright.expect(wait.locator(".now")).to_have_text(label)
        progress.clear()                                    # drawn anew, it is there at once
        assert page.evaluate("""() => { chatDrawn = {}; renderChat();
            return [...document.querySelectorAll(".chatWait li")].length + document.querySelector(".chatWait .now").innerText; }""") == "8正在思考"


def test_the_steps_fold_into_a_button_under_the_answer(browser, tmp_path):
    with _desktop(browser, tmp_path) as (page, _):
        def answered(did):
            page.evaluate("""did => {
                thread = [{q:"hotpot", answer:"Found", model:"demo", s:25, points:1, did}];
                renderChat();
            }""", did)
        chat = page.locator("#chatScroll")
        page.evaluate("() => { LANG = 'zh-Hans'; }")
        answered(STEPS)
        assert not chat.locator(".chatWait").count()
        playwright.expect(chat.locator(".steps")).to_be_hidden()
        chat.get_by_role("button", name="用了 7 步").click()
        playwright.expect(chat.locator(".steps")).to_be_visible()
        assert chat.locator(".steps li").count() == 7
        playwright.expect(chat.locator(".tools2 .meta")).to_contain_text("demo · 25")
        page.evaluate("() => { LANG = 'en'; }")
        answered(STEPS[:1])
        playwright.expect(chat.get_by_role("button", name="Took 1 step", exact=True)).to_be_visible()
        # what is the same in one line is said once
        answered([{"tool": "search_past_chats", "round": 1, "chat": chat} for chat in ("Main chat", "Main chat", "Offers", "Main chat")])
        chat.get_by_role("button", name="Took 1 step").click()
        playwright.expect(chat.locator(".steps li")).to_have_text(["Looked through earlier chats “Main chat”, “Offers”"])
        # the web and memories have a button that says more
        answered([STEPS[-2], NOW, {"tool": "recall_memories", "round": 1, "query": "food", "found": 2}])
        assert not chat.locator("[data-drew]").count()
        answered(None)
        assert not chat.locator("[data-drew]").count()


def test_the_buttons_under_a_new_answer_come_into_view(browser, tmp_path):
    with _desktop(browser, tmp_path) as (page, _):
        page.emulate_media(reduced_motion="no-preference")               # the answer appears bit by bit
        page.evaluate("""did => {
            const old = [...Array(8)].map((_, i) => ({q:"question " + i, answer:"A few words. ".repeat(60), model:"demo", s:5, points:1}));
            const turn = {q:"hotpot", answer:"Found", model:"demo", s:25, points:1, did};
            thread = [...old, turn];
            renderChat(turn);
        }""", STEPS)
        steps = page.get_by_role("button", name="Took 7 steps")
        playwright.expect(steps).to_be_visible()
        playwright.expect(steps).to_be_in_viewport(ratio=1)


def test_a_chat_that_is_open_stays_when_you_click_chats(browser, tmp_path):
    with _desktop(browser, tmp_path) as (page, _):
        page.evaluate("() => { thread = [{q:'hotpot', answer:'Found', model:'demo', s:25, points:1}]; renderChat(); }")
        page.click("#nChats")
        page.wait_for_timeout(600)                                       # a page that takes longer shows that it is loading
        assert page.locator("#chatScroll .answer").inner_text() == "Found"
        page.evaluate("() => { setPage('notes'); $('nChats').click(); }")
        page.wait_for_timeout(600)
        assert page.locator("#chatScroll .answer").inner_text() == "Found"


def test_chat_reopens_with_both_records_after_model_switch(browser, tmp_path, monkeypatch):
    calls = []

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            calls.append((relay_model, json.dumps(contents, ensure_ascii=False)))
            if len(calls) == 1:
                part = {"functionCall": {"name": "search_screen", "args": {"query": "invoice"}}}
            elif len(calls) == 2:
                part = {"text": "Alpha USD 10 [#1], Beta USD 25 [#2]"}
            else:
                part = {"text": "Beta is USD 15 higher."}
            return {"role": "model", "parts": [part]}

        return Asker(store, SimpleNamespace(model=relay_model, step=step, spent=1)), ""

    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        for n, text in enumerate(("Alpha USD 10", "Beta USD 25"), 1):
            api.store.add(ts=n * 3600., image_path="", dhash=str(n), app="mail",
                          window_title=f"Mail {n}", size=(1, 1), text="invoice " + text + "\nUnrelated detail.")
        _send(page, "claude-sonnet-5-5", "Find my two invoices.")
        playwright.expect(page.locator("#ans0")).to_contain_text("Beta USD 25")
        model, records = calls[1]
        assert model == "claude-sonnet-5-5"
        assert "Alpha USD 10" in records and "Beta USD 25" in records and "Unrelated detail" in records
        chat_id = page.locator(".chi.on").get_attribute("data-id")

    with _desktop(browser, tmp_path) as (page, api):
        page.click(f'button[data-open="{chat_id}"]')
        playwright.expect(page.locator("#ans0")).to_contain_text("Beta USD 25")
        _send(page, "claude-haiku-5-5", "What about the second one?")
        playwright.expect(page.locator("#ans1")).to_contain_text("Beta is USD 15 higher")
        first, second = api.chat_get(chat_id)["turns"]
        assert [first["model"], second["model"]] == ["claude-sonnet-5-5", "claude-haiku-5-5"]
        model, payload = calls[-1]
        assert model == "claude-haiku-5-5"
        assert "Alpha USD 10" in payload and "Beta USD 25" in payload and "search_screen" in payload
        assert "Unrelated detail" not in payload


def test_an_answer_that_takes_longer_than_the_browser_waits(browser, tmp_path, monkeypatch):
    """The request of the page ends, the app goes on with the answer: it still shows up, and only once."""
    go = Event()

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def ask(question, history=None):
            go.wait(8)
            return Answer(text="All 14 invoices, sorted.", model="demo")
        return SimpleNamespace(auto=None, ask=ask, provider=SimpleNamespace(model="demo", spent=9)), ""
    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        page.evaluate("""() => {
            const real = window.fetch;
            window.fetch = (url, opts) => {
                const reply = real(url, opts);
                return url === "/api/ask" ? new Promise((_, no) => setTimeout(() => no(new TypeError("Load failed")), 200)) : reply;
            };
        }""")
        _send(page, "claude-sonnet-5-5", "Sort all my invoices.")
        page.wait_for_timeout(2500)                                      # it is over for the browser, and still waiting
        playwright.expect(page.locator("#chatScroll .chatWait")).to_be_visible()
        go.set()
        playwright.expect(page.locator("#ans0")).to_contain_text("All 14 invoices")
        playwright.expect(page.locator("#chatScroll .tools2 .meta")).to_contain_text("9")
        assert page.locator("#chatScroll .me").count() == 1 and len(api.chat_get(page.evaluate("chatId"))["turns"]) == 1
        # Nothing arrived at all: that is an error, right away.
        page.evaluate("() => { window.fetch = async () => { throw new TypeError('Load failed'); }; }")
        page.fill("#cIn", "And now?")
        page.click("#cSend")
        playwright.expect(page.locator("#chatScroll .chatWait")).to_have_count(0)
        assert page.evaluate("thread.at(-1).error")


def test_a_chat_is_listed_under_what_it_is_about(browser, tmp_path, monkeypatch):
    """12-23: the AI's title takes the place of the user's own words, in old chats and in a new one."""
    ready, named, asked = Event(), Event(), []

    class Helper:
        def remember(self, body):
            asked.append(body["chats"])
            assert "parking" in str(body) or named.wait(20)
            return {"titles": ["Parking costs" if "parking" in chat[0]["q"] else "Three mailboxes" for chat in body["chats"]]}

    def make_asker(cfg, store, relay_model, *, interactive=False):
        def step(system, contents, tools, **kwargs):
            assert ready.wait(20)
            return {"role": "model", "parts": [{"text": "All three are at harbor.example."}]}
        return Asker(store, SimpleNamespace(model="demo", step=step, spent=1)), ""

    monkeypatch.setattr(cli, "make_asker", make_asker)
    with _desktop(browser, tmp_path) as (page, api):
        real = api._settings()
        real.ai_provider = "relay"
        monkeypatch.setattr(api, "_settings", lambda: real)
        monkeypatch.setattr(api, "_me_real", lambda **kw: {"signed_in": True, "plan": "pro", "features": ["assistant"]})
        api.memory.connect = lambda asked: (Helper(), ["assistant"])
        api._save_turn("old", "how much was the parking in may", {"q": "how much was the parking in may", "ts": 1, "answer": "$40"})
        api._save_turn("mine", "rent", {"q": "rent", "ts": 1, "answer": "$1"})
        api.chat_rename({"id": "mine", "title": "Do not touch"})
        api.chat_pin({"id": "old"})
        api.memory._plain = None                                   # as if the app had just been started
        page.click("#nToday"), page.click("#nChats")
        names = page.locator(".chi b.ellip")
        playwright.expect(names).to_have_text(["Parking costs", "Do not touch"])
        assert page.locator(".chi .pin").count() == 1

        page.fill("#cIn", "mia, north07 and leo, these three mailboxes")
        page.click("#cSend")
        playwright.expect(names).to_have_text(["Parking costs", "mia, north07 and leo, these three mailboxes", "Do not touch"])
        page.fill("#cIn", "a draft")
        named.set()
        playwright.expect(names).to_have_text(["Parking costs", "Three mailboxes", "Do not touch"])
        assert page.locator("#chatScroll .chatWait").count() == 1               # the answer is still on its way
        assert page.input_value("#cIn") == "a draft"
        ready.set()
        playwright.expect(page.locator("#ans0")).to_contain_text("harbor.example")
        playwright.expect(names).to_have_text(["Parking costs", "Three mailboxes", "Do not touch"])
        assert len(asked) == 2
