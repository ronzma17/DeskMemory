"""The free reset on the subscription page and in the windows about Credits, with a stand-in for the app's server."""
import pytest

from test_phone_ui import browser, playwright  # noqa: F401
from test_reload_ui import OFF, ON, sub  # noqa: F401

LATER = 4102444800                                                              # 1 January 2100, UTC
USED = {"points_used": 2400, "reset": {"until": LATER, "points": 2400}}


@pytest.fixture
def page(sub):  # noqa: F811
    sub.box = sub.locator("#main .freeReset")

    def ask():
        sub.click("#subReset")
        sub.locator("#modal.on #cbYes").wait_for()
    sub.ask = ask
    return sub


def test_it_says_what_comes_back_and_asks_first(page):
    p, expect = page, playwright.expect
    p.show(**USED)
    assert "Get back 2,400 plan Credits. Works once, until " in p.box.inner_text()
    p.ask()
    text = p.locator("#modalBody").inner_text()
    assert "the 2,400 plan Credits you’ve used since the last reset" in text and "Your next reset is still " in text
    assert "You can keep it until " in text
    for leave in ("#cbNo", None):                                               # not now
        p.click(leave) if leave else p.keyboard.press("Escape")
        expect(p.locator("#modal.on")).to_have_count(0)
        expect(p.locator("#subReset")).to_be_enabled()
        assert p.evaluate("sent") == []
        p.ask()
    p.evaluate("answers.push({points:2430, account:{points_used:0, reset:null}})")     # 30 more were used on the phone
    p.click("#cbYes")
    expect(p.say).to_have_text("You got 2,430 Credits back.")
    expect(p.locator("#main .pctline")).to_contain_text("0 / 2,500")
    assert p.evaluate("sent") == [{"points": 2400}] and p.box.count() == 0


def test_there_is_a_button_once_something_was_used(page):
    p = page
    p.show(points_used=0, reset={"until": LATER, "points": 0})
    assert "Brings back the plan Credits you’ve used." in p.box.inner_text() and p.locator("#subReset").count() == 0
    for more in ({"reset": None}, {"reset": {"until": 1, "points": 90}}, {"plan": "free", "why": "free"}, {"why": "comped"}):
        p.show(**{**USED, **more})
        assert p.box.count() == 0
    p.evaluate("delete me.reset; renderSubscription()")                         # a server that has none
    assert p.box.count() == 0


def test_the_biggest_plan_gets_half_a_month_back(page):
    p = page
    p.show(plan="max", max_size=500, points_days=None, points_limit=250000, points_used=231000, reset={"until": LATER, "points": 125000})
    p.ask()
    assert "You get 125,000 plan Credits back. One reset brings back half a month’s Credits at most." in p.locator("#modalBody").inner_text()


def test_a_plan_that_ends_says_when(page):
    p = page
    p.show(**USED, cancels=True, billing_until=1798000000)
    p.ask()
    text = p.locator("#modalBody").inner_text()
    assert "Your plan still ends Dec " in text and "next reset" not in text


@pytest.mark.parametrize("answer, words, left", [
    ({"error": "…", "need": "changed", "status": 409, "account": {"points_used": 30, "reset": {"until": LATER, "points": 30}}},
     "the reset wasn’t used", "Get back 30 plan Credits."),
    ({"error": "…", "need": "none", "status": 409, "account": {"reset": None}}, "already used or has expired", None),
    ({"error": "server said 500", "need": "", "status": 500}, "couldn't confirm the change", "Get back 2,400 plan Credits."),
    ({}, "couldn't confirm the change", "Get back 2,400 plan Credits."),
    ({"account": {"points_used": 0, "reset": None}}, "couldn't confirm the change", None)])      # it worked, the reply was lost
def test_what_it_says_when_it_did_not_work(page, answer, words, left):
    p = page
    p.show(**USED)
    p.ask()
    p.evaluate("a => answers.push(a)", answer)
    p.click("#cbYes")
    playwright.expect(p.locator("#subStatus")).to_contain_text(words)
    assert left in p.box.inner_text() if left else p.box.count() == 0
    assert len(p.evaluate("sent")) == 1


@pytest.mark.parametrize("window", ["outOfPoints()", "usagePacks()"])
def test_the_windows_that_sell_credits_offer_it_first(page, window):
    p = page
    p.show(points_used=2500, reset={"until": LATER, "points": 2500})
    p.evaluate(window)
    box = p.locator("#modalBody .freeReset")
    assert box.bounding_box()["y"] < p.locator("#modalBody .packs").bounding_box()["y"]
    p.click("#resetGo")
    p.evaluate("answers.push({points:2500, account:{points_used:0, reset:null}})")
    p.click("#cbYes")
    playwright.expect(p.say).to_have_text("You got 2,500 Credits back.")
    playwright.expect(p.locator("#modal.on")).to_have_count(0)
    p.evaluate(window)
    assert box.count() == 0


@pytest.mark.parametrize("window, last", [("outOfPoints()", "#outOk"), ("usagePacks()", "#usageLater"), ("reloadBox()", "#rlYes")])
def test_the_windows_that_sell_credits_scroll_in_a_low_window(page, window, last):
    """648 pixels: what a 1080p laptop at 150% leaves. Large text fills them sooner."""
    p, see = page, playwright.expect
    p.set_viewport_size({"width": 1200, "height": 648})
    p.show(points_used=2500, reset={"until": LATER, "points": 2500})
    p.evaluate("applyFont('xl')")
    card, button = p.locator("#modalBody"), p.locator(last)
    for _ in range(2):                                                          # the second time, from its top again
        p.evaluate(f"() => {{ {window}; }}")
        see(button).not_to_be_in_viewport()
        assert card.evaluate("e => e.scrollTop") == 0
        card.hover()
        p.mouse.wheel(0, 3000)
        see(button).to_be_in_viewport(ratio=.95)
        p.keyboard.press("Escape")
        see(p.locator("#modal.on")).to_have_count(0)


def test_a_new_member_hears_of_it_once(page):
    p = page
    p.show(points_used=0, reset={"until": LATER, "points": 0})
    said = p.locator("#purchaseDetail")
    p.evaluate("showPurchase({...me}, {user:me.user, plan:'free', credits:0})")
    assert "one free reset for your plan Credits" in said.inner_text()
    p.click("#purchaseSuccess button")
    for was, pack in (("{...me, plan:'free'}", "false"), ("{user:me.user, credits:0}", "true")):       # theirs already, or only a pack
        p.evaluate(f"showPurchase({{...me, credits:2000}}, {was}, {pack})")
        assert "free reset" not in said.inner_text()
        p.click("#purchaseSuccess button")


def test_an_automatic_reload_reminds_of_it(page):
    p, last = page, {"at": 1798000000, "points": 2000, "cents": 300}
    news = """last => { document.querySelectorAll(".say").forEach(x => x.remove());
        reloadNews({reload:me.reload}, {reload:{...me.reload, last}}); return document.querySelector(".say").textContent; }"""
    p.show(**{**USED, "reload": ON})
    assert p.evaluate(news, last) == ("Automatic reload bought 2,000 Credits for $3."
                                      " You still have a free reset in Settings > Subscription.")
    p.show(reload=ON, reset=None)
    assert p.evaluate(news, {**last, "at": 1798000099}) == "Automatic reload bought 2,000 Credits for $3."


@pytest.mark.parametrize("lang, words", [("zh-Hans", ["免费重置", "补回", "套餐点数", "下次重置时间不变"]),
                                         ("zh-Hant", ["免費重設", "補回", "方案點數", "下次重設時間不變"])])
def test_in_chinese(page, lang, words):
    p = page
    p.show(lang, **USED, reload=OFF)
    shown = p.box.inner_text()
    p.ask()
    text = shown + p.locator("#modalBody").inner_text()
    assert all(word in text for word in words) and "undefined" not in text and "Credits" not in text and "2,400" in shown
