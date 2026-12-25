"""Automatic reload of Credits on the subscription page, with a stand-in for the app's server. Nothing is bought."""
import pytest

from deskmemory.web import Api, page_html
from test_phone_ui import browser, playwright  # noqa: F401

OFFER = Api.billing(type("Preview", (), {"_preview": lambda self: "pro"})())["reload"]
OFF = {"on": False, "points": None, "cents": None, "below": None, "cap": None, "last": None, "spent": 0, "full": False, "off": None,
       "month_ends": 1798761600}                                          # 1 January 2027, UTC
ON = {**OFF, "on": True, "points": 2000, "cents": 300, "below": 500, "cap": 1500}


@pytest.fixture
def sub(browser, tmp_path):  # noqa: F811
    page = browser.new_page(viewport={"width": 1180, "height": 900}, reduced_motion="reduce")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(4000)
    page.route("**/*", lambda r: r.fulfill(body=page_html(tmp_path), content_type="text/html; charset=utf-8"))
    page.add_init_script("""
        window.sent = []; window.answers = [];
        window.fetch = async (path, opts) => {
            if (path === "/api/billing") return Response.json({...billing});
            if (path === "/api/me?fresh=1") return Response.json(current);
            if (["/api/billing/reload", "/api/billing/stop", "/api/billing/reset"].includes(path)) {
                sent.push(JSON.parse(opts.body));
                const {account, ...answer} = answers.shift() || {};              // account: how it changes with the answer
                current = {...current, ...account, ...(answer.reload ? answer : {})};
                if (!Object.keys(answer).length) throw Error("offline");
                return Response.json(answer);
            }
            return new Promise(() => {});
        };
    """)
    page.goto("http://localhost:8410/?t=reload")

    def show(lang="en", **more):
        """The subscription page of a Pro member who has used 100 of the week's 2,500 Credits, unless it says otherwise."""
        page.evaluate("""([lang, offer, more]) => {
            window.current = {user:"owner", signed_in:true, ai:true, why:"paid", plan:"pro", product:"pro20", per:"month", points_days:7,
                points_limit:2500, points_used:100, credits:0, billing_cycle:"month", resets_at:Date.now()/1000+86400,
                billing_until:Date.now()/1000+9*86400, models:[{id:"auto"}], ...more};
            me = {...current}; billing = {reload:offer}; billingAsked = true;
            LANG = lang; applyLang(); document.body.classList.remove("boot"); openSettings("sub");
        }""", [lang, OFFER, {"reload": OFF, **more}])
        page.locator(".credcard").wait_for()

    def choose():
        """Click the switch, and wait for the window it opens."""
        page.switch.click()
        page.locator("#modal.on #rlYes").wait_for()

    page.show, page.choose, page.part = show, choose, page.locator(".credcard .reload")
    page.switch, page.say = page.locator(".reload .tg"), page.locator(".say")
    yield page
    page.close()
    assert not errors


def on(page):
    return page.locator("#subReload").is_checked()


def test_it_sends_exactly_what_the_member_agreed_to(sub):
    p, expect = sub, playwright.expect
    p.show()
    assert "40% off" in p.part.inner_text() and not on(p)
    p.choose()
    agree, terms, yes = p.locator("#rlAgree"), p.locator("#rlTerms"), p.locator("#rlYes")
    expect(terms).to_contain_text("charges $3 to the payment method of my subscription")
    expect(terms).to_contain_text("fewer than 500 Credits left, or too few for an answer. That is $15 at most in a calendar month")
    expect(yes).to_have_text("Turn on")
    assert yes.is_disabled() and not agree.is_checked() and p.locator("#rlNow").inner_text() == ""
    agree.check()
    assert yes.is_enabled()
    # Another choice needs another look: it isn't agreed to until the box is ticked again.
    p.select_option("#rlPack", "8000")
    expect(terms).to_contain_text("charges $12")
    expect(terms).to_contain_text("$60 at most")
    assert yes.is_disabled() and not agree.is_checked() and "Usually $20" in p.locator("#rlPackNote").inner_text()
    p.select_option("#rlBelow", "5000")
    expect(p.locator("#rlNow")).to_have_text("You have 2,400 Credits left, so the first purchase happens right away.")
    expect(yes).to_have_text("Turn on and pay $12")
    # The minimum can't be more than a pack brings.
    p.select_option("#rlPack", "2000")
    assert p.locator("#rlBelow option").evaluate_all("l => l.map(o => o.value)") == ["200", "500", "1000"]
    expect(terms).to_contain_text("fewer than 1,000 Credits left")
    p.select_option("#rlCap", "10")
    agree.check()
    p.evaluate("r => answers.push({reload:r, credits:0})", {**ON, "below": 1000, "cap": 3000})
    yes.click()
    expect(p.part).to_contain_text("Buys 2,000 Credits for $3 when fewer than 1,000 are left, or too few for an answer.")
    expect(p.part).to_contain_text("$0 of $30 spent this month.")
    expect(p.say).to_have_text("Automatic reload is on")
    assert on(p) and p.evaluate("sent") == [
        {"points": 2000, "cents": 300, "below": 1000, "cap": 3000, "agreed": True, "on": True, "lang": "en"}]


def test_closing_the_window_changes_nothing(sub):
    p = sub
    p.show()
    for leave in ("#rlNo", None):
        p.choose()
        p.locator("#rlAgree").check()
        p.click(leave) if leave else p.keyboard.press("Escape")
        playwright.expect(p.locator("#modal.on")).to_have_count(0)
        playwright.expect(p.locator("#subReload")).to_be_enabled()
        assert not on(p) and p.evaluate("sent") == []


def test_one_click_turns_it_off(sub):
    p = sub
    p.show(reload={**ON, "spent": 300, "last": {"at": 1798000000, "points": 2000, "cents": 300}}, credits=1500)
    assert on(p) and "$3 of $15 spent this month. Last purchase: Dec" in p.part.inner_text()
    p.evaluate("r => answers.push({reload:r, credits:1500})", {**ON, "on": False})
    p.switch.click()
    playwright.expect(p.say).to_have_text("Automatic reload is off")
    assert not on(p) and p.evaluate("sent") == [{"on": False}] and "Change" not in p.part.inner_text()


def test_what_it_bought_right_away(sub):
    p = sub
    p.show(points_used=2400)
    p.choose()
    p.locator("#rlAgree").check()
    playwright.expect(p.locator("#rlYes")).to_have_text("Turn on and pay $3")
    p.evaluate("r => answers.push({reload:r, credits:2000})", {**ON, "spent": 300, "last": {"at": 1798000000, "points": 2000, "cents": 300}})
    p.click("#rlYes")
    playwright.expect(p.say).to_have_text("Automatic reload bought 2,000 Credits for $3.")
    assert "2,000 bought Credits left" in p.locator(".credcard").inner_text()


@pytest.mark.parametrize("answer, words", [
    ({"error": "…", "need": "card", "status": 409}, "needs a card as the payment method"),
    ({"error": "…", "need": "payment", "status": 409}, "Check your last payment"),
    ({"error": "…", "need": "choice", "status": 400}, "The prices have changed"),
    ({"reload": {**ON, "on": False, "off": "declined"}, "credits": 0}, "a payment didn’t go through"),
    ({"error": "Stripe said 500", "need": "", "status": 502}, "couldn't confirm the change"),
    (None, "couldn't confirm the change")])
def test_it_stays_off_and_says_why(sub, answer, words):
    p = sub
    p.show()
    p.choose()
    p.locator("#rlAgree").check()
    if answer:
        p.evaluate("a => answers.push(a)", answer)
    p.click("#rlYes")
    playwright.expect(p.locator("#subStatus")).to_contain_text(words)
    assert not on(p) and p.locator("#subReload").is_enabled()
    # What became of it can be looked up. Nothing is sent a second time.
    p.evaluate("r => { current = {...current, reload:r}; }", ON)
    p.click("#subRefresh")
    playwright.expect(p.locator("#subReload")).to_be_checked()
    assert len(p.evaluate("sent")) == 1 and p.locator("#subStatus").count() == 0


def test_the_monthly_limit_and_a_new_choice(sub):
    p = sub
    p.show(reload={**ON, "spent": 1500, "full": True, "last": {"at": 1798000000, "points": 2000, "cents": 300}}, points_used=2500)
    assert "reached its limit of $15 a month. It goes on from Jan 1 (UTC)." in p.part.inner_text()
    p.evaluate("outOfPoints()")                                 # the window that says there is nothing left says why
    playwright.expect(p.locator("#modalBody .reloadLine")).to_contain_text("reached its limit of $15 a month")
    p.click("#reloadGo")
    playwright.expect(p.locator("#rlNow")).to_contain_text("You already spent $15 this month")
    playwright.expect(p.locator("#rlYes")).to_have_text("Save")
    p.select_option("#rlCap", "10")
    playwright.expect(p.locator("#rlYes")).to_have_text("Save and pay $3")
    p.locator("#rlAgree").check()
    p.evaluate("r => answers.push({reload:r, credits:2000})", {**ON, "cap": 3000, "spent": 1800, "last": {"at": 1798000099, "points": 2000, "cents": 300}})
    p.click("#rlYes")
    playwright.expect(p.part).to_contain_text("$18 of $30 spent this month.")


def test_canceling_renewal_says_that_it_ends_too(sub):
    p = sub
    p.show(reload=ON)
    p.click("#subStop")
    playwright.expect(p.locator("#modalBody")).to_contain_text("Automatic reload of Credits turns off too.")
    p.locator("[name=ecReason]").first.check()
    p.evaluate("answers.push({cancels:true})")
    p.click("#cbYes")
    playwright.expect(p.part).to_contain_text("It went off because renewal was canceled.")
    assert not on(p)


def test_only_members_are_offered_it(sub):
    p = sub
    for more in ({"plan": "free", "why": "free"}, {"why": "comped"}, {"reload": None}, {"pack_review": True}):
        p.show(**more)
        assert p.part.count() == 0
    p.evaluate("billing = {}; renderSubscription()")            # a server that has none
    assert p.part.count() == 0
    p.show(pack_review=True, reload=ON)                         # it can still be turned off
    assert on(p)


def test_an_answer_that_brought_a_pack_says_so(sub):
    p = sub
    p.show(reload=ON)
    news = """([was, now]) => { document.querySelectorAll(".say").forEach(x => x.remove());
        return [reloadNews(was && {reload:was}, now && {reload:now}), document.querySelector(".say")?.textContent]; }"""
    last = {"at": 1798000000, "points": 8000, "cents": 1200}
    assert p.evaluate(news, [ON, {**ON, "last": last}]) == [True, "Automatic reload bought 8,000 Credits for $12."]
    said, text = p.evaluate(news, [ON, {**ON, "on": False, "off": "declined"}])
    assert said and text.startswith("Automatic reload: It went off because a payment")
    for was, now in ((ON, ON), ({**ON, "last": last}, {**ON, "last": last}), (None, ON), (ON, None), ({**ON, "on": False}, OFF)):
        assert p.evaluate(news, [was, now]) == [False, None]


@pytest.mark.parametrize("lang, words", [("zh-Hans", ["自动加购点数", "我同意", "开启并付款 $3", "每个自然月最多 $15"]),
                                         ("zh-Hant", ["自動加購點數", "我同意", "開啟並付款 $3", "每個自然月最多 $15"])])
def test_in_chinese(sub, lang, words):
    p = sub
    p.show(lang, points_used=2400)
    p.choose()
    text = p.locator("#modalBody").inner_text()
    assert all(word in text for word in words) and "undefined" not in text and "Credits" not in text
    p.click("#rlNo")
    p.show(lang, reload={**ON, "full": True, "off": "declined", "last": {"at": 1798000000, "points": 2000, "cents": 300}})
    text = p.part.inner_text()
    assert "undefined" not in text and "Credits" not in text and "500" in text and "$15" in text
