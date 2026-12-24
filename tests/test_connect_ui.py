"""Settings > Connections and a question that a mail answers: the real page, with small mail servers and a small Notion of
our own, and a stand-in for the AI."""
import threading
import urllib.request

import pytest

from deskmemory import ask, connect, notion, privacy
from server import memory_scope as scope
from fake_mail import Mail, mail
from test_chat_ui_memory import _desktop
from test_connect import DAY, NOW, mails, pages  # noqa: F401
from test_live import Relay, looks, says
from test_mailbox import some_mails
from test_phone_ui import browser, playwright  # noqa: F401


@pytest.fixture
def desk(browser, tmp_path, monkeypatch, mails, pages):  # noqa: F811
    relay, real = Relay(), urllib.request.urlopen
    relay.me["apps"] = list(scope.APPS)
    privacy.save_settings(tmp_path, privacy.Settings(ai_provider="relay", ai_relay_url="https://example.invalid"))
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "login")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, data=None, timeout=None: real(req, data, timeout or 30) if "127.0.0.1" in (
        req if isinstance(req, str) else req.full_url) else relay(req, timeout))
    monkeypatch.setattr(connect.NOTION, "sign_in", lambda data_dir, id: notion.Notion.sign_in(connect.NOTION, data_dir, id, pages.person()))
    pages.person = pages.browser                            # what the person does in the browser
    servers = mails(gmail=some_mails(), qq=[Mail(3, mail("物业 <wuye@example.com>", "停水通知", "周四上午停水。", NOW - 2 * DAY))])
    with _desktop(browser, tmp_path) as (page, api):
        monkeypatch.setattr(api.memory, "wake", lambda **_: None)
        page.evaluate("me.features = ['assistant','stop','auto_web']; me.web = {searches:5, pages:5}; fillModels(); window.opened = []; openExternal = (url) => { opened.push(url); }; 0")
        page.relay, page.api, page.pages, page.servers = relay, api, pages, servers
        yield page
        api.memory.close()


def settings(page, lang="en"):
    page.evaluate("lang => { LANG = lang; applyLang(); openSettings('conn'); }", lang)
    return page.locator(".cnbox .card")


def test_a_mailbox_from_connecting_to_disconnecting(desk):
    expect, box, toast = playwright.expect, desk.locator(".imbox"), desk.locator(".say").last
    cards = settings(desk)
    expect(cards.locator(".imsrc b")).to_have_text(["Gmail", "iCloud Mail", "QQ Mail", "163 Mail", "Notion"])
    desk.click('[data-do=go][data-what="gmail"]')
    expect(box.locator("h1")).to_have_text("Connect Gmail")
    desk.click("#cnPage")
    assert desk.evaluate("opened") == ["https://myaccount.google.com/apppasswords"]
    desk.fill("#cnAddr", "mia")
    desk.fill("#cnKey", "abcd efgh")
    desk.click("#cnYes")
    expect(desk.locator("#cnErr")).to_have_text("Enter your full email address.")
    desk.fill("#cnAddr", "mia@example.com")
    expect(desk.locator("#cnErr")).to_have_text("")
    assert desk.servers["gmail"].logins == 0 and desk.get_attribute("#cnKey", "type") == "password"
    desk.press("#cnAddr", "Enter")
    expect(desk.locator("#cnErr")).to_have_text("The address or password isn’t right. Your usual password doesn’t work here.")
    desk.fill("#cnKey", "secret -key")
    desk.click("#cnYes")
    expect(toast).to_contain_text("mia@example.com connected")
    expect(desk.locator("#modal.on")).to_have_count(0)
    expect(cards.first.locator(".imsrc")).to_have_count(1)
    expect(cards.first.locator(".imsrc span").first).to_have_text("mia@example.com")
    assert "secret" not in desk.evaluate("JSON.stringify(cnState)")
    # Its password stops working. The next question finds out, and the page says it.
    desk.servers["gmail"].users["mia@example.com"] = "another-one"
    assert "not searched" in connect.Lookup(desk.api.data_dir).search({"query": "房租"})
    settings(desk)
    expect(cards.first.locator(".err")).to_have_text("The sign-in no longer works. Please connect again.")
    desk.click("[data-do=again]")
    assert desk.input_value("#cnAddr") == "mia@example.com" and desk.evaluate("document.activeElement.id") == "cnKey"
    desk.fill("#cnKey", "another-one")
    desk.press("#cnKey", "Enter")
    expect(cards.first.locator(".err")).to_have_count(0)
    expect(desk.locator("[data-do=again]")).to_have_count(0)
    desk.click("[data-do=off]")
    expect(box.locator("h1")).to_have_text("Disconnect mia@example.com?")
    desk.click("#cnNo")
    assert len(connect.connected(desk.api.data_dir)) == 1
    desk.click("[data-do=off]")
    desk.click("#cnYes")
    expect(toast).to_contain_text("Disconnected")
    expect(cards).to_have_count(1)
    assert connect.connected(desk.api.data_dir) == [] and not (desk.api.data_dir / connect.FILE).exists()


def test_a_server_that_is_away(desk):
    settings(desk, "zh-Hans")
    desk.servers["qq"].close()
    desk.click('[data-do=go][data-what="qq"]')
    desk.fill("#cnAddr", "123@qq.com")
    desk.fill("#cnKey", "abcdefghijklmnop")
    desk.click("#cnYes")
    playwright.expect(desk.locator("#cnErr")).to_have_text("连不上 QQ 邮箱。请检查网络后重试。")
    playwright.expect(desk.locator("#cnYes")).to_be_enabled()


def test_notion(desk):
    expect, cards = playwright.expect, settings(desk, "zh-Hans")
    desk.pages.person = lambda: desk.pages.browser(code="", error="access_denied")
    desk.click('[data-do=go][data-what="notion"]')
    expect(desk.locator("#cnMore")).to_be_visible()                     # it didn't work: try again
    go_on = threading.Event()

    def slowly():
        go_on.wait(10)
        return desk.pages.browser()
    desk.pages.person = slowly
    desk.click("#cnMore")
    expect(desk.locator("#cnNotion span[role=status]")).to_have_text("在浏览器里登录 Notion，按提示同意连接。")
    go_on.set()
    expect(desk.locator(".say").last).to_contain_text("已连接 Notion")
    expect(desk.locator("#modal.on")).to_have_count(0)
    expect(cards.first.locator(".imsrc span").first).to_have_text("Mia’s Notion")
    expect(desk.locator('[data-do=go][data-what="notion"]')).to_have_count(0)                 # one workspace at a time
    # Closing the window ends it.
    desk.click("[data-do=off]")
    desk.click("#cnYes")
    expect(cards).to_have_count(1)
    go_on.clear()
    desk.click('[data-do=go][data-what="notion"]')
    desk.click("#cnNo")
    expect(desk.locator("#modal.on")).to_have_count(0)
    go_on.set()
    desk.wait_for_timeout(1500)
    assert connect.connected(desk.api.data_dir) == [] and cards.count() == 1


@pytest.mark.parametrize("lang, words", [("en", ["Looking in Gmail", "Reading emails", "Read 1 email", "Open Gmail"]),
                                         ("zh-Hans", ["正在查 Gmail", "正在看邮件", "看了 1 封邮件", "打开 Gmail"]),
                                         ("zh-Hant", ["正在查 Gmail", "正在看郵件", "看了 1 封郵件", "打開 Gmail"])])
def test_a_mail_answers_a_question(desk, monkeypatch, lang, words):
    expect, begun, go_on = playwright.expect, threading.Semaphore(0), threading.Semaphore(0)
    assert connect.add_mailbox(desk.api.data_dir, "gmail", "mia@example.com", "secret-key") == ""
    id = connect.connected(desk.api.data_dir)[0]["id"]
    for name in ("search", "read"):
        def slowly(self, *args, real=getattr(connect.Lookup, name)):
            begun.release()
            assert go_on.acquire(timeout=20)
            return real(self, *args)
        monkeypatch.setattr(connect.Lookup, name, slowly)
    desk.evaluate("lang => { LANG = lang; applyLang(); }", lang)
    desk.relay.replies = [looks(scope.APPS_TOOL, query="房租"), looks(scope.ITEM_TOOL, id=connect._name(id, "7.11.[Gmail]/All Mail")),
                          says("陈先生让你在 1 月 5 号之前转给他，一共 1450 元。")]
    desk.fill("#cIn", "房东说几号交房租？")
    desk.press("#cIn", "Enter")
    for said in words[:2]:
        assert begun.acquire(timeout=10)
        expect(desk.locator(".waitLabel")).to_have_text(said)
        go_on.release()
    expect(desk.locator("#chatScroll .answer")).to_have_text("陈先生让你在 1 月 5 号之前转给他，一共 1450 元。")
    label = desk.locator("#chatScroll [data-drew]")
    expect(label).to_contain_text(words[2])
    mails_read = desk.locator("#chatScroll [data-mail]")
    expect(mails_read).to_have_count(1)
    assert mails_read.inner_text().startswith("房东 陈先生 · 一月的房租 · ")
    go_on.release()
    mails_read.click()
    box = desk.locator(".imbox")
    expect(box.locator("h1")).to_have_text("一月的房租")
    assert "房东 陈先生 <chen@example.com>" in box.locator(".meta").first.inner_text() and "1450 元" in box.locator(".cnmail").inner_text()
    desk.click("#cnPage")
    assert desk.evaluate("opened")[-1].startswith("https://mail.google.com/mail/") and desk.locator("#cnPage").inner_text() == words[3]
    desk.click("#cnNo")
    # The same after coming back to the chat, and when the mailbox is gone.
    desk.evaluate("api('/api/chat?id=' + chatId).then(c => { thread = c.turns; renderChat(); })")
    expect(mails_read).to_have_count(1)
    connect.disconnect(desk.api.data_dir, id)
    mails_read.click()
    expect(desk.locator(".say").last).to_contain_text(desk.evaluate("t('cnGone')"))
    expect(desk.locator("#modal.on")).to_have_count(0)
