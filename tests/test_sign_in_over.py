"""The server no longer accepts this computer's sign-in: the user is told, once, and the backup page says "paused".

Before, uploads stopped without a word and the page went on saying that cloud backup is on.
"""
import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest

from deskmemory import ask, cloud, consent, privacy, web
from deskmemory.store import Store

REFUSED = {"error": "sign in again", "need": "", "status": 401}
FINE = {"ok": True, "active": True}


class Tray:
    """What the page's server may do with the tray."""

    def __init__(self):
        self.told, self.busy, self.pauses = [], False, []

    def notify(self, message, title):
        if self.busy:
            return False
        self.told.append((title, message))
        return True

    def pause(self, on, *, reason="manual"):
        self.pauses.append((on, reason))

    def state(self):
        return {"status": "recording", "paused": False, "generation": 0, "resumed_at": 0, "kept": 0}


@pytest.fixture
def computer(tmp_path):
    """A computer that is signed in, with cloud backup on. answer[0] is what the server says next."""
    privacy.save_settings(tmp_path, privacy.Settings(ui_lang="zh-Hans", ai_enabled=True, ai_provider="relay",
                                                     ai_relay_url="http://relay.test", cloud_mode="convenient"))
    ask.save_relay_token(tmp_path, "the first sign-in")
    consent.configure(tmp_path, True)
    made = []

    def start(answer, tray=None):
        store = Store(tmp_path / "screenmemory.db", bytes(range(32)), threads=True)
        api = web.Api(store, tmp_path, tray)
        api._relay_post = lambda path, body: dict(answer[0])
        made.append(api)
        return api

    yield start
    for api in made:
        api.memory.close()
        api.team.close()
        api.store.close()


def _kinds(api):
    return [x["kind"] for x in api.notices()["items"]]


def test_the_user_is_told_once(computer, tmp_path):
    answer, tray = [FINE], Tray()
    api = computer(answer, tray)
    assert api.account_beat(background=True)["active"] is True
    assert api.cloud_status()["expired"] is False and not _kinds(api) and not tray.told

    answer[0] = REFUSED
    assert api.account_beat(background=True) == {"active": None, "signed_in": False, "expired": True}
    assert api.cloud_status()["on"] and api.cloud_status()["expired"] is True
    assert [(x["kind"], x["args"], x["read"]) for x in api.notices()["items"]] == [("expired", ["backup"], False)]
    assert tray.told == [("登录已过期", "云备份和 AI 已暂停，重新登录后会自动恢复。本机的记录不受影响。")]
    for _ in range(3):
        api.account_beat(background=True)
    assert len(tray.told) == 1 and _kinds(api) == ["expired"]

    # the next start: known before the server is asked, and not said again
    again = computer(answer, tray)
    assert again.cloud_status()["expired"] is True
    again.account_beat(background=True)
    assert len(tray.told) == 1 and _kinds(again) == ["expired"]


def test_not_in_the_middle_of_a_talk(computer):
    answer, tray = [REFUSED], Tray()
    tray.busy = True
    api = computer(answer, tray)
    for _ in range(3):                                           # as WebUI._sessions does every half minute
        api._corner()
        api.account_beat(background=True)
    assert not tray.told and _kinds(api) == ["expired"]          # the speaker has it already
    tray.busy = False
    for _ in range(3):
        api._corner()
        api.account_beat(background=True)
    assert len(tray.told) == 1


def test_signed_in_again(computer, tmp_path):
    answer, tray = [REFUSED], Tray()
    api = computer(answer, tray)
    api.account_beat(background=True)
    with api.store.lock:
        cloud.hold(api.store)                                    # the upload that was refused waits an hour
    answer[0] = FINE
    api._signed_in({"token": "the second sign-in, on the same computer"})
    assert api.cloud_status()["expired"] is False                # at once, without asking the server
    assert api.account_beat(background=True)["active"] is True
    assert not _kinds(api) and not json.loads(api.store.get_meta("notices"))
    assert not api.store.get_meta(cloud.RETRY_AT)                # it carries on, without the rest of that hour
    assert api._settings().cloud_mode == "convenient"

    # and when that one ends, too, it is said again
    answer[0] = REFUSED
    api.account_beat(background=True)
    assert len(tray.told) == 2 and _kinds(api) == ["expired"]


def test_without_cloud_backup_only_ai_is_named(computer, tmp_path):
    s = privacy.load_settings(tmp_path)
    s.cloud_mode, s.ui_lang = "off", "en"
    privacy.save_settings(tmp_path, s)
    tray = Tray()
    api = computer([REFUSED], tray)
    api.account_beat(background=True)
    (title, said), = tray.told
    assert title == "Your sign-in has expired" and "AI is paused" in said and "backup" not in said
    assert api.notices()["items"][0]["args"] == []


@pytest.mark.parametrize("answer", [
    {"error": "couldn't reach the server (timed out)"},
    {"error": "server said 503", "need": "", "status": 503},
    {"error": "slow down", "need": "", "status": 429},
], ids=["offline", "down", "busy"])
def test_a_server_that_does_not_answer_is_no_reason(computer, answer):
    tray = Tray()
    api = computer([answer], tray)
    assert api.account_beat(background=True) == {"active": None}
    assert api.cloud_status()["expired"] is False and not tray.told and not _kinds(api)


def test_another_computer_took_over_is_said_differently(computer, tmp_path):
    tray = Tray()
    api = computer([{"error": "device_switched", "need": "", "status": 401}], tray)
    assert api.account_beat(background=True)["switched"] is True
    assert not tray.told and not _kinds(api) and api.cloud_status()["expired"] is False
    assert not (tmp_path / ask.RELAY_TOKEN_FILE).exists()


def test_signing_out_takes_the_note_along(computer):
    answer = [REFUSED]
    api = computer(answer, Tray())
    api.account_beat(background=True)
    assert _kinds(api) == ["expired"]
    api.logout()
    assert not _kinds(api) and api.cloud_status()["expired"] is False


def test_a_computer_that_waited_for_the_other_one_records_again(computer):
    """It paused because the account was in use elsewhere. Without a sign-in it is on its own, as after signing out."""
    answer, tray = [{"active": False, "by": {"name": "Laptop"}}], Tray()
    api = computer(answer, tray)
    assert api.account_beat(background=True)["active"] is False
    assert tray.pauses[-1] == (True, "device")
    answer[0] = REFUSED
    api.account_beat(background=True)
    assert tray.pauses[-1] == (False, "device")


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


def test_the_page_says_paused_until_the_user_signs_in(browser, computer, monkeypatch):
    answer = [FINE]
    api = computer(answer, Tray())

    def me(self):
        if answer[0] is REFUSED:
            raise ask.ProviderError("Relay 401: sign in again", 401)
        return {"user": "ann@example.com", "plan": "free", "models": [], "all_models": {}}
    monkeypatch.setattr(ask.RelayProvider, "me", me)
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=OSError("offline")))
    for flag in ("welcomed", "cloud_ask", "week_told"):
        api.set_flag({"name": flag, "value": "9999-01-01"})
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        thread = Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        page = browser.new_page(viewport={"width": 1280, "height": 860}, reduced_motion="reduce")
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only")
            page.wait_for_function("() => me?.signed_in && !document.body.classList.contains('boot') && popReady")
            page.evaluate("() => { $('modal').classList.remove('on', 'top'); openSettings('backup'); }")
            pill = page.locator("#cloudCard .sstate")
            pill.wait_for()
            assert pill.text_content() == "已开启" and page.locator("#cbNow").count() == 1

            answer[0] = REFUSED
            page.evaluate("() => acctBeat()")
            page.wait_for_function("() => document.querySelector('#cloudCard .sstate')?.textContent === '已暂停'")
            assert page.evaluate("() => me.signed_in") is False
            card = page.locator("#cloudCard")
            assert "登录已过期，新的记录没有上传。" in card.inner_text()
            # nothing that would only fail
            assert not page.locator("#cbNow, #amSync, #amFull, #driveManage, #cbAutoOn").count()
            page.wait_for_function("() => $('bellBtn').classList.contains('hasnew')")
            page.evaluate("() => { document.querySelector('#wkPop')?.remove(); toggleNotices(); }")
            speaker = page.locator("#npanel .ni", has_text="登录已过期")
            assert "云备份和 AI 已暂停" in speaker.inner_text()
            for lang, words in {"en": "Sign in again", "zh-Hant": "重新登入", "zh-Hans": "重新登录"}.items():
                page.evaluate("lang => { LANG = lang; closeNotices(); toggleNotices(); return drawCloudCard(); }", lang)
                assert speaker.count() == (lang == "zh-Hans")
                assert page.locator("#npanel .ni button", has_text=words).count() == 1
                assert page.locator("#cbSignIn").text_content() == words
            page.evaluate("() => closeNotices()")
            page.click("#cbSignIn")
            page.wait_for_selector("#lgGo")

            answer[0] = FINE
            page.evaluate("() => acctBeat()")
            page.wait_for_function("() => me.signed_in && !$('bellBtn').classList.contains('hasnew')")
            page.evaluate("() => { document.body.classList.remove('auth'); openSettings('backup'); }")
            page.wait_for_function("() => document.querySelector('#cloudCard .sstate')?.textContent === '已开启'")
            assert not errors
        finally:
            page.close()
            server.shutdown()
            thread.join(timeout=5)
