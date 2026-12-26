"""The real desktop update page, with synthetic tray responses and no external downloads."""
import pytest

from test_phone_ui import browser  # noqa: F401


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
