"""Browser tests of the page that shows when accounts were online. Made-up accounts, entirely local responses."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from server.tests.test_admin_diagnostics_ui import ASSETS, CSP, browser, expect  # noqa: F401

NOW = datetime(2026, 12, 24, 14, 26, 40, tzinfo=timezone(timedelta(hours=-8)))


def at(days_ago, hour, minute=0):
    midnight = NOW.replace(hour=0, minute=0, second=0)
    return int((midnight + timedelta(days=-days_ago, hours=hour, minutes=minute)).timestamp())


def account(name, times=(), **changes):
    return dict(dict(id=name, email=name[:2] + "***@example.com", emailRef="ref", created=at(40, 9), gift=None, giftEnd=None,
                     plan="free", stopping=False, refunded=False, paid=False, status="free", end=None, cycle=None,
                     active=[], points=0, giftUsed=0, bought=0, spent=0, cost=0,
                     online=False, seen=times[-1] if times else None, times=times), **changes)


PEOPLE = [
    account("eve"),
    account("dan", (at(12, 15), at(12, 16))),
    account("cat", [t for d in range(20, 2, -1) for t in (at(d, 10), at(d, 10, 20))], created=at(30, 9)),
    account("fay", seen=at(1, 20)),
    account("ben", (at(1, 22), at(0, 0, 30))),
    account("amy", (at(1, 9), at(1, 12), at(1, 13), at(1, 18, 30), at(0, 8), at(0, 12, 10), at(0, 13, 15), at(0, 14, 26)),
            online=True),
]


@pytest.fixture
def ui(browser):
    context = browser.new_context(timezone_id="America/Los_Angeles", viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.set_default_timeout(4000)
    page.clock.set_fixed_time(NOW)
    state = dict(users=PEOPLE)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

    def respond(route):
        url = urlsplit(route.request.url)
        assert url.netloc == "dashboard.invalid"
        if url.path == "/admin/":
            return route.fulfill(path=ASSETS / "index.html", headers={"Content-Security-Policy": CSP})
        if url.path.startswith("/admin/assets/"):
            return route.fulfill(path=ASSETS / Path(url.path).name)
        if url.path == "/admin/email/list":
            ask = route.request.post_data_json
            return route.fulfill(json={u["id"]: u["id"] + "@example.com" if ask["reveal"] else None
                                       for u in state["users"] if u["id"] != ask["exclude"]})
        assert url.path == "/admin/summary"
        now = int(NOW.timestamp())
        route.fulfill(json=dict(now=now, expires=now + 1800, adminId="test", users=state["users"], events=[], stars=[],
                                models={}, week=[dict(day="2026-12-24", new=0, active=0, gifts=0)]))

    page.route("**/*", respond)
    page.goto("https://dashboard.invalid/admin/")
    expect(page.locator("#title")).to_have_text("运营概览")
    page.click('[data-page="online"]')
    yield page, state
    context.close()
    assert not errors


def shown(page):
    return page.locator("button.presence").evaluate_all("rows => rows.map(r => r.dataset.id)")


def row(page, name):
    return page.locator(f'button.presence[data-id="{name}"]')


def test_who_is_online_and_when(ui):
    page, _ = ui
    expect(page.locator(".stats strong")).to_have_text(["1", "2", "4", "1"])
    expect(page.locator(".stats small")).to_have_text(["最近 2 分钟有连接", "昨天 3 人", "共 6 个账号", "另有 1 个没有记录"])
    assert shown(page) == ["amy", "ben", "fay", "cat", "dan", "eve"]
    for name, words in dict(amy=["在线", "今天 13:15 上线", "08:00–12:10", "13:15–现在", "5 小时 21 分"],
                            ben=["离线 13 小时", "今天 00:30 下线", "00:00–00:30", "30 分钟"],
                            fay=["离线 18 小时", "昨天 20:00 下线", "没有上线", "—"],
                            dan=["离线 11 天", "12-12 16:00 下线", "没有上线"], eve=["没有记录", "没有上线"]).items():
        for text in words:
            expect(row(page, name)).to_contain_text(text)
    expect(page.locator("#zone")).to_have_text("时间按这台设备的时区显示")

    # A day that is picked: only who was online then. A stretch over midnight is split.
    page.click('[data-day="2026-12-23"]')
    expect(page.locator("#dayDetails")).to_have_text("昨天 · 3 人上线")
    assert shown(page) == ["ben", "fay", "amy"]
    expect(row(page, "ben")).to_contain_text("22:00–24:00")
    expect(row(page, "amy")).to_contain_text("09:00–12:00")
    expect(row(page, "fay")).to_contain_text("没有记录")
    page.select_option("#order", "time")
    assert shown(page) == ["amy", "ben", "fay"]
    page.click('[data-day=""]')
    expect(page.locator("#dayDetails")).to_have_text("6 个用户 · 今天的在线时间")

    # Days before the first record are unknown, not empty.
    expect(page.locator('[data-day="2026-12-04"] b')).to_have_text("1")
    expect(page.locator('[data-day="2026-12-03"] b')).to_have_text("–")
    expect(page.locator('[data-day="2026-12-03"]')).to_be_disabled()


def test_filters_order_and_full_addresses(ui):
    page, _ = ui
    for scope, names in dict(on=["amy"], off=["ben", "fay", "cat", "dan"], today=["amy", "ben"],
                             week=["amy", "ben", "fay", "cat"], gone=["dan"], none=["eve"]).items():
        page.select_option("#scope", scope)
        assert shown(page) == names
    page.select_option("#scope", "")
    page.select_option("#order", "created")
    assert shown(page)[0] == "cat"
    page.fill("#exclude", "amy")
    page.check("#showEmails")
    expect(row(page, "ben")).to_contain_text("ben@example.com")
    expect(row(page, "amy")).to_have_count(0)
    expect(page.locator(".stats strong")).to_have_text(["0", "1", "3", "1"])
    page.fill("#search", "ben@ex")
    assert shown(page) == ["ben"]
    page.click('[data-page="events"]')
    expect(page.locator("#order")).to_be_hidden()
    expect(page.locator("#zone")).to_have_text("统计按 UTC 日历日计算")


def test_every_day_of_one_account(ui):
    page, _ = ui
    row(page, "cat").click()
    expect(page.locator("#profile")).to_contain_text("上线 18 天，平均每天 20 分钟")
    expect(page.locator(".dayRow:visible")).to_have_count(7)
    page.click("#profile summary")
    expect(page.locator(".dayRow:visible")).to_have_count(18)
    expect(page.locator(".dayRow").last).to_contain_text("10:00–10:20")
    page.keyboard.press("Escape")
    row(page, "eve").click()
    expect(page.locator("#profile .pair", has_text="现在")).to_contain_text("没有记录")
    expect(page.locator(".dayRow")).to_have_count(0)


def test_the_first_minutes_after_the_server_starts_to_note_the_times(ui):
    page, state = ui
    state["users"] = [dict(u, times=[]) for u in PEOPLE]
    page.click("#refresh")
    expect(page.locator(".stats small").nth(1)).to_have_text("昨天还没有记录")
    expect(page.locator(".stats strong")).to_have_text(["1", "2", "4", "1"])
    expect(page.locator(".diagChart button:not([disabled])")).to_have_count(0)
    expect(row(page, "amy")).to_contain_text("没有记录")
    expect(row(page, "ben")).to_contain_text("今天 00:30 下线")
    state["users"] = []
    page.click("#refresh")
    expect(page.locator("#view")).to_contain_text("没有匹配的用户")


def test_narrow_windows(ui):
    page, _ = ui
    for width in (1100, 800, 721, 390, 320):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        bar, end = row(page, "amy").locator(".hours").bounding_box(), row(page, "amy").locator(".end").bounding_box()
        assert bar["width"] > 140 and (bar["x"] + bar["width"] <= end["x"] or bar["y"] + bar["height"] <= end["y"])
