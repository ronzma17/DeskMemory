"""The real desktop update page, with synthetic tray responses and no external downloads."""
import pytest

playwright = pytest.importorskip("playwright.sync_api")
from test_phone_ui import browser  # noqa: E402,F401

see = playwright.expect


@pytest.fixture
def updates(browser, tmp_path):
    from deskmemory.web import page_html

    page = browser.new_page(viewport={"width": 1200, "height": 820}, reduced_motion="reduce")
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("""
        window.updCalls = [];
        window.updFlags = {seen:"0.3.2",welcomed:"1"};
        window.updWrites = [];
        window.testLog = {version:"0.3.2",store:false,can_download:true,
            repo:"https://github.com/ronzma17/DeskMemory",entries:[]};
        window.testRelease = {newer:true,latest:"1.0.1",date:"2026-12-21",self_update:true,
              notes:"**Full Changelog**: https://github.com/ronzma17/DeskMemory/compare/v0.3.2...v1.0.1"};
        window.testProgress = {phase:"idle"};
        window.fetch = async (url, opts) => {
            if (window.testNotices && url==="/api/notices") {
                if (JSON.parse(opts?.body||"{}").op==="read") testNotices={unread:0,items:testNotices.items.map(n=>({...n,read:true}))};
                return Response.json(testNotices);
            }
            if (window.testIncoming && url==="/api/account/incoming") return Response.json(testIncoming);
            if (url==="/api/lock") return new Promise(r=>window.bootDesktop=()=>r(Response.json({on:false})));
            if (url==="/api/settings") return Response.json({lang:"zh-Hans",skip_login:!!opts?.body});
            if (url.split("?")[0]==="/api/me") return Response.json({signed_in:false,has_token:false});
            if (url==="/api/changelog") return Response.json(testLog);
            if (url==="/api/flag" && opts?.body) {
                const {name,value}=JSON.parse(opts.body);
                updWrites.push(name);
                updFlags[name]=value;
                return Response.json({value});
            }
            if (url.startsWith("/api/flag?name=")) {
                const name=url.split("=")[1];
                if (window.delayFlag===name) await new Promise(r=>window.resumeFlag=r);
                return Response.json({value:updFlags[name]||"",on:updFlags[name]==="1"});
            }
            if (url.startsWith("/api/update")) {
                updCalls.push(url);
                if (url==="/api/update" && updFlags.upd_auto==="0") return Response.json({off:true});
                if(url==="/api/update/progress") return Response.json(testProgress);
                if(url==="/api/update/start" || url==="/api/update/install")
                    return Response.json(testProgress={phase:url.endsWith("start")?"downloading":"installing",
                                                        version:"1.0.1",done:5,total:10});
                if (window.holdUpdate) await new Promise(r=>window.resumeUpdate=r);
                return Response.json(testRelease);
            }
            return new Promise(()=>{});
        };
    """)
    page.route("**/*", lambda r: r.fulfill(body=page_html(tmp_path), content_type="text/html; charset=utf-8"))
    page.goto("http://localhost:8410/?t=fixture")
    page.evaluate("""() => {
        UNLOCK='test'; LANG='zh-Hans'; applyLang(); document.body.classList.remove("boot");
    }""")
    yield page
    page.close()
    assert not errors


def test_download_is_visible_and_install_is_explicit(updates):
    p = updates
    p.evaluate("""() => {
        updFlags.upd_download="0";
        openSettings("upd");
    }""")
    p.wait_for_selector("#updOne")
    assert not p.query_selector("#updAuto,#updDownload,#updBeta")
    assert p.is_visible("#updGo")
    assert "Full Changelog" not in p.inner_text(".updbox")
    assert p.inner_text("#updOne") == "下载更新"
    p.click("#updOne")
    p.wait_for_selector('.releaseBar[aria-valuenow="50"]')
    assert p.is_disabled("#updOne") and "50%" in p.inner_text("#updOne")
    p.evaluate("async () => { testProgress.phase='checking'; await watchUpdate(); }")
    assert "校验" in p.inner_text("#updOne") and p.is_disabled("#updOne")
    p.evaluate("async () => { testProgress.phase='ready'; await watchUpdate(); }")
    assert p.inner_text("#updOne") == "安装并重启"
    assert p.evaluate("updCalls.filter(x=>x.endsWith('/install')||x.endsWith('/start'))") == ["/api/update/start"]
    p.click("#updOne")
    p.wait_for_function("releaseState.phase==='installing'")
    assert p.evaluate("updCalls.filter(x=>x.endsWith('/install')).length") == 1


def test_tray_progress_survives_an_empty_release_cache(updates):
    p = updates
    p.evaluate("""() => {
        updFlags.upd_auto="0";
        testProgress={phase:"deferred",version:"1.0.1",waiting:"restore"};
        openSettings("upd");
    }""")
    p.wait_for_selector("#updOne")
    assert "恢复" in p.inner_text("#updProg") and p.is_disabled("#updOne")
    p.evaluate("async () => {testProgress={phase:'ready',version:'1.0.1'}; await watchUpdate()}")
    assert p.is_enabled("#updOne") and p.inner_text("#updOne") == "安装并重启"
    assert set(p.evaluate("updCalls")) == {"/api/update", "/api/update/progress"}


def test_installer_fallback_explains_and_fits_a_small_window(updates):
    p = updates
    p.set_viewport_size({"width": 760, "height": 640})
    p.evaluate("""() => {
        testLog.can_download=false; testLog.update_block="permission";
        Object.assign(testRelease,{self_update:false, installer_url:testLog.repo+"/releases/download/v1.0.1/DeskMemory-Setup.exe"});
        testRelease.notes+="\\n"+"<b>test</b>".repeat(40);
        openSettings("upd");
    }""")
    p.wait_for_selector("#updInstaller")
    assert p.get_attribute("#updInstaller", "href").endswith("/v1.0.1/DeskMemory-Setup.exe")
    assert "写入权限" in p.inner_text(".updbox")
    assert not p.query_selector("#updDownload,#updOne")
    assert not p.query_selector(".relnotes b")
    assert p.locator(".relnotes").evaluate("e=>e.scrollWidth<=e.clientWidth")
    assert p.locator(".updbox").bounding_box()["y"] < p.locator(".vlog").bounding_box()["y"]


def test_store_install_has_no_standalone_updater(updates):
    p = updates
    p.evaluate("() => { testLog.store=true; openSettings('upd'); }")
    p.wait_for_selector(".updbox")
    assert "Microsoft Store" in p.inner_text(".updbox")
    assert not p.query_selector("#updGo, #updOne, #updInstaller, #updDownload")
    assert not p.evaluate("updCalls")


def test_permission_change_replaces_failed_retry_with_installer(updates):
    p = updates
    p.evaluate("""() => {
        testProgress={phase:"error",version:"1.0.1",error:"permission"};
        testRelease.installer_url=testLog.repo+"/releases/download/v1.0.1/DeskMemory-Setup.exe";
        openSettings("upd");
    }""")
    p.wait_for_selector('.updLinks a[href$="Setup.exe"]')
    assert p.inner_text("#updOne") == "再试一次"
    p.evaluate('Object.assign(testRelease, {self_update:false, update_block:"permission"})')
    p.click("#updGo")
    p.wait_for_selector("#updInstaller")
    assert "写入权限" in p.inner_text("#updRes")
    assert not p.query_selector("#updOne")


@pytest.mark.parametrize("prompt", ["available", "ready", "whatsnew"])
def test_login_hides_updates_until_main_window_is_visible(updates, prompt):
    p = updates
    p.evaluate("""prompt => {
        if(prompt==="ready") testProgress={phase:"ready",version:"1.0.1"};
        if(prompt==="whatsnew") {
            updFlags.seen="0.3.1";
            testLog.entries=[{version:testLog.version,items:{en:["Changes"]}}];
        }
        showToday=async()=>{mainFor("today").textContent="Today";};
        document.body.classList.add("boot");
        bootDesktop();
    }""", prompt)
    p.wait_for_selector("#lgSkip")
    p.wait_for_function("!document.body.classList.contains('boot')")
    assert not p.query_selector("#updToast,#modal.on #wnOk,#readyInBell")
    assert not p.evaluate("updCalls.length || updWrites.includes('seen') || updWrites.includes('upd_toast')")
    p.evaluate("document.body.classList.add('prewel')")
    p.click("#lgSkip")
    p.wait_for_function("popReady && !document.body.classList.contains('auth')")
    assert not p.query_selector("#updToast,#modal.on #wnOk")
    assert not p.evaluate("updCalls.length")
    p.evaluate("document.body.classList.remove('prewel')")
    selector = {"available": "#updToast", "ready": "#updToast [data-install]", "whatsnew": "#modal.on #wnOk"}
    p.wait_for_selector(selector[prompt])
    assert p.inner_text("#main") == "Today"
    assert p.evaluate("updCalls.filter(x=>x==='/api/update').length") == 1
    p.evaluate("showLogin()")
    p.wait_for_selector("#lgSkip")
    assert not p.query_selector("#updToast,#modal.on #wnOk,#readyInBell")


def test_update_that_arrives_during_signin_is_not_marked_seen(updates):
    p = updates
    p.evaluate("""() => {
        delayFlag="upd_toast";
        showToday=async()=>{mainFor("today").textContent="Today";};
        popSoon();
    }""")
    p.wait_for_function("typeof window.resumeFlag==='function'")
    p.evaluate("showLogin()")
    p.wait_for_selector("#lgSkip")
    p.evaluate("() => {delayFlag=''; resumeFlag();}")
    assert not p.query_selector("#updToast")
    assert not p.evaluate("updWrites.includes('upd_toast')")
    p.evaluate("() => {me={signed_in:true,user:'fixture'};return leaveAuth();}")
    p.wait_for_selector("#updToast")
    assert p.evaluate("updWrites.filter(x=>x==='upd_toast').length") == 1


# ---- what a press on "Check for updates" says ------------------------------------------------------
WORDS = {
    "en": ("Checking", "Looking for a newer version…", "The connection is slow. Waiting for GitHub, 20 seconds at most.",
           "✓ You have the latest version.", "Last checked: just now", "No update for this computer yet.", "Check for updates"),
    "zh-Hans": ("正在检查", "正在查看有没有新版本…", "网络有点慢，还在等 GitHub 回应，最多等 20 秒。",
                "✓ 已经是最新版本。", "上次检查：刚刚", "暂时没有适合这台电脑的更新。", "检查更新"),
    "zh-Hant": ("正在檢查", "正在查看有沒有新版本…", "網路有點慢，還在等 GitHub 回應，最多等 20 秒。",
                "✓ 已經是最新版本。", "上次檢查：剛剛", "暫時沒有適合這台電腦的更新。", "檢查更新"),
}


@pytest.fixture
def newest(updates):
    """This computer has the newest version already."""
    updates.evaluate("() => { Object.assign(testRelease, {newer:false, latest:'0.3.2', notes:'', at:Date.now()/1000}); }")
    updates.clock.install()
    return updates


def let_go(p):
    p.wait_for_function("() => typeof resumeUpdate==='function'")
    p.evaluate("() => { holdUpdate=false; resumeUpdate(); }")


@pytest.mark.parametrize("lang", WORDS)
def test_a_check_says_what_it_does_and_when_it_was(newest, lang):
    p = newest
    checking, looking, slow, latest, now, none, check = WORDS[lang]
    result, button = p.locator("#updRes"), p.locator("#updGo")
    p.evaluate("lang => { LANG=lang; applyLang(); openSettings('upd'); }", lang)
    see(result).to_contain_text(latest)
    see(result).to_contain_text(now)
    p.evaluate("() => { holdUpdate=true; }")
    button.click()
    see(result).to_have_text(looking)
    see(button).to_be_disabled()
    see(button).to_contain_text(checking)
    p.clock.fast_forward(4000)
    see(result).to_have_text(slow)
    let_go(p)
    see(result).to_contain_text(latest)
    see(result).to_contain_text(now)
    see(button).to_be_enabled()
    see(button).to_have_text(check)
    p.evaluate("() => { testRelease.latest=''; }")               # a release, but nothing in it for this computer
    button.click()
    see(result).to_contain_text(none)


def test_a_quick_answer_can_still_be_seen(newest):
    p = newest
    p.evaluate("openSettings('upd')")
    result = p.locator("#updRes")
    see(result).to_contain_text("已经是最新版本")
    p.clock.pause_at(p.evaluate("Date.now()") + 1000)
    p.click("#updGo")
    see(result).to_have_text("正在查看有没有新版本…")
    p.clock.run_for(600)
    see(result).to_have_text("正在查看有没有新版本…")
    p.clock.run_for(150)
    see(result).to_contain_text("已经是最新版本")
    see(p.locator("#updGo")).to_be_enabled()


def test_a_check_gives_up_after_20_seconds(newest):
    p = newest
    p.evaluate("openSettings('upd')")
    result, button = p.locator("#updRes"), p.locator("#updGo")
    see(result).to_contain_text("已经是最新版本")
    p.evaluate("() => { holdUpdate=true; }")
    button.click()
    p.clock.fast_forward(20000)
    see(result).to_contain_text("GitHub")
    see(result.locator(".meta")).not_to_contain_text("正在查看")
    see(button).to_be_enabled()
    see(button).to_have_text("检查更新")
    let_go(p)                                                    # late, but still an answer
    see(result).to_contain_text("已经是最新版本")


def test_a_press_during_the_pages_own_check_is_not_lost(newest):
    p = newest
    p.evaluate("() => { holdUpdate=true; openSettings('upd'); }")
    p.wait_for_function("() => updCalls.includes('/api/update')")
    p.click("#updGo")
    see(p.locator("#updRes")).to_have_text("正在查看有没有新版本…")
    let_go(p)
    see(p.locator("#updRes")).to_contain_text("已经是最新版本")
    see(p.locator("#updGo")).to_be_enabled()
    assert [x for x in p.evaluate("updCalls") if "progress" not in x] == ["/api/update", "/api/update?force=1"]


def test_a_known_update_stays_in_view_while_checking(updates):
    p = updates
    p.evaluate("() => { updFlags.upd_download='0'; openSettings('upd'); }")
    see(p.locator("#updOne")).to_have_text("下载更新")
    p.evaluate("() => { holdUpdate=true; }")
    p.click("#updGo")
    see(p.locator("#updGo")).to_be_disabled()
    see(p.locator("#updOne")).to_have_text("下载更新")
    let_go(p)
    see(p.locator("#updGo")).to_be_enabled()
    see(p.locator("#updOne")).to_have_text("下载更新")


def test_nothing_is_said_when_nobody_asked(newest):
    p = newest
    p.evaluate("() => { updFlags.upd_auto='0'; openSettings('upd'); }")
    p.wait_for_function("() => updInfo?.off")
    see(p.locator("#updRes")).to_be_empty()


def test_just_now_does_not_stay_for_hours(newest):
    p = newest
    p.evaluate("openSettings('upd')")
    see(p.locator("#updRes")).to_contain_text("上次检查：刚刚")
    p.clock.fast_forward("05:00")
    see(p.locator("#updRes")).to_contain_text("上次检查：5 分钟前")


# ---- the red dot on the speaker --------------------------------------------------------------------
@pytest.fixture
def speaker(updates):
    """The main window, signed out, with its speaker and nothing in it."""
    updates.evaluate("""() => {
        testNotices={items:[], unread:0}; updFlags.upd_toast="1.0.1"; me={signed_in:false}; renderAccount();
    }""")
    return updates


def dot(p):
    return see(p.locator("#bellBtn.hasnew"))


def note(kind, version, read=False):
    return {"id": 1, "kind": kind, "args": [version], "read": read, "ts": 1780000000}


def test_the_dot_for_a_new_version_goes_out_when_it_is_no_longer_news(speaker):
    p = speaker
    p.evaluate("note => { testNotices={items:[note], unread:1}; }", note("update", "1.0.1"))
    p.evaluate("async () => { await loadNotices(); await checkReleases(); }")
    dot(p).to_have_count(1)
    p.evaluate("() => { Object.assign(testRelease, {newer:false}); }")           # the installer brought it
    p.evaluate("checkReleases()")
    dot(p).to_have_count(0)
    p.click("#bellBtn")
    see(p.locator("#npanel")).to_contain_text("暂无通知")


def test_the_dot_goes_out_once_the_note_is_seen(speaker):
    p = speaker
    p.evaluate("note => { testNotices={items:[note], unread:1}; }", note("update", "1.0.1"))
    p.evaluate("async () => { await loadNotices(); await checkReleases(); }")
    dot(p).to_have_count(1)
    p.click("#bellBtn")
    see(p.locator("#npanel .ni")).to_contain_text("v1.0.1")
    dot(p).to_have_count(0)


def test_the_dot_stays_while_an_update_waits_to_be_installed(speaker):
    p = speaker
    p.evaluate("() => { testProgress={phase:'ready', version:'1.0.1'}; }")
    p.evaluate("async () => { popReady=true; await checkReleases(); }")
    p.click("#bellBtn")
    see(p.locator("#readyInBell")).to_be_visible()
    p.evaluate("closeNotices()")
    dot(p).to_have_count(1)


CARD = {"en": "Restart and merge", "zh-Hans": "重启并合并", "zh-Hant": "重新啟動並合併"}


@pytest.mark.parametrize("lang", CARD)
def test_the_dot_for_records_from_another_computer_goes_out_once_seen(updates, lang):
    p = updates

    def arrives(version):
        p.evaluate("""async ([lang, version]) => {
            LANG=lang; applyLang(); testNotices={items:[], unread:0};
            testIncoming={phase:"ready", version}; me={signed_in:true, user:"fixture"};
            renderAccount(); await pollIncoming();
        }""", [lang, version])
        see(p.locator("#cloudIncoming [data-apply]")).to_have_text(CARD[lang])     # not "update": that word is for the app

    arrives("one")
    dot(p).to_have_count(1)
    p.click("#bellBtn")
    see(p.locator("#npanel #cloudIncoming")).to_be_visible()
    dot(p).to_have_count(0)
    p.evaluate("closeNotices()")
    see(p.locator("#cloudIncoming")).to_be_visible()                               # still there to use
    dot(p).to_have_count(0)
    p.wait_for_function("() => updWrites.includes('prefs')")                       # kept by the app: the window forgets
    kept = p.evaluate("updFlags.prefs")
    p.reload()                                                                     # the next time the window opens
    p.evaluate("""async kept => {
        UNLOCK='test'; document.body.classList.remove('boot'); updFlags.prefs=kept;
        localStorage.clear(); for (const k in PREFS) delete PREFS[k];
        await loadPrefs();
    }""", kept)
    arrives("one")
    dot(p).to_have_count(0)
    arrives("two")
    dot(p).to_have_count(1)


# ---- a long list in the pop-up: it scrolls by itself, the title and the buttons stay in the window -----
WINDOWS = [(1200, 820, "m"), (1200, 648, "m"), (1200, 648, "xl"), (420, 520, "m")]    # usual, a laptop at 150%, large text, smallest


def read_to_the_end(p, title, scroller, last, buttons):
    """The last line is out of view at first. The mouse wheel gets there."""
    def fixed_parts_in_view():
        for part in (title, *buttons):
            see(p.locator(part)).to_be_in_viewport(ratio=.95)

    fixed_parts_in_view()
    see(p.locator(last)).not_to_be_in_viewport()
    p.locator(scroller).hover()
    p.mouse.wheel(0, 9000)
    see(p.locator(last)).to_be_in_viewport(ratio=.95)
    fixed_parts_in_view()


@pytest.mark.parametrize("width,height,font", WINDOWS)
@pytest.mark.parametrize("lang", WORDS)
def test_long_update_notes_can_be_read_to_the_end(updates, lang, width, height, font):
    p = updates
    p.set_viewport_size({"width": width, "height": height})
    line = "A longer sentence about something new in this version, in two or three lines. " if lang == "en" else "这一版新增的一项功能，说明写得比较长，会占两三行，用来看弹窗够不够高。"
    p.evaluate("""([lang, font, items]) => {
        LANG=lang; applyLang(); applyFont(font);
        showWhatsNew({version:"1.0.1", entries:[{version:"1.0.1", date:"2026-12-21", items:{[lang]:items}}]});
    }""", [lang, font, [f"{n}. {line}" for n in range(1, 19)]])
    see(p.locator("#modalBody li")).to_have_count(18)
    read_to_the_end(p, "#modalBody .wnT", "#modalBody .vlist", "#modalBody li >> nth=-1", ("#wnMore", "#wnOk"))
    p.click("#wnOk")
    see(p.locator("#modal")).to_be_hidden()


def test_short_update_notes_need_no_scrolling(updates):
    p = updates
    p.evaluate("""() => showWhatsNew({version:"1.0.1", entries:[{version:"1.0.1", date:"2026-12-21", items:{en:["One change.", "Another one."]}}]})""")
    see(p.locator("#modalBody li").last).to_be_in_viewport(ratio=.95)
    assert p.locator("#modalBody .vlist").evaluate("e => e.scrollHeight <= e.clientHeight")
    assert p.locator("#modalBody").bounding_box()["height"] < 300


@pytest.mark.parametrize("width,height,font", WINDOWS)
def test_the_list_of_shortcuts_can_be_read_to_the_end(updates, width, height, font):
    p = updates
    p.set_viewport_size({"width": width, "height": height})
    p.evaluate("font => { applyFont(font); settings.clipboard=true; showKeys(); }", font)
    read_to_the_end(p, "#modalBody h1", "#modalBody .mscroll", "#modalBody .keys tr:last-child td >> nth=-1", ("#skEdit", "#skOk"))
    p.click("#skOk")
    see(p.locator("#modal")).to_be_hidden()
