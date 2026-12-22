"""Exercise the desktop settings UI without sending feedback or granting real access."""
import pytest

from test_phone_ui import browser, playwright  # noqa: F401

from deskmemory.web import page_html


@pytest.fixture
def desktop(browser, tmp_path):
    page = browser.new_page(viewport={"width": 1180, "height": 830}, reduced_motion="reduce")
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # Keep unrelated boot requests pending. Exercise the real API wrapper and UI.
    page.add_init_script("""
        window.changes = [];
        window.submissions = [];
        window.usage = {used:0, limit:3, remaining:3, retry_after:0,
                        reset_at:Math.floor(Date.now()/1000) + 3600};
        window.fetch = async (url, opts = {}) => {
            if (url === "/api/privacy")
                return Response.json({apps:[], titles:[], sites:[], folders:[], files:[], seen:[]});
            if (url === "/api/settings" && opts.method === "POST") {
                const patch = JSON.parse(opts.body);
                changes.push(patch);
                return Response.json({...settings, ...patch});
            }
            if (url === "/api/feedback/usage" && !opts.method) return Response.json(usage);
            if (url === "/api/feedback" && opts.method === "POST") {
                submissions.push(JSON.parse(opts.body));
                if (!usage.remaining) return Response.json({error:"feedback_limit", status:429});
                usage.used++; usage.remaining--; usage.retry_after = 60;
                return Response.json({ok:true});
            }
            return new Promise(() => {});
        }
    """)
    page.route("**/*", lambda route: route.fulfill(body=page_html(tmp_path),
                                                    content_type="text/html; charset=utf-8"))
    page.goto("http://localhost:8410/?t=fixture")
    page.evaluate("""() => {
        UNLOCK = "desktop-only";
        LANG = "zh-Hans";
        settings.ai_enabled = false;
        applyLang();
        document.body.classList.remove("boot");
    }""")
    yield page
    page.close()
    assert not errors


def test_background_ai_permission_is_separate_and_revocable(desktop):
    page = desktop
    page.evaluate('openSettings("general")')
    playwright.expect(page.locator("#autoTodo")).to_be_checked()
    assert page.locator("#automaticSummaries, #manageAI").count() == 0
    page.locator("#sPriv").click()
    permission = page.locator("#manageAI")
    grant = permission.inner_text()
    permission.click()
    page.locator("dialog.privacyChoice [data-no]").click()
    playwright.expect(permission).to_be_enabled()
    assert page.evaluate("changes") == []

    permission.click()
    page.locator("dialog.privacyChoice [data-yes]").click()
    playwright.expect(permission).to_have_text("撤回授权")
    assert page.evaluate("changes") == [{"ai_enabled": True}]
    permission.click()
    playwright.expect(permission).to_have_text(grant)
    assert page.evaluate("changes") == [{"ai_enabled": True}, {"ai_enabled": False}]


def _write_feedback(page):
    page.evaluate('openSettings("help")')
    playwright.expect(page.locator("#fbUsage")).to_contain_text("0/3")
    playwright.expect(page.locator("#fbSend")).to_be_enabled()
    page.locator("#fbText").fill("测试反馈")
    page.locator("#fbContact").fill("feedback@example.org")


def test_feedback_count_and_cooldown_after_submission(desktop):
    page = desktop
    page.clock.install()
    _write_feedback(page)
    page.locator("#fbSend").click()
    usage = page.locator("#fbUsage")
    playwright.expect(usage).to_contain_text("1/3")
    playwright.expect(usage).to_contain_text("还可提交 2 次")
    assert page.evaluate("submissions.map(x => x.text)") == ["测试反馈"]

    page.locator("#sGeneral").click()
    page.locator("#sHelp").click()
    playwright.expect(usage).to_contain_text("秒后可再次提交")
    playwright.expect(page.locator("#fbSend")).to_be_disabled()
    playwright.expect(page.locator("#fbText")).to_have_value("")
    page.clock.fast_forward(61_000)
    playwright.expect(page.locator("#fbSend")).to_be_enabled()


def test_feedback_rejection_preserves_draft_and_refreshes_limit(desktop):
    page = desktop
    _write_feedback(page)
    # Another device used the remaining allowance while this form was open.
    page.evaluate("Object.assign(usage, {used:3, remaining:0, retry_after:3600})")
    page.locator("#fbSend").click()
    playwright.expect(page.locator("#fbUsage")).to_contain_text("3/3")
    playwright.expect(page.locator("#fbUsage")).to_contain_text("恢复额度")
    playwright.expect(page.locator("#fbSend")).to_be_disabled()
    playwright.expect(page.locator("#fbErr")).to_be_visible()
    playwright.expect(page.locator("#fbText")).to_have_value("测试反馈")
    playwright.expect(page.locator("#fbContact")).to_have_value("feedback@example.org")
