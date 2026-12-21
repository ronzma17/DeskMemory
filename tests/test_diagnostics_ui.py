"""Exercise the desktop consent dialog without sending any reports."""
import pytest

from test_phone_ui import browser  # noqa: F401


@pytest.mark.parametrize("lang,report,buttons,allow", [
    ("zh-Hans", "崩溃或错误报告", ["不允许", "允许"], False),
    ("zh-Hant", "當機或錯誤報告", ["不允許", "允許"], True),
    ("en", "crash and error reports", ["Don’t allow", "Allow"], True),
])
def test_automatic_report_choice(browser, tmp_path, lang, report, buttons, allow):
    from deskmemory.web import page_html

    page = browser.new_page(reduced_motion="reduce")
    page.set_default_timeout(5000)
    page.add_init_script("""
        window.choices = [];
        window.fetch = async (url, opts) => {
            if (url === "/api/diagnostics/prompt") return Response.json({due:true});
            if (url === "/api/diagnostics" && opts?.body) {
                const {enabled} = JSON.parse(opts.body);
                choices.push(enabled);
                return Response.json({enabled});
            }
            return new Promise(()=>{});
        };
    """)
    page.route("**/*", lambda r: r.fulfill(body=page_html(tmp_path), content_type="text/html; charset=utf-8"))
    try:
        page.goto("http://localhost:8410/?t=fixture")
        page.evaluate("""async lang => {
            UNLOCK = "test"; LANG = lang; applyLang(); document.body.classList.remove("boot");
            await askDiagnostics(diagOpening);
        }""", lang)
        page.wait_for_selector("#modal.on #diagQuestion")
        question = page.locator("#diagQuestion summary")
        assert question.locator("span").inner_text() == report
        assert page.locator("#modalBody button").all_text_contents() == buttons
        assert page.inner_text("#modalBody").splitlines() == [question.inner_text(), *buttons]
        question.click()
        assert page.is_visible("#diagQuestion a[href$='/privacy.html']")
        assert page.evaluate("choices") == []
        page.click("#diagYes" if allow else "#diagNo")
        page.wait_for_selector("#modal", state="hidden")
        assert page.evaluate("choices") == [allow]
    finally:
        page.close()
