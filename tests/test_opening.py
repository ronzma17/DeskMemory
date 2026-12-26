"""Opening the window (12-25): it shows the account as the server described it last time, and doesn't wait
for the server's answer now. The page tests need Chromium, like test_phone_ui.py."""
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from types import SimpleNamespace as NS

import pytest

from deskmemory import ask, web
from deskmemory.privacy import load_settings, save_settings
from deskmemory.store import Store

DAY = datetime.now().strftime("%Y-%m-%d")


@pytest.fixture
def account(tmp_path, monkeypatch):
    """Somebody is signed in. `start()`: DeskMemory, just started. `asked`: how often it asked the server."""
    settings = load_settings(tmp_path)
    settings.ai_provider, settings.ai_enabled, settings.ai_relay_url = "relay", True, "https://relay.invalid"
    save_settings(tmp_path, settings)
    (tmp_path / ask.RELAY_TOKEN_FILE).write_bytes(b"-")
    now = NS(token="first", asked=0, error=None, store=Store(tmp_path / "t.db", bytes(32), threads=True),
             says={"user": "demo@example.com", "plan": "pro", "why": "paid", "ai": True, "models": ["haiku"],
                   "all_models": {"haiku": {"usd_per_m_in": 1}}, "points_limit": 9000, "points_used": 8800,
                   "resets_at": time.time() + 86400})

    def me(self):
        now.asked += 1
        if now.error:
            raise now.error
        return dict(now.says)

    monkeypatch.setattr(ask, "load_ai_key", lambda *a: now.token)
    monkeypatch.setattr(ask.RelayProvider, "me", me)
    monkeypatch.setattr(web.Api, "_relay_post", lambda *a, **k: {"error": "offline"})
    now.start = lambda: web.Api(now.store, tmp_path)
    now.saved = lambda: now.store.get_meta("acct:last")
    yield now
    now.store.close()


def test_what_the_server_said_last_time_is_there_at_once(account):
    first = account.start()
    assert not first.me(opening=True).get("old") and account.asked == 1         # never asked before: it has to wait
    app = account.start()
    account.says["plan"] = "max"
    seen = app.me(opening=True)
    assert (seen["old"], seen["signed_in"], seen["user"], seen["plan"], seen["points_used"]) == \
        (True, True, "demo@example.com", "pro", 8800)
    assert app.today(DAY, opening=True)["can_write"] and app.loops(opening=True)["can_check"]
    assert account.asked == 1

    seen = app.me(fresh=True)                                                   # what the page asks next
    assert "old" not in seen and seen["plan"] == "max" and account.asked == 2
    assert "old" not in app.me(opening=True) and account.asked == 2             # only just heard
    assert account.start().me(opening=True)["plan"] == "max" and account.asked == 2


@pytest.mark.parametrize("view", ["me", "today", "loops"])
def test_everything_else_still_asks_the_server(account, view):
    account.start().me()
    app = account.start()
    {"me": app.me, "today": lambda: app.today(DAY), "loops": app.loops}[view]()
    assert account.asked == 2


def test_credits_of_a_time_that_is_over(account):
    account.says["resets_at"] = time.time() - 1
    account.start().me()
    seen = account.start().me(opening=True)
    assert (seen["points_used"], seen["points_limit"], seen["resets_at"]) == (0, 9000, None)


def test_offline_the_last_answer_stays(account):
    account.start().me()
    account.error = ask.ProviderError("can't reach the DeskMemory server: x")
    app = account.start()
    assert app.me(fresh=True)["error"]
    assert app.me(opening=True)["plan"] == "pro" and app.today(DAY, opening=True)["can_write"]


@pytest.mark.parametrize("heard", ["me", "beat"])
def test_a_sign_in_that_no_longer_counts_is_forgotten(account, monkeypatch, heard):
    account.start().me()
    account.error = ask.ProviderError("sign in again")
    account.error.code = 401
    app = account.start()
    assert app.me(opening=True)["signed_in"]                                    # the server hasn't said so yet
    if heard == "beat":
        monkeypatch.setattr(web.Api, "_relay_post", lambda *a, **k: {"status": 401, "error": "sign in again"})
    assert (app.me(fresh=True) if heard == "me" else app.account_beat())["expired"] and not account.saved()
    assert app.me(opening=True)["expired"] and app.today(DAY, opening=True)["signin"]


def test_somebody_else_never_sees_the_last_account(account):
    account.start().me()
    account.token = "second"
    account.says["user"] = "other@example.com"
    app = account.start()
    assert app.me(opening=True)["user"] == "other@example.com" and account.asked == 2
    app.logout()
    assert not account.saved()


# ---- the real page --------------------------------------------------------------------------
from test_phone_ui import browser, playwright  # noqa: E402,F401


@pytest.fixture
def window(browser, account):  # noqa: F811
    """`window()` opens the app. The server only answers once `answers` is set; `today`: the Today page's requests."""
    account.start().me()
    account.asked, answers, page, errors = 0, threading.Event(), browser.new_page(reduced_motion="reduce"), []
    known, server = ask.RelayProvider.me, ThreadingHTTPServer(("127.0.0.1", 0), None)
    ask.RelayProvider.me = lambda self: answers.wait(20) and known(self)        # put back by the fixture `account`
    app = account.start()
    server.RequestHandlerClass = web.make_handler(app, "test-only", server.server_port)
    threading.Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    today = []
    page.on("request", lambda r: "/api/today?" in r.url + "?" and today.append(r.url))
    page.add_init_script(r"""
        const really = window.fetch.bind(window);
        window.beat = null;                                 // what /api/account/beat says, once it says something
        window.fetch = (url, opts) => /^\/api\/(lock|settings|prefs|me|today|loops|flag)(\?|$)/.test(url) ? really(url, opts)
            : url === "/api/account/beat" && window.beat ? Promise.resolve(Response.json(window.beat)) : new Promise(() => {});
    """)
    app.store.set_meta("welcomed", "1")

    def go():
        page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only")
        page.wait_for_selector("body:not(.boot) #planBadge")
        page.wait_for_function("() => page === 'today' && !!document.querySelector('#main h1')")
        return page

    yield NS(go=go, answers=answers, today=today, account=account)
    answers.set()
    assert not errors
    page.close()
    server.shutdown()
    server.server_close()
    app.memory.close()


@pytest.mark.parametrize("news", [{}, {"points_used": 1200}, {"plan": "max"}, {"plan": "free", "why": "free", "ai": False}])
def test_the_window_opens_before_the_server_answers(window, news):
    page = window.go()
    assert page.evaluate("[me.old, me.plan]") == [True, "pro"]
    assert window.account.asked == 0 and window.today and all("open=1" in url for url in window.today)
    before = len(window.today)
    window.account.says.update(news)
    window.answers.set()
    page.wait_for_function("() => !me.old && !catchingUp")
    page.wait_for_load_state("networkidle")
    plan = window.account.says["plan"]
    assert page.evaluate("me.plan") == plan and window.account.asked == 1
    assert plan in page.inner_text("#planBadge").lower()
    again = window.today[before:]
    assert len(again) == int("plan" in news)                    # Today is only drawn again when it would look different
    assert not any("open=1" in url for url in again)


def test_the_server_is_asked_again_once_it_can_be_reached(window):
    window.account.error = ask.ProviderError("can't reach the DeskMemory server: x")
    window.answers.set()
    page = window.go()
    page.wait_for_function("() => !catchingUp")
    assert page.evaluate("[me.old, me.plan]") == [True, "pro"] and window.account.asked == 1
    window.account.error = None
    page.evaluate("() => { beat = {active: true}; return acctBeat(); }")
    page.wait_for_function("() => !me.old")
    assert window.account.asked == 2
