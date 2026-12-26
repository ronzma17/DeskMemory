"""Settings > Connections and a question that a mail answers: the real page, with small mail servers and a small Notion of
our own, and a stand-in for the AI."""
import json
import re
import threading
import urllib.request
from datetime import datetime

import pytest

from deskmemory import ask, connect, outlook, privacy
from server import memory_scope as scope
from fake_graph import Box
from fake_mail import Mail, mail
from test_chat_ui_memory import _desktop
from test_connect import DAY, NOW, in_the_browser, mails, pages  # noqa: F401
from test_live import WRITES, Following, Relay, looks, says
from test_mailbox import some_mails
from test_outlook import some_letters, there  # noqa: F401
from test_phone_ui import browser, playwright  # noqa: F401


@pytest.fixture
def desk(browser, tmp_path, monkeypatch, mails, pages):  # noqa: F811
    relay, real = Relay(), urllib.request.urlopen
    relay.me["apps"] = list(scope.APPS)
    privacy.save_settings(tmp_path, privacy.Settings(ai_provider="relay", ai_relay_url="https://example.invalid"))
    monkeypatch.setattr(ask, "load_ai_key", lambda *_: "login")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, data=None, timeout=None: real(req, data, timeout or 30) if "127.0.0.1" in (
        req if isinstance(req, str) else req.full_url) else relay(req, timeout))
    pages.person = pages.browser                            # what the person does in the browser
    in_the_browser(monkeypatch, lambda: pages.person())
    servers = mails(gmail=some_mails(), qq=[Mail(3, mail("物业 <wuye@example.com>", "停水通知", "周四上午停水。", NOW - 2 * DAY))])
    with _desktop(browser, tmp_path) as (page, api):
        monkeypatch.setattr(api.memory, "wake", lambda **_: None)
        page.evaluate("me.features = ['assistant','stop','auto_web']; me.web = {searches:5, pages:5}; fillModels(); window.opened = []; openExternal = (url) => { opened.push(url); }; 0")
        page.relay, page.api, page.pages, page.servers, api._offered = relay, api, pages, servers, relay.me["apps"]
        yield page


def settings(page, lang="en"):
    page.evaluate("lang => { LANG = lang; applyLang(); openSettings('conn'); }", lang)
    return page.locator(".cnbox .card")


def test_a_mailbox_from_connecting_to_disconnecting(desk):
    expect, box, toast = playwright.expect, desk.locator(".imbox"), desk.locator(".say").last
    cards = settings(desk)
    expect(cards.locator("h2")).to_have_text(["Email", "Calendars and to-dos", "Notes and work"])
    expect(cards.locator(".imsrc b")).to_have_text(["Gmail", "Outlook", "iCloud Mail", "QQ Mail", "163 Mail", "Google Calendar", "iCloud Calendar", "TickTick",
                                                    "Todoist", "Notion", "GitHub", "Linear", "Airtable", "Tencent Docs"])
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
    assert desk.get_attribute("#cnKey", "autocomplete") == "one-time-code"    # with "off", Chrome fills in a password that it has saved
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


def test_every_app_shows_its_own_icon(desk):
    icons = settings(desk, "zh-Hans").locator(".cnicon")
    playwright.expect(icons).to_have_count(15)                          # with 滴答清单, which is only for people in mainland China
    assert desk.evaluate("""() => Promise.all([...document.querySelectorAll('.cnbox .cnicon')].map(async icon => {
        const picture = icon.querySelector('img'), at = icon.getBoundingClientRect();
        if (picture) { await picture.decode(); return picture.naturalWidth > 0; }          // the page's own rules let it show
        const colors = [...icon.querySelectorAll('[fill^="url("]')].map(x => x.getAttribute('fill').slice(4, -1));
        return at.width > 0 && icon.querySelector('svg').getBBox().width > 0 && colors.every(id => icon.querySelector(id));
    }))""") == [True] * 15


@pytest.mark.parametrize("lang, needs, where, opens", [
    ("en", "Use your address ending in @icloud.com.", "it’s in Settings in iCloud Mail", "Open iCloud Mail"),
    ("zh-Hans", "要填 @icloud.com 结尾的地址。", "在 iCloud 邮件的「设置」里能看到", "打开 iCloud 邮件"),
    ("zh-Hant", "要填 @icloud.com 結尾的地址。", "在 iCloud 郵件的「設定」裡可以看到", "打開 iCloud 郵件")])
def test_icloud_needs_its_own_address(desk, mails, lang, needs, where, opens):  # noqa: F811
    expect, server = playwright.expect, mails(icloud=some_mails())["icloud"]
    server.users = {"mia@icloud.com": "secret-key"}
    settings(desk, lang)
    desk.click('[data-do=go][data-what="icloud"]')
    expect(desk.locator(".cnfields .meta")).to_contain_text(needs)
    expect(desk.locator(".cnfields .meta")).to_contain_text(where)
    expect(desk.locator("#cnMail")).to_have_text(opens)
    desk.click("#cnMail")
    assert desk.evaluate("opened") == ["https://www.icloud.com/mail"]
    # An Apple Account is often an address somewhere else. Its password goes to nobody.
    desk.fill("#cnAddr", "mia@gmail.com")
    desk.fill("#cnKey", "secret-key")
    desk.click("#cnYes")
    expect(desk.locator("#cnErr")).to_have_text(needs)
    assert desk.evaluate("document.activeElement.id") == "cnAddr" and [desk.servers[x].logins for x in ("gmail", "icloud")] == [0, 0]
    desk.fill("#cnAddr", "mia@icloud.com")
    desk.click("#cnYes")
    expect(desk.locator(".cnbox .card").first.locator(".imsrc span").first).to_have_text("mia@icloud.com")
    assert server.logins


@pytest.mark.parametrize("lang, begins, days", [("en", "Connect your email and the apps you use, and", "Wednesday"), ("zh-Hans", "连上邮箱和常用的 app 以后，", "周三"),
                                                ("zh-Hant", "連上信箱和常用的 App 以後，", "週三")])
def test_only_what_the_server_offers(desk, lang, begins, days):
    """The page speaks of calendars only when one can connect them."""
    note = desk.locator(".cnbox > .meta").first
    settings(desk, lang)
    playwright.expect(note).to_contain_text(days)
    desk.api._offered = ["gmail", "outlook", "icloud", "qq", "163", "github"]
    cards = settings(desk, lang)
    playwright.expect(note).to_contain_text(begins)
    playwright.expect(note).not_to_contain_text(days)
    playwright.expect(cards.locator("h2")).to_have_count(2)
    assert desk.evaluate("[...document.querySelectorAll('.cngrid [data-do=go]')].map(b => b.dataset.what)") == desk.api._offered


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
    expect(desk.locator("#cnWeb span[role=status]")).to_have_text("在浏览器里登录 Notion，按提示同意连接。")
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


@pytest.mark.parametrize("lang, asks, may, done, off, opens", [
    ("en", "Sign in to Microsoft in your browser and allow the connection.", "For a work or school account, your administrator may have to approve it first.",
     "Outlook connected", "Disconnect mia@example.edu?", "Open Outlook"),
    ("zh-Hans", "在浏览器里登录 Microsoft，按提示同意连接。", "公司或学校的账号，可能要管理员先批准。", "已连接 Outlook", "断开 mia@example.edu？", "打开 Outlook"),
    ("zh-Hant", "在瀏覽器裡登入 Microsoft，依提示同意連接。", "公司或學校的帳號，可能要管理員先核准。", "已連接 Outlook", "中斷 mia@example.edu 的連接？", "打開 Outlook")])
def test_outlook(desk, there, monkeypatch, lang, asks, may, done, off, opens):  # noqa: F811
    """A mailbox that one signs in to in the browser, and one can have several."""
    expect, it = playwright.expect, there(Box("mia@example.com", some_letters()), Box("mia@example.edu", []))
    who, go_on = iter(it.boxes), threading.Semaphore(0)

    def sign_in(self, data_dir, id, real=outlook.Login.sign_in):
        assert go_on.acquire(timeout=20)
        real(self, data_dir, id, it.browser(next(who)))
    monkeypatch.setattr(outlook.Login, "sign_in", sign_in)
    cards, box = settings(desk, lang), desk.locator(".imbox")
    row = desk.locator(".imsrc", has=desk.locator('[data-what="outlook"]'))
    expect(row.locator("span").first).to_have_text((", " if lang == "en" else "、").join(["@outlook.com", "@hotmail.com", "@live.com"]))
    for n in (1, 2):
        row.locator("button").click()
        expect(box.locator("[role=status]").first).to_have_text(asks)
        expect(box.locator("p.meta")).to_have_text(may)
        go_on.release()
        expect(desk.locator(".say").last).to_contain_text(done)
        expect(desk.locator("#modal.on")).to_have_count(0)
        expect(cards.first.locator(".imsrc b")).to_have_text(["Outlook"] * n)
    expect(cards.first.locator(".imsrc span:not([class])")).to_have_text(list(it.boxes))
    # A mail that an answer used.
    first, second = connect.connected(desk.api.data_dir)
    ref = connect._opened(desk.api.data_dir, first["id"]).search("certificate")["items"][0]["ref"]
    desk.evaluate("([c, ref]) => { openMail(c, ref); }", [first["id"], ref])
    expect(box.locator("h1")).to_have_text("Insurance certificate")
    expect(desk.locator("#cnPage")).to_have_text(opens)
    desk.click("#cnPage")
    assert desk.evaluate("opened")[-1].startswith("https://outlook.live.com/")
    desk.click("#cnNo")
    desk.locator("[data-do=off]").nth(1).click()
    expect(box.locator("h1")).to_have_text(off)
    expect(box.locator("p.meta")).to_have_text(desk.evaluate("t('cnOffMail')"))
    desk.click("#cnYes")
    expect(cards.first.locator(".imsrc")).to_have_count(1)
    assert [x["name"] for x in connect.connected(desk.api.data_dir)] == ["mia@example.com"]


@pytest.mark.parametrize("lang, words", [
    ("en", ["Looking in Gmail", "Reading emails", "Read 1 email", "Open Gmail", "Looked in Gmail “房租” 1 found"]),
    ("zh-Hans", ["正在查 Gmail", "正在看邮件", "看了 1 封邮件", "打开 Gmail", "查了 Gmail「房租」1 条"]),
    ("zh-Hant", ["正在查 Gmail", "正在看郵件", "看了 1 封郵件", "打開 Gmail", "查了 Gmail「房租」1 筆"])])
def test_a_mail_answers_a_question(desk, monkeypatch, lang, words):
    expect, begun, go_on = playwright.expect, threading.Semaphore(0), threading.Semaphore(0)
    assert connect.add(desk.api.data_dir, "gmail", "mia@example.com", "secret-key") == ""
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
    for said, before in zip(words[:2], ([], words[4:])):
        assert begun.acquire(timeout=10)
        expect(desk.locator(".waitLabel")).to_have_text(said)
        expect(desk.locator(".chatWait li")).to_have_text(before)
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


def test_the_answer_appears_while_the_ai_writes_it(desk):
    expect, relay = playwright.expect, desk.relay
    label, words, steps = (desk.locator("#chatScroll " + name) for name in (".waitLabel", ".live", ".steps li"))
    relay.me["features"].append("live")
    url = "https://pay.example.com/rent/8f3a9c2e7b1d4056?token=Zm9vYmFyYmF6cXV4&id=4711"
    desk.servers["gmail"].folders["[Gmail]/All Mail"][1].append(Mail(15, mail(
        "房东 陈先生 <chen@example.com>", "January rent", f"Hi Mia, please pay 1450 yuan here: {url}", NOW - 2 * DAY)))
    assert connect.add(desk.api.data_dir, "gmail", "mia@example.com", "secret-key") == ""
    id = connect.connected(desk.api.data_dir)[0]["id"]
    first, second, third = relay.replies = [Following({"title": "Looking for the rent"}), Following(), Following(WRITES)]
    desk.fill("#cIn", "Where do I pay the rent?")
    desk.press("#cIn", "Enter")
    expect(label).to_have_text("Looking for the rent")
    first.tell(WRITES, {"text": "I'll look for the latest mail from your landlord first. " * 3})
    expect(words).to_be_visible()                                       # that was not the answer
    first.end(looks(scope.APPS_TOOL, query="rent"))
    expect(words).to_have_count(0)
    expect(steps).to_have_text(["Looked in Gmail “rent” 1 found"])
    second.tell({"title": "Opening the mail from 陈先生"})
    expect(label).to_have_text("Opening the mail from 陈先生")
    second.end(looks(scope.ITEM_TOOL, id=connect._name(id, "7.15.[Gmail]/All Mail")))
    expect(label).to_have_text("Writing the answer")
    # The AI only got a short name for the address in the mail. The page never shows that, also not the beginning of it.
    name = re.search(r"https://pay[^/]+/\[link \w+\]", json.dumps(relay.calls[-1][1]["contents"]))[0]
    said = "Your landlord wrote on December 20. January costs 1450 yuan, the same as always, and you have until January 5. You can pay"
    third.tell({"text": f"{said} [on this page]({name[:-3]}"})
    expect(words).to_have_text(said)
    third.tell({"text": f"{name[-3:]}) or by bank."})
    whole = f"{said} on this page ({url}) or by bank."
    expect(words).to_have_text(whole)
    third.end(says(f"{said} [on this page]({name}) or by bank."))
    expect(desk.locator("#chatScroll .chatWait")).to_have_count(0)
    expect(desk.locator("#chatScroll .answer")).to_have_text(whole)
    expect(desk.locator("#chatScroll [data-mail]")).to_have_count(1)
    expect(desk.locator("#chatScroll [data-drew]")).to_contain_text("Read 1 email")


@pytest.mark.parametrize("lang, words", [
    ("en", ["Took 7 steps", "Looked in Gmail, Notion “rent” 12 found, “lease” nothing found", "Looked in your connected accounts since Dec 1 didn’t work",
            "Read an email “January rent”", "Read emails “One”, “Two”", "Read Notion “Lease”", "Read emails and Notion “One”, “Lease”", "Searched notes “rent” nothing found"]),
    ("zh-Hans", ["用了 7 步", "查了 Gmail、Notion「rent」12 条，「lease」没找到", "查了你连接的账号 12 月 1 日起 没查成", "看了邮件「January rent」", "看了邮件「One」，「Two」",
                 "看了 Notion 页面「Lease」", "看了邮件和 Notion 页面「One」，「Lease」", "查了笔记「rent」没找到"]),
    ("zh-Hant", ["用了 7 步", "查了 Gmail、Notion「rent」12 筆，「lease」沒找到", "查了你連接的帳號 12 月 1 日起 沒查成", "看了郵件「January rent」", "看了郵件「One」，「Two」",
                 "看了 Notion 頁面「Lease」", "看了郵件和 Notion 頁面「One」，「Lease」", "查了筆記「rent」沒找到"])])
def test_the_steps_of_an_answer(desk, lang, words):
    """They have a button of their own only when it looked somewhere else, too."""
    find, read, mail, page = {"tool": scope.APPS_TOOL}, {"tool": scope.ITEM_TOOL}, {"app": "mail"}, {"app": "notion"}
    did = [{**find, "round": 1, "app": "gmail", "query": "rent", "found": 12}, {**find, "round": 1, **page, "query": "lease", "found": 0},
           {**find, "round": 2, "app": "apps", "since": f"{datetime.now().year}-12-01", "failed": "error"},
           {**read, "round": 3, **mail, "query": "January rent"}, {**read, "round": 3, **mail, "failed": "error"},
           {**read, "round": 4, **mail, "query": "One"}, {**read, "round": 4, **mail, "query": "Two"},
           {**read, "round": 5, **page, "query": "Lease"},
           {**read, "round": 6, **mail, "query": "One"}, {**read, "round": 6, **page, "query": "Lease"}]
    show = "([lang, did]) => { LANG = lang; thread = [{q:'rent', answer:'1450', model:'demo', s:9, points:1, did}]; renderChat(); }"
    desk.evaluate(show, [lang, did])
    playwright.expect(desk.locator("#chatScroll [data-drew]")).to_have_count(0)
    desk.evaluate(show, [lang, [*did, {"tool": "search_notes", "round": 7, "query": "rent", "found": 0}]])
    desk.locator("#chatScroll [data-drew]").click()
    playwright.expect(desk.locator("#chatScroll [data-drew]")).to_have_text(words[0])
    playwright.expect(desk.locator("#chatScroll .steps li")).to_have_text(words[1:])
