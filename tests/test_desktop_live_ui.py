"""Real browser, synthetic local responses. No account, disk captures or cloud API."""
import pytest

from test_phone_ui import browser, playwright, ui  # noqa: F401


@pytest.mark.parametrize("width,height,font", [(980, 720, "m"), (900, 610, "xl")])
def test_sidebar_menu_jumps_to_order_card_and_preserves_return_page(ui, width, height, font):
    ui.set_viewport_size({"width": width, "height": height})
    ui.evaluate("font => { applyFont(font); setPage('today'); }", font)
    order = ui.evaluate("navNow()")
    ui.click("#nWeek", button="right")
    item = ui.get_by_role("menuitem", name=ui.evaluate("t('nvArrangeSet')"))
    ui.wait_for_timeout(350)  # ctxMenu ignores clicks for 300 ms after a right-click.
    item.click()
    ui.wait_for_selector("#sGeneral.on")
    playwright.expect(ui.locator(".card.setflash:has(#nvOpen)")).to_be_in_viewport(ratio=1)
    assert not ui.is_visible("#nvList")
    ui.click("#nvOpen")
    playwright.expect(ui.locator("#nvOk")).to_be_in_viewport(ratio=1)
    playwright.expect(ui.locator("#nvNo")).to_be_in_viewport(ratio=1)
    ui.click("#nvNo")
    ui.click("#sBack")
    assert ui.evaluate("page") == "today"
    assert ui.evaluate("navNow()") == order


@pytest.mark.parametrize("previous_days,button,action", [
    (1, "snip", "snip"),
    (2, "clip", "toggle"),
])
def test_tool_dot_opens_tool_in_one_click(ui, previous_days, button, action):
    ui.evaluate("""async days => {
        const original = window.fetch;
        window.toolActions = [];
        window.fetch = async (url, opts) => {
            if (url === "/api/clipboard") {
                const {action} = JSON.parse(opts.body);
                if (action !== "status") toolActions.push(action);
                return Response.json({available:true,open:false,used:false});
            }
            if (url === "/api/flag") {
                const {name,value} = JSON.parse(opts.body);
                if (name === "guides") window.savedGuides = JSON.parse(value);
                return Response.json({value});
            }
            return original(url, opts);
        };
        settings.clipboard = true;
        guideState = {days,activeDay:"2020-01-01"};
        renderAccount();
        await clipSync();
        await guideTick();
    }""", previous_days)
    assert ui.evaluate("[...document.querySelectorAll('.lessonDot')].map(b=>b.id)") == [button+"Btn"]
    ui.click("#"+button+"Btn")
    ui.evaluate("() => guideWrites")
    assert ui.evaluate("toolActions") == [action]
    assert ui.evaluate("savedGuides")[button+"Clicked"]
    ui.evaluate("renderAccount()")
    assert not ui.locator(".lessonDot, #toolGuide").count()


def test_tool_dots_skip_shortcuts_but_not_passive_clipboard_history(ui):
    ui.evaluate("""async () => {
        settings.clipboard = true;
        const day = iso(new Date());
        guideState = {days:2,activeDay:day,wonSnip:true,wonClip:true};
        renderAccount();
        await lessonStatus({available:true,shot:true,learned:true,used:false});
    }""")
    assert not ui.locator(".lessonDot").count()
    ui.evaluate("""() => {
        guideState.days = 3;
        guideState.clipDotDay = guideState.activeDay;
        paintDots();
    }""")
    assert ui.locator("#clipBtn.lessonDot").count() == 1
    ui.evaluate("lessonStatus({available:true,used:true})")
    assert not ui.locator(".lessonDot").count()


@pytest.fixture
def todos(ui):
    ui.evaluate("""() => {
        const local = window.fetch;
        window.reads = window.checks = 0;
        window.snapshot = {open:[{id:"1",day:todayIso(),status:"open",text:"Desk"}],
                           done:[],archived:[],lists:[],can_check:true,check_due:true};
        window.fetch = async (url, opts) => {
            if (url === "/api/loops") {
                ++reads;
                const response = Response.json(snapshot);
                if (window.slow) await new Promise(resolve => {window.releaseRead = resolve});
                return response;
            }
            if (url === "/api/loops/check") ++checks;
            if (url === "/api/loops/update") {
                window.write = {keepalive:opts.keepalive,...JSON.parse(opts.body)};
                snapshot.open.push({id:"2",day:todayIso(),status:"open",text:write.text});
                return Response.json(snapshot);
            }
            return local(url, opts);
        };
        setPage("todos"); todoView="all"; loopData=structuredClone(snapshot); renderTodos();
        window.pulse = revision => {
            Object.assign(statusData, {syncing:true, driveBound:true, loopsRevision:revision});
            window.dispatchEvent(new Event("focus"));
        };
    }""")
    return ui


def test_first_phone_change_repaints_once_without_ai_then_today_updates(todos):
    p = todos
    p.evaluate("""() => {
        snapshot.open[0].text="Phone";
        snapshot.open[0].due="2024-01-01";
        pulse(1);
    }""")
    playwright.expect(p.locator("[data-td-text]")).to_have_text("Phone")
    assert p.locator("#nTodoN").inner_text() == "1"
    p.evaluate("""async () => {
        await refreshPhoneLoops(1);
        setPage("today");
        mainFor("today").innerHTML='<div id="loops"></div>';renderLoops();
        snapshot.open[0].text="Phone again";
        pulse(2);
    }""")
    playwright.expect(p.locator("#loops .hlt")).to_have_text("Phone again")
    assert p.evaluate("[reads,checks]") == [2, 0]


def test_incoming_change_waits_for_draft_and_does_not_replace_newer_local_add(todos):
    p = todos
    p.evaluate("""() => { window.slow=true; pulse(1); }""")
    p.wait_for_function("window.releaseRead !== undefined")
    p.fill("#rqIn", "Keep this")
    p.evaluate("""() => { $("rqIn").setSelectionRange(1,4); releaseRead(); }""")
    p.wait_for_function("!phoneLoopsRead")
    assert p.evaluate("[document.activeElement.id,$('rqIn').selectionStart,$('rqIn').selectionEnd]") == ["rqIn", 1, 4]
    p.locator("#rqIn").blur()
    p.evaluate("refreshPhoneLoops(1)")
    assert p.input_value("#rqIn") == "Keep this"
    assert p.evaluate("reads") == 1
    p.press("#rqIn", "Escape")
    p.evaluate("""() => { delete window.releaseRead; pulse(1); }""")
    p.wait_for_function("window.releaseRead !== undefined")
    p.fill("#rqIn", "Save before closing")
    p.press("#rqIn", "Enter")
    p.wait_for_function("window.write?.action === 'add' && !todoSaving.size")
    assert p.evaluate("write.keepalive") is True
    p.evaluate("""() => { window.slow=false; releaseRead(); }""")
    p.wait_for_function("!phoneLoopsRead")
    playwright.expect(p.locator("#todoList")).to_contain_text("Save before closing")
    p.evaluate("""() => { snapshot.open[0].text="From phone"; pulse(1); }""")
    playwright.expect(p.locator("#todoList")).to_contain_text("From phone")
    playwright.expect(p.locator("#todoList")).to_contain_text("Save before closing")
    playwright.expect(p.locator("#rqIn")).to_be_focused()
    assert p.evaluate("checks") == 0


def test_phone_refresh_protects_detail_editor_and_scroll(todos):
    p = todos
    p.locator(".rinfo").click()
    p.fill("#rpNotes", "Draft note")
    p.evaluate("refreshPhoneLoops(1)")
    assert p.input_value("#rpNotes") == "Draft note"
    assert p.evaluate("reads") == 0
    p.fill("#rpNotes", "")
    p.click("#rpClose")
    p.evaluate("""() => {
        for(let id=2;id<50;id++) snapshot.open.push({...snapshot.open[0],id:String(id)});
        loopData=structuredClone(snapshot);renderTodos();document.querySelector(".rinfo").focus();
        document.body.scrollTop=400;
        snapshot.open[0].text="Changed";pulse(1);
    }""")
    playwright.expect(p.locator("#todoList")).to_contain_text("Changed")
    assert p.evaluate("document.body.scrollTop") == 400
    playwright.expect(p.locator(".rinfo").first).to_be_focused()


def test_page_scroll_bar_goes_dark_with_the_page(todos):
    p = todos
    p.evaluate("""() => {
        for(let id=2;id<50;id++) snapshot.open.push({...snapshot.open[0],id:String(id)});
        loopData=structuredClone(snapshot);renderTodos();
    }""")
    playwright.expect(p.locator(".pgthumb")).to_be_visible()
    on_top = """() => {
        const r=document.querySelector(".pgthumb").getBoundingClientRect();
        return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2).className;
    }"""
    assert p.evaluate(on_top) == "pgthumb"
    p.evaluate("alertBox('Words')")
    assert p.evaluate(on_top) == "modal on"
    p.click("#mdOk")
    assert p.evaluate(on_top) == "pgthumb"
    p.locator(".rinfo").first.click()
    assert p.evaluate(on_top) == "tdShade"


def test_repairing_with_the_same_revision_and_ime_composition(todos):
    p = todos
    p.evaluate("""() => { snapshot.open[0].text="First"; pulse(1); }""")
    playwright.expect(p.locator("[data-td-text]")).to_have_text("First")
    p.evaluate("""() => { statusData.syncing=false; window.dispatchEvent(new Event("focus")); }""")
    p.wait_for_function("phoneLoopsApplied===0")
    p.focus("#rqIn")
    p.dispatch_event("#rqIn", "compositionstart")
    p.evaluate("""async () => { snapshot.open[0].text="Second"; await refreshPhoneLoops(1); }""")
    assert p.evaluate("reads") == 1
    p.dispatch_event("#rqIn", "compositionend")
    p.evaluate("pulse(1)")
    playwright.expect(p.locator("[data-td-text]")).to_have_text("Second")
    playwright.expect(p.locator("#rqIn")).to_be_focused()


def test_todo_retry_does_not_report_an_unrelated_file_sync_failure(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,driveBound:true,syncing:true,todoSyncError:true});
    }""")
    ui.click("#nPhone")
    playwright.expect(ui.locator("#deviceTodoDelay")).to_be_visible()
    playwright.expect(ui.locator("#deviceNotice")).to_be_hidden()
    ui.click("#deviceOptions")
    playwright.expect(ui.locator("#phoneTodoDelay")).to_be_visible()
    playwright.expect(ui.locator("#phoneSyncStatus")).to_contain_text("Automatic sync is on")
    ui.evaluate("statusData.todoSyncError=false;window.dispatchEvent(new Event('focus'))")
    playwright.expect(ui.locator("#deviceTodoDelay")).to_be_hidden()
    playwright.expect(ui.locator("#phoneTodoDelay")).to_be_hidden()


def test_day_counts_include_uploads_and_follow_live_filters(ui):
    p = ui
    p.evaluate("""() => {
        LANG="en";applyLang();setPage("files");
        const ts=Date.now()/1000;
        libData=[];
        filesData={day:todayIso(),days:[todayIso()],sites:[],
            files:[{name:"notes.txt",path:"notes.txt",kinds:["created"],exists:true,last:ts}],
            uploads:[{id:1,name:"uploaded.pdf",ts,size:32}]};
        renderFiles();
    }""")
    count = p.locator(".browseHead .browseLead .browseCount")
    playwright.expect(count).to_have_text("2 files")
    assert not p.locator('[data-tab="files"] span').count()
    assert p.locator(".browseActions #fPhone,.browseActions #fUp").count() == 2
    p.fill("#fQ", "pdf")
    playwright.expect(count).to_have_text("1 file")
    p.fill("#fQ", "absent")
    playwright.expect(count).to_have_text("0 files")
    p.evaluate("""() => {
        setPage("gallery"); shotLib=[];
        gal.data={day:todayIso(),days:[todayIso()], shots:["A","B"].map((app,id)=>
            ({app,title:app,id:id+1,ts:Date.now()/1000}))};
        renderGallery();
    }""")
    playwright.expect(count).to_have_text("2 screenshots")
    assert p.locator(".browseActions #dmFold,.browseActions #gUp").count() == 2
    p.click("#browseFilter")
    p.select_option("#gApp", "B")
    playwright.expect(count).to_have_text("1 screenshot")


def test_clipboard_choices_survive_restart_and_hide(browser, tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from types import SimpleNamespace
    from deskmemory import clipboard

    monkeypatch.setattr(clipboard.Clipboard, "run", lambda self: None)
    html = (Path(clipboard.__file__).parent / "web" / "clipboard.html").read_text("utf8")
    api = SimpleNamespace(data_dir=tmp_path, store=SimpleNamespace(key=os.urandom(32)),
                          lock=SimpleNamespace(valid=lambda _: True))
    monkeypatch.setattr(clipboard.Clipboard, "_launch", lambda self, show: None)
    url = "http://127.0.0.1:8765/"
    page = browser.new_page(viewport={"width": 293, "height": 486})
    page.set_default_timeout(4000)
    panel = clipboard.Clipboard(api, url)

    def respond(route):
        if route.request.url.endswith("/api/clipboard"):
            route.fulfill(json=panel.command(route.request.post_data_json, ""))
        else:
            route.fulfill(body=html, content_type="text/html; charset=utf-8")

    page.route("**/*", respond)
    try:
        panel.command({"action": "toggle"}, "")
        page.goto(url + "clipboard")
        page.wait_for_selector("#settings")
        assert not page.locator("#setup, #allow, #decline").count()
        assert panel.marker.exists() and panel.history.prefs["ai"] == "1"
        assert page.is_visible('input[type="search"]')
        page.click("#settings")
        page.get_by_text("Allow AI lookup", exact=True).click()
        page.wait_for_function("prefs.ai === '0'")
        page.click("#settings")
        assert page.get_attribute(".backgroundKeys", "aria-pressed") == "true"
        page.click(".backgroundKeys")
        page.wait_for_function("prefs.keys === '0'")
        assert page.is_hidden("#hint")
        assert panel.marker.exists() and panel.history.prefs["ai"] == "0"
        panel.close()
        panel = clipboard.Clipboard(api, url)
        panel.command({"action": "toggle"}, "")
        page.reload()
        page.click("#settings")
        assert panel.history.prefs["ai"] == "0"
        assert page.get_attribute(".backgroundKeys", "aria-pressed") == "false"
        page.click(".backgroundKeys")
        page.wait_for_selector("#hint")
        page.evaluate("() => { clipVisibility(1, false); clipVisibility(2, true); }")
        page.wait_for_function("version !== 0 && prefs.keys === '1'")
        assert page.is_visible("#settings") and not page.locator("#setup").count()
    finally:
        page.close()
        panel.close()
