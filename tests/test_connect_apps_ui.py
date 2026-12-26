"""Settings > Connections: calendars and the apps with tools of their own, on the real page, and the questions they answer."""
from datetime import timedelta

import pytest

from deskmemory import connect
from server import memory_scope as scope

from fake_calendar import event
from test_calendars import day
from test_connect import mails, pages  # noqa: F401
from test_connect_apps import cloud, linear  # noqa: F401
from test_connect_ui import desk, settings  # noqa: F401
from test_live import looks, says
from test_mailbox import some_mails
from test_phone_ui import browser, playwright  # noqa: F401


def test_a_google_calendar(desk, cloud):  # noqa: F811
    expect, box, cards = playwright.expect, desk.locator(".imbox"), settings(desk)
    address = cloud.google("family@group.calendar.google.com", event("1", "Dentist", day(2, 14)), name="Family")
    desk.click('[data-do=go][data-what="gcal"]')
    expect(box.locator("h1")).to_have_text("Connect Google Calendar")
    expect(box.locator("#cnAddr")).to_have_count(0)
    desk.click("#cnPage")
    assert desk.evaluate("opened") == ["https://calendar.google.com/calendar/r/settings"]
    desk.fill("#cnKey", address.replace("private", "public"))
    desk.click("#cnYes")
    expect(desk.locator("#cnErr")).to_have_text("This isn’t the “Secret address in iCal format”, or it was reset. Please copy it again.")
    desk.fill("#cnKey", address)
    desk.click("#cnYes")
    expect(desk.locator("#modal.on")).to_have_count(0)
    expect(desk.locator(".say").last).to_contain_text("Google Calendar connected")
    expect(cards.first.locator(".imsrc span").first).to_have_text("Family")
    assert "private-" not in desk.evaluate("JSON.stringify(cnState)") and desk.locator('[data-do=go][data-what="gcal"]').count() == 1           # there can be more of them
    desk.click("[data-do=off]")
    expect(box.locator(".meta").nth(1)).to_have_text("To take back access completely, also click Reset next to this address in Google Calendar’s settings.")
    desk.click("#cnYes")
    expect(cards).to_have_count(1)


def test_the_calendar_of_a_connected_icloud_account(desk, cloud, mails):  # noqa: F811
    expect, box, cards = playwright.expect, desk.locator(".imbox"), settings(desk, "zh-Hans")
    cloud.icloud("家", event("a", "牙医", day(2, 14)))
    mails(icloud=some_mails())["icloud"].users = {"mia@example.com": "abcd-efgh-ijkl-mnop"}
    assert connect.add(desk.api.data_dir, "icloud", "mia@example.com", "abcd-efgh-ijkl-mnop") == ""
    settings(desk, "zh-Hans")
    desk.click('[data-do=go][data-what="icloudcal"]')
    expect(box.locator("p.meta")).to_have_text("已经连了 iCloud 邮件 mia@example.com，日历用同一个密码就行，不用再填。")
    desk.click("#cnYes")
    expect(cards.first.locator(".imsrc b")).to_have_text(["iCloud 邮件", "iCloud 日历"])
    # With another account, or when that password doesn't open the calendar, it is a form like the others.
    cloud.users = set()
    desk.click('[data-do=go][data-what="icloudcal"]')
    desk.click("#cnYes")
    expect(desk.locator("#cnErr")).to_have_text("这个密码不能用在日历上，请重新生成一个。")
    assert desk.input_value("#cnAddr") == "mia@example.com" and desk.get_attribute("#cnAddr", "placeholder") == "name@example.com"
    desk.click("#cnNo")
    desk.click('[data-do=go][data-what="icloudcal"]')
    desk.click("#cnNo")
    assert desk.input_value("#cnAddr") == ""


def test_signing_in_to_an_app(desk, linear):  # noqa: F811
    expect, cards = playwright.expect, settings(desk)
    desk.pages.person = linear.browser
    desk.click('[data-do=go][data-what="linear"]')
    expect(desk.locator(".say").last).to_contain_text("Linear connected")
    expect(desk.locator("#modal.on")).to_have_count(0)
    expect(cards.first.locator(".imsrc b")).to_have_text(["Linear"])
    expect(cards.first.locator(".imsrc div span")).to_have_text(["Issues and projects"])
    expect(desk.locator('[data-do=go][data-what="linear"]')).to_have_count(0)
    desk.click("[data-do=off]")
    expect(desk.locator(".imbox .meta")).to_contain_text("the AI can’t look in your Linear anymore.")
    desk.click("#cnYes")
    expect(cards).to_have_count(1)


@pytest.mark.parametrize("lang, words", [
    ("en", ["Looked in Google Calendar since", "Read an event “牙医”", "Looked in Linear “login” 1 found", "Read 1 event, looked in Linear", "Found 1"]),
    ("zh-Hans", ["查了 Google 日历", "看了日程「牙医」", "查了 Linear「login」1 条", "看了 1 个日程，查了 Linear", "找到 1 条"]),
    ("zh-Hant", ["查了 Google 日曆", "看了行程「牙医」", "查了 Linear「login」1 筆", "看了 1 個行程，查了 Linear", "找到 1 筆"])])
def test_a_calendar_and_an_app_answer_a_question(desk, cloud, linear, lang, words):  # noqa: F811
    expect = playwright.expect
    desk.pages.person = linear.browser
    connect.add_app(desk.api.data_dir, "linear")
    connect.add(desk.api.data_dir, "gcal", "", cloud.google("mia@example.com", event("1", "牙医", day(2, 14), timedelta(minutes=45), "LOCATION:滨江路 1 号"), name="mia@example.com"))
    id, ref = connect.connected(desk.api.data_dir)[0]["id"], f"{day(2, 14).astimezone(connect.calendars.ics.timezone.utc):%Y%m%dT%H%M%SZ} 1"
    desk.evaluate("lang => { LANG = lang; applyLang(); }", lang)
    desk.relay.replies = [looks(scope.APPS_TOOL, app="calendar", since=f"{day(2):%Y-%m-%d}"), looks(scope.ITEM_TOOL, id=connect._name(id, ref)),
                          looks(scope.USE_TOOL, app="Linear"), looks(scope.USE_TOOL, app="Linear", tool="list_issues", args='{"query": "login"}'), says("后天下午两点看牙。")]
    desk.fill("#cIn", "后天有什么安排？")
    desk.press("#cIn", "Enter")
    expect(desk.locator("#chatScroll .answer")).to_have_text("后天下午两点看牙。")
    drew = desk.locator("#chatScroll [data-drew]")
    expect(drew).to_have_text([words[3]])
    lines = desk.evaluate("stepLines(thread.at(-1).did).map(l => { const d = document.createElement('div'); d.innerHTML = stepLine(l); return d.innerText; })")
    assert len(lines) == 3 and lines[0].startswith(words[0]) and lines[1:] == words[1:3]
    drew.click()
    rows = desk.locator("#chatScroll .webTurns > div")
    expect(rows.nth(1)).to_contain_text(words[4])
    rows.first.locator("[data-mail]").click()
    box = desk.locator(".imbox")
    expect(box.locator("h1")).to_have_text("牙医")
    expect(box.locator(".meta")).to_have_text(f"滨江路 1 号 · {day(2):%Y-%m-%d} 14:00 – 14:45")
    expect(box.locator(".cnmail")).to_have_count(0)                     # it has no notes
    desk.click("#cnNo")
    connect.disconnect(desk.api.data_dir, id)
    rows.first.locator("[data-mail]").click()
    expect(desk.locator(".say").last).to_contain_text(desk.evaluate("t('cnGoneEvent')"))


@pytest.mark.parametrize("lang, words", [
    ("en", ["Read emails, events and Notion", "Read emails and events", "Read events", "Read events and Notion"]),
    ("zh-Hans", ["看了邮件、日程和 Notion 页面", "看了邮件和日程", "看了日程", "看了日程和 Notion 页面"]),
    ("zh-Hant", ["看了郵件、行程和 Notion 頁面", "看了郵件和行程", "看了行程", "看了行程和 Notion 頁面"])])
def test_what_it_opened_there(desk, lang, words):  # noqa: F811
    desk.evaluate("lang => { LANG = lang; }", lang)
    assert desk.evaluate("""kinds => kinds.map(k => localPrice(...readInApps(k.map(app => ({app})))))""", [
        ["mail", "calendar", "notion"], ["calendar", "mail"], ["calendar"] * 2, ["notion", "calendar"]]) == words
