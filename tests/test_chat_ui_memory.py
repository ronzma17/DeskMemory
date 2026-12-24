"""Exercise desktop Chats across fresh browser, server and SQLCipher sessions."""
from contextlib import contextmanager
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
                window.fetch = (url, opts) => /^\/api\/(ask|ask\/(web|stop|add|now)|chat|chats|chats\/\w+|chat\/progress|memories|memories\/noted|import|projects?|uploads?)(\?|$)/.test(url)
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
            store.close()


def _send(page, model, question):
    page.click("#cModelBtn")
    page.click(f'#ctxBox button[data-id="{model}"]')
    page.fill("#cIn", question)
    page.click("#cSend")


def test_chat_wait_only_displays_the_live_stage(browser, tmp_path, monkeypatch):
    with _desktop(browser, tmp_path) as (page, api):
        progress = {"stage": "review", "last": "search_files", "tools": 2}
        monkeypatch.setattr(api, "chat_progress", lambda chat: progress)
        wait = page.locator("#chatScroll .chatWait")
        for lang, label in [("en", "Reviewing results"), ("zh-Hans", "正在整理查找结果"),
                            ("zh-Hant", "正在整理搜尋結果")]:
            page.evaluate("""lang => {
                LANG = lang;
                thread = [{q:"invoice", pending:true, ts:Date.now()/1000 - 25}];
                renderChat();
            }""", lang)
            playwright.expect(wait).to_have_text(label)
            playwright.expect(wait.locator(".dots")).to_be_visible()
            assert not wait.locator("time").count()
        progress["stage"] = "search_screen"
        playwright.expect(wait).to_have_text("正在搜尋螢幕記錄")
        page.evaluate("""() => {
            thread = [{q:"invoice", answer:"Found", model:"demo", s:25, points:1}];
            renderChat();
        }""")
        assert not wait.count()
        playwright.expect(page.locator("#chatScroll .tools2 .meta")).to_contain_text("demo · 25")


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
