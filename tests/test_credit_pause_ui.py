"""Exercise both desktop AI composers without a real relay or checkout."""
import pytest

from deskmemory.web import page_html
from test_phone_ui import browser, playwright  # noqa: F401


@pytest.fixture
def chat(browser, tmp_path):
    page = browser.new_page(viewport={"width": 1060, "height": 760}, reduced_motion="reduce")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(4000)
    page.route("**/*", lambda r: r.fulfill(body=page_html(tmp_path), content_type="text/html; charset=utf-8"))
    page.add_init_script("""
        window.sent = [];
        window.current = {user:"owner", signed_in:true, ai:true, why:"paid", plan:"pro",
            points_limit:9000, points_used:9000, credits:0, per:"month",
            resets_at:Math.floor(Date.now()/1000)+86400, models:[{id:"auto"}]};
        window.pause = {error:"credits",quota:"points",paused:true,resume_id:"local-ref",required_points:40,
            expires_at:Math.floor(Date.now()/1000)+35*86400};
        window.reads = 0;
        window.fetch = async (path, opts) => {
            if (path === "/api/chats") return Response.json({chats:[]});
            if (path === "/api/me?fresh=1") {
                ++reads;
                if (window.unavailable) throw Error("offline");
                if (window.hold) return new Promise(resolve => {window.resolveBalance = () => resolve(Response.json(current))});
                return Response.json(current);
            }
            if (path === "/api/ask") {
                const b = JSON.parse(opts.body);
                sent.push(b);
                if (!b.resume_id) return Response.json({...pause, online:b.online});
                if (window.repause) return Response.json({...pause, required_points:60, resume_id:"new-ref"});
                return Response.json({answer:"Done",points:40,model:"test",s:0.1});
            }
            return new Promise(()=>{});
        };
    """)
    page.goto("http://localhost:8410/?t=pause")
    page.evaluate("""() => {
        me = {...current};
        settings.ai_enabled = true;
        LANG="zh-Hans"; applyLang();
        document.body.classList.remove("boot");
        setPage("chats");newChat();renderChat();
    }""")
    yield page
    page.close()
    assert not errors


@pytest.mark.parametrize(("language", "reset", "deadline", "no_source"), [
    ("en", "Resets", "Resume by", "only AI usage"),
    ("zh-Hans", "重置", "前继续", "只按 AI 用量"),
    ("zh-Hant", "重設", "前繼續", "只按 AI 用量"),
])
def test_online_rates_and_pause_dates(chat, language, reset, deadline, no_source):
    p = chat
    p.evaluate("lang => { LANG=lang; applyLang(); }", language)
    p.click("#mAsk")
    p.click("#webBtn")
    for selector in ("#webBtn", "#cWeb", "#tools .askSharing", "#cForm .askSharing"):
        quote = p.get_attribute(selector, "title")
        assert all(text in quote for text in ("20", "40", no_source))
    assert p.evaluate("sent") == []
    p.fill("#q", "Today's headlines")
    p.press("#q", "Enter")
    p.locator("[data-action=addCredits]").wait_for()
    assert not p.locator("dialog[open], .webQuery").count()
    for meter in ("#ptsLeft", "#chatUsage"):
        playwright.expect(p.locator(meter)).to_be_visible()
        assert "100%" in p.get_attribute(meter, "aria-label")
    dates = p.inner_text(".creditPause .meta")
    assert reset in dates and deadline in dates
    p.evaluate("current.credits=40; checkChatCredits()")
    p.locator("[data-action=resume]").wait_for()
    dates = p.inner_text(".creditPause .meta")
    assert reset not in dates and deadline in dates
    assert p.evaluate("sent.length") == 1


def test_empty_and_insufficient_pack_require_manual_continue(chat):
    p = chat
    p.click("#mAsk")
    p.click("#webBtn")
    p.fill("#q", "Today's headlines")
    p.press("#q", "Enter")
    p.locator(".creditPause [data-action=addCredits]").wait_for()
    p.wait_for_function("reads >= 2 && !asking[chatId]")
    assert p.locator(".creditPause button:visible").count() == 1
    assert p.locator("[data-action=resume]").count() == 0
    assert p.evaluate("sent.length") == 1
    assert p.evaluate("sent[0].q") == "Today's headlines"
    assert p.evaluate("sent[0].online") is True
    assert not p.locator("dialog[open], .webQuery").count()
    p.click(".creditPause button")
    assert p.locator("#modalBody [data-pack]").count() == 4
    assert "不自动续费" in p.inner_text("#modalBody")
    p.click("#usageLater")
    p.evaluate("current.credits=39; window.dispatchEvent(new Event('focus'))")
    p.wait_for_function("document.querySelector('.creditPause')?.innerText.includes('39')")
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("current.credits=40; window.dispatchEvent(new Event('focus'))")
    p.locator("[data-action=resume]").wait_for()
    assert p.evaluate("sent.length") == 1
    p.fill("#cIn","a separate draft")
    p.evaluate("attachment = {name:'different.txt', text:'not the original attachment'}")
    p.evaluate("const b=document.querySelector('[data-action=resume]'); b.click(); b.click();")
    p.wait_for_function("document.querySelector('.answer')?.innerText.includes('Done')")
    first, resume = p.evaluate("sent")
    assert resume == dict(c=first["c"], resume_id="local-ref", interactive=True)
    assert p.locator("#chatScroll .me").count() == 1
    assert p.input_value("#cIn") == "a separate draft"
    assert p.evaluate("attachment.name") == "different.txt"
    assert p.locator(".creditPause").count() == 0


def test_stale_offline_account_and_preview_cannot_continue(chat):
    p = chat
    p.evaluate("me.credits=500; window.unavailable=true")
    p.fill("#cIn","Please continue my task")
    p.press("#cIn","Enter")
    p.locator("[data-action=addCredits]").wait_for()
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("window.unavailable=false; current.credits=40; current.user='other'; checkChatCredits()")
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("current.user='owner'; current.preview='max'; checkChatCredits()")
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("delete current.preview; checkChatCredits()")
    p.locator("[data-action=resume]").wait_for()
    # Another window used the balance between the status check and the click.
    p.evaluate("current.credits=0")
    p.click("[data-action=resume]")
    p.wait_for_function("!asking[chatId] && document.querySelector('[data-action=addCredits]')")
    assert p.evaluate("sent.length") == 1
    p.evaluate("current.credits=90; checkChatCredits()")
    p.locator("[data-action=resume]").wait_for()
    p.evaluate("window.hold=true; document.querySelector('[data-action=resume]').click()")
    p.wait_for_function("!!window.resolveBalance")
    p.evaluate("me.user='other'; window.resolveBalance()")
    p.wait_for_function("!asking[chatId]")
    assert p.evaluate("sent.length") == 1


def test_reopen_repause_and_expiry(chat):
    p = chat
    p.evaluate("""() => {
        LANG='en';
        current.credits = 50;
        thread=[{q:'Saved question',...pause}];
        window.repause=true;
        renderChat();
    }""")
    p.click("[data-action=resume]")
    p.wait_for_function("thread[0]?.resume_id === 'new-ref' && !asking[chatId]")
    assert p.locator("#chatScroll .me").count() == 1
    assert "60" in p.inner_text(".creditPause")
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("thread[0].expires_at=1; current.credits=90; checkChatCredits()")
    assert "expired" in p.inner_text(".creditPause")
    assert p.locator(".creditPause button:visible").count() == 0
    assert p.evaluate("sent.length") == 1


def test_gift_discloses_plan_requirement_before_opening_explanation(chat):
    p = chat
    p.evaluate("""() => {
        Object.assign(current, {plan:"welcome", why:"welcome", per:"gift"});
        me = {...current};
    }""")
    p.fill("#cIn", "A question without enough gift points")
    p.press("#cIn", "Enter")
    p.wait_for_function("reads >= 2 && !asking[chatId]")
    assert "仅限 Pro / Max" in p.inner_text(".creditPause [data-action=addCredits]")
    assert "重置" not in p.inner_text(".creditPause")
    p.click(".creditPause button")
    p.locator("#pnLater").wait_for()
    assert p.locator("#modalBody [data-pack]").count() == 0
    assert p.evaluate("sent.length") == 1


def test_preview_never_creates_paid_turn_or_enables_continue(chat):
    p = chat
    p.evaluate("me.preview='out'; current.credits=100")
    p.fill("#cIn", "Try the preview")
    p.press("#cIn", "Enter")
    p.locator(".creditPause [data-action=addCredits]").wait_for()
    p.evaluate("checkChatCredits()")
    assert p.locator("[data-action=resume]").count() == 0
    assert p.evaluate("sent.length") == 0


def test_subscription_reset_enables_resume_without_automatically_spending(chat):
    p = chat
    p.evaluate("""() => {
        current.resets_at = Date.now()/1000 + 0.4;
        thread=[{q:'Already approved question', ...pause}];
        renderChat();
    }""")
    p.wait_for_function("document.querySelector('.creditPause')?.innerText.includes('剩余 0')")
    assert p.locator("[data-action=resume]").count() == 0
    p.evaluate("current.points_used=0; current.resets_at+=30*86400")
    p.locator("[data-action=resume]").wait_for()
    assert p.evaluate("sent.length") == 0
