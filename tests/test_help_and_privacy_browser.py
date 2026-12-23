"""Exercise the desktop settings UI without sending feedback or granting real access."""
import pytest

from test_phone_ui import browser, playwright  # noqa: F401

from deskmemory import cloud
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
            if (url === "/api/capture/consent" && opts.method === "POST")
                return Response.json({capture_enabled:JSON.parse(opts.body).enabled});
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


@pytest.mark.parametrize("choice", ("welNext", "welLocal", "welNo"))
def test_welcome_waits_for_confirmation_before_saving_ai_choice(desktop, choice):
    page = desktop
    page.set_viewport_size({"width": 800, "height": 520})
    page.evaluate("""() => {
        Object.assign(settings, {capture_supported:true, capture_enabled:null, offer_mac_login:false});
        playWelcome();
    }""")
    primary = page.locator("#welNext")
    playwright.expect(primary).to_be_focused()
    playwright.expect(primary).to_have_text("开启记录和 AI 自动整理")
    for word in ("AI 服务商", "Claude 或 Gemini", "不发截图", "不会出售", "训练 AI", "可能有遗漏"):
        playwright.expect(page.locator("#welSay .consent")).to_contain_text(word)
    for button in ("#welNext", "#welLocal", "#welNo"):
        playwright.expect(page.locator(button)).to_be_in_viewport(ratio=1)
    assert page.evaluate("[settings.capture_enabled, changes]") == [None, []]
    if choice == "welNext":
        page.keyboard.press("Enter")
    else:
        page.locator("#" + choice).click()
    playwright.expect(primary).to_have_count(0)
    assert page.evaluate("settings.capture_enabled") is (choice != "welNo")
    assert page.evaluate("changes") == ([{"ai_enabled": True}] if choice == "welNext" else [])


def test_privacy_has_no_recording_switch_or_history_import(desktop):
    page = desktop
    page.evaluate("""() => {
        Object.assign(settings, {capture_supported:true, capture_enabled:true});
        openSettings("priv");
    }""")
    playwright.expect(page.locator("#autoDiagTitle")).to_be_visible()
    for text in ("本机记录", "导入以前的浏览记录"):
        playwright.expect(page.locator("#main")).not_to_contain_text(text)
    # The first-run question no longer points to a setting that is gone.
    texts = page.evaluate("Object.values(I18N).map(x => x.consent).filter(Boolean)")
    assert len(texts) == 3
    assert not any(gone in text for text in texts for gone in ("→", "Earlier browser", "导入", "匯入"))


@pytest.mark.parametrize("language,turn_on,pause", [
    ("zh-Hans", "开启录制", "暂停录制"), ("zh-Hant", "開啟錄製", "暫停錄製"), ("en", "Turn on recording", "Pause recording"),
])
def test_recording_left_off_can_be_turned_on_from_general(desktop, language, turn_on, pause):
    page = desktop
    page.evaluate("""language => {
        LANG = language;
        applyLang();
        Object.assign(settings, {capture_supported:true, capture_enabled:false});
        const request = window.fetch;
        window.fetch = async (url, opts = {}) => url === "/api/system"
            ? Response.json({recorder:{paused:!settings.capture_enabled, kept:0}, safe_mode:false, autostart:true})
            : request(url, opts);
        openSettings("general");
    }""", language)
    button, dialog = page.locator("#sPause"), page.locator("dialog.privacyChoice")
    playwright.expect(button).to_have_text(turn_on)
    for dismiss in (lambda: page.keyboard.press("Escape"), lambda: dialog.locator("[data-no]").click()):
        button.click()
        playwright.expect(dialog.locator("p")).to_have_text(page.evaluate("t('consent')"))
        dismiss()
        playwright.expect(dialog).to_have_count(0)
        assert page.evaluate("settings.capture_enabled") is False
        playwright.expect(button).to_have_text(turn_on)
    button.click()
    dialog.locator("[data-yes]").click()
    playwright.expect(button).to_have_text(pause)
    assert page.evaluate("settings.capture_enabled") is True


def test_only_general_controls_automatic_ai_and_remembers_the_choice(desktop):
    page = desktop
    page.evaluate('openSettings("general")')
    playwright.expect(page.locator("#autoTodo")).to_be_checked()
    switch = page.get_by_role("checkbox", name="AI 自动整理", exact=True)

    def visit_privacy_and_return():
        before = page.evaluate("changes")
        page.locator("#sPriv").click()
        playwright.expect(page.locator("#autoDiagTitle")).to_be_visible()
        playwright.expect(page.locator("#manageAI")).to_have_count(0)
        playwright.expect(page.get_by_role("heading", name="后台 AI 数据权限")).to_have_count(0)
        page.locator("#sGeneral").click()
        playwright.expect(switch).to_be_visible()
        assert page.evaluate("changes") == before

    playwright.expect(switch).not_to_be_checked()
    for word in ("每日小结", "周报", "待办", "还没回复的邮件", "AI 服务商", "不发截图", "不会出售", "训练 AI"):
        playwright.expect(page.locator("#autoAIDesc")).to_contain_text(word)
    switch.click()
    page.locator("dialog.privacyChoice [data-no]").click()
    playwright.expect(switch).not_to_be_checked()
    visit_privacy_and_return()
    playwright.expect(switch).not_to_be_checked()
    assert page.evaluate("changes") == []
    switch.click()
    page.locator("dialog.privacyChoice [data-yes]").click()
    playwright.expect(switch).to_be_enabled()
    playwright.expect(switch).to_be_checked()
    assert page.evaluate("changes") == [{"ai_enabled": True}]

    visit_privacy_and_return()
    playwright.expect(switch).to_be_checked()
    switch.click()
    playwright.expect(switch).to_be_enabled()
    playwright.expect(switch).not_to_be_checked()
    visit_privacy_and_return()
    playwright.expect(switch).not_to_be_checked()
    playwright.expect(page.locator("#autoTodo")).to_be_checked()
    assert page.evaluate("changes") == [{"ai_enabled": True}, {"ai_enabled": False}]


def test_failed_ai_write_restores_the_saved_choice(desktop):
    page = desktop
    page.evaluate("""() => {
        settings.ai_enabled = true;
        window.fetch = async () => Response.json({error:"busy"});
        openSettings("general");
    }""")
    switch = page.locator("#automaticSummaries")
    switch.click()
    playwright.expect(switch).to_be_enabled()
    playwright.expect(switch).to_be_checked()
    assert page.evaluate("settings.ai_enabled") is True


@pytest.mark.parametrize("language", ("zh-Hans", "zh-Hant", "en"))
def test_capture_interval_explains_every_choice(desktop, language):
    page = desktop
    page.evaluate("""language => {
        LANG = language;
        settings.capture_every = 5;
        captureEveryBox();
    }""", language)
    notes = page.locator("#ceNotes")
    playwright.expect(notes.locator("dt")).to_have_text(page.locator("#ceChoices button").all_inner_texts())
    texts = notes.locator("dd").all_inner_texts()
    assert len(set(texts)) == 3
    assert not any(text.startswith("ce") for text in texts)       # t() gives the key back when a text is missing


@pytest.mark.parametrize("language,label", [
    ("zh-Hans", "每 30 分钟自动上传"), ("zh-Hant", "每 30 分鐘自動上傳"), ("en", "Upload automatically every 30 minutes"),
])
def test_automatic_upload_is_one_switch(desktop, language, label):
    page = desktop
    page.evaluate("""language => {
        LANG = language;
        applyLang();
        window.reject = false;
        const request = window.fetch;
        window.fetch = async (url, opts = {}) => {
            if (url === "/api/cloud") return Response.json({on:true, last:Date.now()/1000 - 1500, last_bytes:492e6});
            if (url === "/api/cloud/space") return Response.json({error:"offline"});
            if (reject && url === "/api/settings") return Response.json({error:"busy"});
            return request(url, opts);
        };
        openSettings("backup");
    }""", language)
    switch = page.get_by_role("checkbox", name=label, exact=True)
    playwright.expect(switch).to_be_checked()
    playwright.expect(page.locator("#cloudCard input")).to_have_count(1)
    switch.click()
    playwright.expect(switch).to_be_enabled()
    playwright.expect(switch).not_to_be_checked()
    assert page.evaluate("changes") == [{"cloud_auto": False}]
    # It stays off after leaving the page, and a change that isn't saved goes back.
    page.evaluate('openSettings("help"); openSettings("backup"); reject = true')
    playwright.expect(switch).not_to_be_checked()
    switch.click()
    playwright.expect(page.locator(".say", has_text=page.evaluate("t('saveChoiceError')"))).to_be_visible()
    playwright.expect(switch).not_to_be_checked()
    assert page.evaluate("settings.cloud_auto") is False


@pytest.mark.parametrize("language,every", [
    ("zh-Hans", "每 {} 分钟自动备份"), ("zh-Hant", "每 {} 分鐘自動備份"), ("en", "Every {} minutes, automatically"),
])
def test_the_backup_popup_says_how_often_it_uploads(desktop, language, every):
    page = desktop
    minutes = cloud.EVERY // 60
    page.evaluate("""language => {
        LANG = language;
        applyLang();
        me = {signed_in:true};
        window.draw = () => { cloudDraw("why", {estimate:492e6}); $("modal").classList.add("on"); };
        draw();
    }""", language)
    points = page.locator(".cloudbox .cbpts li")
    playwright.expect(points).to_have_count(3)
    playwright.expect(points.last).to_contain_text(every.format(minutes))
    for said in page.evaluate("[t('cbDoneBody', '492 MB'), t('cbOnBody')]"):
        assert f" {minutes} " in said
    # Someone who turned automatic uploads off isn't promised them.
    page.evaluate("settings.cloud_auto = false; draw()")
    playwright.expect(points).to_have_count(2)


@pytest.mark.parametrize("language,detected,suggest", [
    ("zh-Hans", "检测到", "建议"), ("zh-Hant", "偵測到", "建議"), ("en", "", "Try"),
])
def test_notice_measurements_and_cleanup_actions(desktop, language, detected, suggest):
    page = desktop
    notices = page.evaluate("""lang => {
        LANG = lang;
        const sample = (kind, ...args) => {
            const [, title, body, [action]] = NT[kind](args);
            return {title, body, action};
        };
        return {
            pause: sample("diskfull", "0.4 GB"), low: sample("lowdisk", "4 GB"),
            full: sample("drivefull"), reserve: sample("drivelow"),
            folder: sample("folder", "old", "new"), boot: sample("boot"),
            auto: sample("tidyday", "9 GB", "auto"), ask: sample("tidyday", "9 GB", "ask"),
            off: sample("tidyday", "9 GB", "off"),
            memory: sample("pcfit", "capture_every", "10", "ram", "4 GB"),
            cores: sample("pcfit", "capture_every", "10", "cores", "2")
        };
    }""", language)
    for entry in notices.values():
        assert entry["title"].startswith(detected)
        assert not any(word in str(entry) for word in ("{0}", "{1}", "undefined", "为了避免", "為了避免"))
    assert "500 MB" in notices["reserve"]["title"]
    assert "0.4 GB" in notices["pause"]["body"]
    assert "4 GB" in notices["memory"]["title"]
    for key in ("memory", "cores"):
        assert suggest in notices[key]["body"]
    assert len({notices[k]["action"] for k in ("auto", "ask", "off")}) == 3
    if language == "zh-Hans":
        assert "已改为每天清理" in notices["auto"]["title"]
        assert "仍按你设置" in notices["ask"]["body"]
        assert "还没开启" in notices["off"]["body"]
        page.evaluate("""() => {
            renderAccount();
            notices = {items:[{id:"test", kind:"tidyday", args:["9 GB", "off"]}]};
            popReady = true;
            popNew();
        }""")
        playwright.expect(page.locator("#wkPop .wkpgo")).to_contain_text(notices["off"]["action"])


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
