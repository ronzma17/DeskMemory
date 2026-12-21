"""Desktop pairing with synthetic profiles, no user accounts or cloud services.

Optional integration suite: install playwright and zxing-cpp, then install
Chromium with Playwright or set PHONE_CHROMIUM to a local browser executable.
"""
import base64
import io
import os
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as pw:
        executable = os.getenv("PHONE_CHROMIUM") or pw.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium or set PHONE_CHROMIUM")
        instance = pw.chromium.launch(executable_path=executable)
        yield instance
        instance.close()


@pytest.fixture
def ui(browser, tmp_path):
    import qrcode
    from deskmemory.web import page_html

    qr = io.BytesIO()
    qrcode.make("DeskMemory non-secret test").save(qr, "PNG")
    page = browser.new_page(viewport={"width": 980, "height": 720}, reduced_motion="reduce")
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # Keep unrelated requests, including the boot flow, pending. The real iPhone
    # page, its POST wrapper and all of the desktop interactions run unmodified.
    page.add_init_script("""
        window.calls = [];
        window.statusData = {driveReady:false, syncing:false, synced:0,
            phoneOnline:false,pairedAt:0};
        window.transferCalls = [];
        window.transfers = [];
        window.inboxItems = [];
        window.inboxCalls = [];
        window.pasteCalls = [];
        window.pasteResult = {ok:true,names:["copied file.pdf"]};
        window.fetch = async (url, opts) => {
            if (url === "/api/phone/paste") {
                pasteCalls.push({method:opts.method, headers:opts.headers, body:JSON.parse(opts.body)});
                if (window.delayPaste) await new Promise(resolve => {window.completePaste = resolve});
                return Response.json(window.pasteResult);
            }
            if (url === "/api/phone/inbox") {
                const body = JSON.parse(opts.body);
                inboxCalls.push(body);
                if (window.inboxDelay) await new Promise(resolve => {window.resumeInbox = resolve});
                return Response.json(window.inboxError ? {ok:false,error:"missing"} :
                  {ok:true,files:inboxItems,more:false,path:"/example/file"});
            }
            if (url === "/api/phone/transfers") {
                transferCalls.push({method:opts.method, headers:opts.headers, body:JSON.parse(opts.body)});
                if (window.delayTransfers) await new Promise(resolve => {window.resumeTransfers = resolve});
                return Response.json({...statusData,active:!!(statusData.syncing ),transfers});
            }
            if (url === "/api/restore/google" || url === "/api/restore/state") {
                calls.push({url, method:opts.method || "GET", headers:opts.headers});
                if (url.endsWith("google")) return Response.json({step:"google",busy:true});
                if (window.deny) return Response.json({step:"google",busy:false,error:"denied"});
                statusData.driveReady = true;
                return Response.json({step:"listed",busy:false});
            }
            if (!["/api/phone","/api/system/open"].includes(url)) return new Promise(()=>{});
            const body = JSON.parse(opts.body);
            calls.push({url, method:opts.method, headers:opts.headers, body});
            const d = statusData;
            if (d.error) return Response.json(d);
            switch (body.action) {
              case "driveStart": case "syncQR":
                if (window.delayStart) await new Promise(resolve => {window.resumeStart = resolve});
                if (body.action==="driveStart") d.nativeDrive = true;
                d.syncing = true; d.synced = 1770000000;
                return Response.json({...d,snapshotQR:fixtureQR});
              case "syncStop": d.syncing = d.nativeDrive = false; break;
              case "introSeen": d.introPending = false; return Response.json({ok:true});
              case "status": break;
              default: if (!body.what) return Response.json({error:"unsupported"});
            }
            return Response.json(body.what ? {ok:true} : d);
        };""")
    page.route("**/*", lambda route: route.fulfill(body=page_html(tmp_path),
                                                    content_type="text/html; charset=utf-8"))
    page.goto("http://localhost:8410/?t=fixture")
    page.evaluate("qr => window.fixtureQR = qr", base64.b64encode(qr.getvalue()).decode())
    page.evaluate("""() => {
        UNLOCK = 'desktop-only'; applyLang();
        document.body.classList.remove('boot');
    }""")
    page.wait_for_selector("#nPhone")
    assert not page.evaluate("calls.length")
    yield page
    page.close()
    assert not errors


@pytest.mark.parametrize("language,speed,records,confirm", [
    ("en", "ultra-fast", "records", "OK"),
    ("zh-Hans", "超快速", "记录", "确定"),
    ("zh-Hant", "超快速", "記錄", "確定"),
])
def test_phone_intro_one_acknowledgment_before_setup(ui, language, speed, records, confirm):
    ui.set_viewport_size({"width": 540, "height": 490})
    ui.evaluate("""lang => {
        LANG = lang; applyLang(); applyTheme("dark"); applyFont("xl");
        statusData.introPending = true;
    }""", language)
    ui.click("#nPhone")
    intro = ui.locator("#phoneIntro")
    playwright.expect(intro).to_be_visible()
    copy = intro.inner_text()
    assert "DeskMemory" in copy and "App Store" in copy
    assert speed in copy.lower() and records in copy.lower()
    assert {"en": "free", "zh-Hans": "免费", "zh-Hant": "免費"}[language] in copy.lower()
    assert intro.locator("button").count() == 1
    assert intro.locator("#phoneIntroOK").inner_text() == confirm
    assert intro.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    # No landing page or pairing secret masquerading as an App Store QR code.
    assert not intro.locator("a[href], #phoneStoreCode").count()
    assert not ui.locator("#phoneQR").count()
    assert ui.evaluate("calls.every(c => c.body?.action === 'status')")
    ui.click("#phoneIntroOK")
    ui.wait_for_function("statusData.introPending === false")
    playwright.expect(intro).to_be_hidden()
    ui.wait_for_selector("#deviceConnect")
    ui.click("#nToday")
    ui.click("#nPhone")
    ui.wait_for_selector("#deviceConnect")
    playwright.expect(intro).to_be_hidden()
    assert ui.evaluate("calls.filter(c => c.body?.action !== 'status').map(c => c.body?.action)") == ["introSeen"]


def test_phone_intro_lock_preserves_pending_state_and_pairing(ui):
    ui.evaluate("""Object.assign(statusData, {introPending:true, driveReady:true, syncing:true,
                                             nativeDrive:true, paired:true, phoneOnline:true})""")
    ui.click("#nPhone")
    ui.wait_for_selector("#phoneIntro")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#phoneIntro", state="hidden")
    assert ui.evaluate("statusData.introPending")
    ui.evaluate("document.body.classList.remove('locked')")
    ui.wait_for_selector("#phoneIntro")
    ui.click("#phoneIntroOK")
    ui.wait_for_function("statusData.introPending === false")
    ui.wait_for_selector("#deviceDrop")
    assert ui.evaluate("statusData.syncing && statusData.nativeDrive && statusData.paired")
    assert ui.evaluate("calls.every(c => ['status','introSeen'].includes(c.body?.action))")
    assert not ui.locator("#phoneQR, #phoneDialog").count()


def test_phone_intro_future_store_code_is_separate_from_pairing(ui):
    ui.evaluate("Object.assign(statusData, {introPending:true, introStoreQR:fixtureQR})")
    ui.click("#nPhone")
    code = ui.locator("#phoneIntro img#phoneStoreCode")
    playwright.expect(code).to_be_visible()
    assert ui.evaluate("calls.some(c => c.body?.action === 'status' && c.body.intro === true)")
    code.evaluate("img => img.decode()")
    assert code.evaluate("img => img.naturalWidth > 0 && img.src.startsWith('blob:')")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneIntroOK")
    playwright.expect(code).to_be_hidden()
    assert ui.evaluate("calls.every(c => ['status','introSeen'].includes(c.body?.action))")


def test_phone_management_lives_in_main_navigation_only(ui):
    ui.evaluate("openSettings('general')")
    ui.wait_for_selector("#nvOpen")
    assert not ui.locator("#phoneOpen,#phoneCard").count()
    assert not ui.is_visible("#nPhone")
    assert ui.locator("#mainNav button:visible").count() == 8
    ui.click("#sBack")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneDriveStart")


def test_drive_only_pairing_and_automatic_sync(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneDriveStart")
    assert "3,000" in ui.inner_text("#phonePanel")
    assert not ui.locator("#phoneRoot,#phoneExport,#phoneBrowse").count()
    ui.evaluate("window.delayStart = true")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector(".phoneWait")
    assert "Preparing Google Drive" in ui.inner_text("#phonePanel")
    assert ui.locator(".phoneDots i").count() == 3
    assert ui.locator(".phoneDots i").first.evaluate("e => getComputedStyle(e).animationName") == "none"
    ui.evaluate("resumeStart()")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body") == {"action": "driveStart"}
    assert "Google account" in ui.inner_text("#phonePanel")
    assert "/Drive" not in ui.inner_text("#phonePanel")
    assert ui.evaluate('document.querySelector("#phoneQR").src.startsWith("blob:")')
    assert not ui.locator("#phonePath b").count()
    ui.evaluate("window.dispatchEvent(new Event('blur'))")
    assert not ui.is_visible("#phoneQR")
    ui.evaluate("window.dispatchEvent(new Event('focus'))")
    assert ui.is_visible("#phoneQR")
    assert "Waiting for iPhone" in ui.inner_text("#phoneSyncStatus")
    ui.click("#phoneHide")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneFolder")
    assert ui.evaluate("calls.at(-1).body") == {"what": "phoneSyncReceived"}
    assert not ui.locator("#phoneNow").count()
    ui.evaluate("statusData.syncBusy = true;window.delayStart = false")
    playwright.expect(ui.locator("#phoneSyncStatus")).to_contain_text("Syncing records")
    ui.evaluate("statusData.syncBusy = false")
    playwright.expect(ui.locator("#phoneSyncStatus")).to_contain_text("Automatic sync is on")
    assert not any(c["body"]["action"] == "syncNow" for c in ui.evaluate("calls") if "action" in c["body"])
    ui.click("#phoneShow")
    ui.wait_for_selector("#phoneQR")
    ui.keyboard.press("Escape")
    ui.wait_for_selector("#phoneDialog", state="detached")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneSyncStop")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneSyncStop")
    assert "key" in ui.inner_text("#phonePanel")
    ui.click("#phoneSyncCancel")
    assert ui.evaluate("statusData.syncing")
    ui.click("#phoneSyncStop")
    ui.click("#phoneConfirm")
    ui.wait_for_selector("#phoneDriveStart")
    # The phone page polls status again after a disconnect.
    assert ui.evaluate("calls.filter(c=>c.body?.action && c.body.action !== 'status').at(-1).body.action") == "syncStop"
    assert not ui.evaluate("statusData.syncing")
    assert ui.evaluate("""calls.every(c => c.method==='POST' && c.headers['X-Token']==='fixture'
        && c.headers['X-Unlock']==='desktop-only' && !c.url.includes('?'))""")


def test_drive_only_pairing_lock_hides_qr_and_stops_requests(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.map(c=>c.body.action)") == ["status", "status", "driveStart"]
    assert not ui.locator("#phoneDialog .seg, #phoneDialog select, #phoneDialog input[type=checkbox]").count()
    ui.evaluate('document.body.classList.add("locked")')
    ui.wait_for_selector("#phoneDialog", state="detached")
    n = ui.evaluate("calls.length")
    ui.wait_for_timeout(1150)
    assert ui.evaluate("calls.length") == n


@pytest.mark.parametrize("lang,label", [("en", "Connect Google Drive"), ("zh-Hans", "连接 Google Drive"),
                                         ("zh-Hant", "連接 Google Drive")])
def test_automatic_setup_in_small_dark_window(ui, lang, label):
    ui.set_viewport_size({"width": 540, "height": 490})
    ui.evaluate("""l => {
        LANG=l; applyTheme("dark"); applyFont("xl");
        statusData.driveReady = true;
    }""", lang)
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    assert ui.inner_text("#phoneDriveStart b") == label
    assert ui.locator("#phonePanel button").count() == 1
    assert not ui.locator("#phoneDialog .seg").count()
    ui.click("#phoneDriveStart")
    assert not ui.locator("#phoneBrowse").count()
    ui.wait_for_selector("#phoneQR")
    assert ui.locator("#phoneDialog").evaluate("e => e.scrollWidth<=e.clientWidth+1")
    ui.click("#phoneClose")
    ui.wait_for_selector("#phoneDialog", state="detached")


def test_legacy_pair_requires_drive_and_no_reuse_of_old_paths(ui):
    ui.evaluate('Object.assign(statusData,{reconnectDrive:true,driveReady:true})')
    ui.click("#nPhone")
    ui.wait_for_selector("#deviceConnect")
    assert "Pair again" in ui.inner_text("#deviceSend")
    assert not ui.locator("#phoneBrowse,#deviceDrop,#phoneRoot,#phoneICloudStart").count()
    assert not ui.evaluate('calls.some(c=>c.body?.action==="driveStart")')
    ui.click("#deviceConnect")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body.action") == "driveStart"
    assert "iCloud" not in ui.inner_text("#phoneDialog")
    ui.evaluate("statusData.pairedAt=11")
    ui.wait_for_selector("#phoneDialog",state="detached")
    ui.wait_for_selector("#deviceDrop")
    ui.wait_for_selector("#devicePair")
    assert "Open DeskMemory" in ui.inner_text("#deviceGuideTitle")
    assert not ui.locator("#nPhone.online").count()


def test_pairing_success_waits_for_new_import_receipt_and_keeps_transfer(ui):
    ui.evaluate("Object.assign(statusData,{driveReady:true,pairedAt:10})")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector("#phoneQR")
    ui.wait_for_timeout(1200)
    assert ui.is_visible("#phoneQR")
    ui.evaluate("statusData.pairedAt=11")
    ui.wait_for_selector("#phoneDialog", state="detached")
    assert not ui.locator("#phoneQR").count()
    ui.wait_for_selector("#deviceDrop")
    ui.click("#deviceOptions")
    assert ui.is_enabled("#phonePick")
    ui.click("#phoneShow")
    ui.wait_for_selector("#phoneQR")
    ui.wait_for_timeout(1200)
    assert ui.is_visible("#phoneQR")


def _mock_send(page):
    from urllib.parse import parse_qs, urlsplit

    sent = []

    def route(r):
        request = r.request
        query = parse_qs(urlsplit(request.url).query)
        sent.append((request.method, query, request.headers, request.post_data_buffer))
        mode = query["mode"][0]
        name = query["name"][0]
        if name == "stopped.txt":
            return r.fulfill(status=409, json={"error":"unpaired"})
        if name == "wrong.txt":
            mode = "different"
        r.fulfill(json={"ok": True, "mode": mode, "name": name})

    page.route("**/api/phone/send?*", route)
    return sent


def _drag(ui, selector, name="报价 + #.txt"):
    transfer = ui.evaluate_handle("""name => {
        const dt = new DataTransfer();
        dt.items.add(new File(['sample bytes'],name));
        return dt;
    }""", name)
    ui.dispatch_event("body", "dragenter", {"dataTransfer": transfer})
    zone = ui.locator(selector)
    zone.wait_for()
    zone.dispatch_event("dragover", {"dataTransfer": transfer})
    assert "over" in zone.get_attribute("class")
    zone.dispatch_event("drop", {"dataTransfer": transfer})
    transfer.dispose()


def test_drag_transfer_is_explicit_and_respects_mode(ui):
    sent = _mock_send(ui)
    ui.evaluate("Object.assign(statusData,{syncing:true,nativeDrive:true})")
    for n, mode in enumerate(["drive"]):
        _drag(ui, f'#dropOv [data-send="{mode}"]')
        playwright.expect(ui.locator("#phoneProgress .phoneLocal span")).to_contain_text("queued")
        assert not ui.is_visible("#modal.on")
        assert not ui.is_visible("#dropOv")
        assert len(sent) == n+1
        method, query, headers, data = sent[-1]
        assert method == "POST" and data == b"sample bytes"
        assert query == {"name": ["报价 + #.txt"], "mode": [mode]}
        assert headers["x-token"] == "fixture" and headers["x-unlock"] == "desktop-only"
        assert headers["content-type"] == "application/octet-stream"
        assert ui.inner_text("#phoneProgress b") == "报价 + #.txt"
        assert "received" not in ui.inner_text("#phoneProgress")
        ui.click("#phoneProgress button")
    # No second destination. Importing to the library stays an explicit file-picker action.
    assert not ui.locator('#dropOv [data-send=""]').count()
    assert not ui.is_visible("#upGo")
    assert len(sent) == 1


def test_unpaired_drag_opens_setup_without_transferring(ui):
    sent = _mock_send(ui)
    _drag(ui, '#dropOv [data-send="setup"]')
    ui.wait_for_selector("#phoneDriveStart")
    assert not sent


def test_native_drive_start_and_modal_transfer(ui):
    sent = _mock_send(ui)
    ui.evaluate("statusData.driveReady=true")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body") == {"action": "driveStart"}
    assert "Google account" in ui.inner_text("#phonePanel")
    ui.click("#phoneHide")
    assert "7 days" in ui.inner_text("#phoneTransfer")
    ui.evaluate("statusData.drivePending=2")
    with ui.expect_file_chooser() as choose:
        ui.click("#phonePick")
    choose.value.set_files([{"name":"a.txt", "mimeType":"text/plain", "buffer":b"Hello"},
                            {"name":"b.txt", "mimeType":"text/plain", "buffer":b"World"}])
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("2 queued")
    assert [request[3] for request in sent] == [b"Hello", b"World"]
    assert all(request[1]["mode"] == ["drive"] for request in sent)
    playwright.expect(ui.locator("#phoneQueue")).to_contain_text("2")
    ui.evaluate("statusData.drivePending=0")
    _drag(ui, "#phonePick", "new.txt")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("1 queued")
    assert sent[-1][1] == {"name":["new.txt"], "mode":["drive"]}
    playwright.expect(ui.locator("#phoneQueue")).to_be_empty()
    ui.click("#phoneClose")
    ui.wait_for_selector("#deviceProgress > #phoneProgress", state="attached")
    ui.click("#nToday")
    ui.wait_for_selector("body > #phoneProgress")
    _drag(ui, '#dropOv [data-send="drive"]', "drop.txt")
    playwright.expect(ui.locator("#phoneProgress b")).to_have_text("drop.txt")
    ui.wait_for_selector("#phoneProgress .phoneLocal span")
    assert sent[-1][1]["mode"] == ["drive"]


@pytest.mark.parametrize("name", ["stopped.txt", "wrong.txt"])
def test_drop_failure_does_not_claim_delivery_or_change_channel(ui, name):
    sent = _mock_send(ui)
    ui.evaluate("statusData.syncing=statusData.nativeDrive=true")
    _drag(ui, '#dropOv [data-send="drive"]', name)
    ui.wait_for_selector("#phoneProgress.failed")
    assert "0/1" in ui.inner_text("#phoneProgress")
    assert len(sent) == 1


def test_cancel_and_lock_stop_transfer(ui):
    ui.evaluate("""() => {
        statusData.syncing = statusData.nativeDrive = true;
        window.aborts=0;
        XMLHttpRequest.prototype.send = function() {
            this.abort = ()=>{window.aborts++;this.onabort()};
        };
    }""")
    _drag(ui, '#dropOv [data-send="drive"]')
    ui.click("#phoneProgress button")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("Stopped")
    assert ui.evaluate("aborts") == 1
    _drag(ui, '#dropOv [data-send="drive"]')
    ui.wait_for_selector("#phoneProgress progress")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#phoneProgress",state="detached")
    assert ui.evaluate("aborts") == 2


def test_windows_google_consent_and_auto_start_only(ui):
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneDriveStart")
    assert not ui.locator("#phoneICloudStart,#phoneRoot,#phoneBrowse").count()
    ui.click("#phoneDriveStart")
    playwright.expect(ui.locator(".phoneWait")).to_contain_text("Google authorization")
    ui.wait_for_selector("#phoneQR")
    assert [c["url"] for c in ui.evaluate("calls")] == [
        "/api/phone","/api/phone","/api/restore/google","/api/restore/state","/api/phone"]
    assert ui.evaluate("calls.at(-1).body") == {"action": "driveStart"}
    assert ui.evaluate("""calls.every(c => c.headers['X-Token']==='fixture'
        && c.headers['X-Unlock']==='desktop-only')""")


def test_no_upload_after_closing_during_consent(ui):
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector(".phoneWait")
    ui.click("#phoneClose")
    ui.wait_for_timeout(1150)
    assert [c["url"] for c in ui.evaluate("calls")] == [
        "/api/phone","/api/phone","/api/restore/google","/api/phone"]
    assert not ui.evaluate("statusData.syncing")


def test_drive_stale_credential_and_decline_retry_without_leaving_pairing(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneDriveStart")
    ui.evaluate('Object.assign(statusData,{driveReady:false,error:"drive_auth"}); window.deny=true')
    ui.click("#phoneDriveStart")
    ui.wait_for_selector(".phoneWait")
    ui.evaluate("delete statusData.error")
    playwright.expect(ui.locator("#phoneError")).to_contain_text("Google Drive access")
    assert not ui.evaluate("statusData.syncing")
    ui.evaluate("window.deny=false")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("statusData.syncing")


def _native_drag(ui, selector, f):
    """Use Chromium's drag controller and a real desktop file, including hit-testing."""
    cdp = ui.context.new_cdp_session(ui)
    data = {"items": [], "files": [str(f)], "dragOperationsMask": 1}
    cdp.send("Input.dispatchDragEvent", {"type": "dragEnter", "x": 0, "y": 400, "data": data})
    target = ui.locator(selector)
    target.wait_for()
    box = target.bounding_box()
    coord = {"x": box["x"] + box["width"]/2, "y": box["y"] + box["height"]/2}
    cdp.send("Input.dispatchDragEvent", {"type": "dragOver", **coord, "data": data})
    cdp.send("Input.dispatchDragEvent", {"type": "drop", **coord, "data": data})
    cdp.detach()


def test_native_file_drag_hit_target(ui, tmp_path):
    sent = _mock_send(ui)
    ui.evaluate("Object.assign(statusData,{nativeDrive:true,syncing:true})")
    f = tmp_path / "real.txt"
    f.write_bytes(b"real file data")
    _native_drag(ui, '#dropOv [data-send="drive"]', f)
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("1 queued")
    assert len(sent) == 1
    assert sent[0][1] == {"mode": ["drive"], "name": ["real.txt"]}


def test_visible_desktop_receives_and_opens_saved_file(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,syncing:true});
        transfers.push({id:"r1",direction:"receive",name:"<b>report</b>.pdf",
                        progress:0.37,state:"active",at:Date.now()/1000});
        window.dispatchEvent(new Event("focus"));
    }""")
    receive = ui.locator("#phoneProgress .phoneReceive")
    playwright.expect(receive).to_contain_text("Downloading from iPhone · 37%")
    assert receive.locator("progress").get_attribute("value") == "37"
    assert receive.locator("b").inner_text() == "<b>report</b>.pdf"
    assert not receive.locator("b b").count()
    assert not ui.is_visible("#phoneDialog")
    assert ui.evaluate("""transferCalls.every(c => c.method === "POST" && typeof c.body.focused==="boolean"
        && c.headers["X-Token"]==="fixture" && c.headers["X-Unlock"]==="desktop-only")""")
    ui.evaluate("""Object.assign(transfers[0],{name:"report (1).pdf",progress:1,state:"done"})""")
    playwright.expect(receive).to_contain_text("Saved from iPhone")
    assert receive.locator("b").inner_text() == "report (1).pdf"
    assert not receive.locator("progress").count()
    receive.get_by_role("button", name="Open received files").click()
    assert ui.evaluate("calls.at(-1).body") == {"what": "phoneSyncReceived"}
    ui.wait_for_selector("#phoneProgress", state="detached")
    ui.wait_for_timeout(1200)
    assert not ui.is_visible("#phoneProgress")


def test_send_queued_then_real_cloud_progress_and_success(ui):
    _mock_send(ui)
    ui.evaluate("Object.assign(statusData,{nativeDrive:true,syncing:true})")
    _drag(ui, '#dropOv [data-send="drive"]', "sample.txt")
    progress = ui.locator("#phoneProgress")
    playwright.expect(progress).to_contain_text("1 queued")
    assert "Uploaded" not in progress.inner_text()
    ui.evaluate("""transfers.push({id:"s1",direction:"send",name:"sample.txt",
                                   progress:.81,state:"active",at:Date.now()/1000})""")
    playwright.expect(progress).to_contain_text("Uploading to Google Drive · 81%")
    assert "queued" not in progress.inner_text()
    assert not progress.locator(".phoneLocal").count()
    assert progress.locator("progress").get_attribute("value") == "81"
    ui.evaluate("transfers[0].progress=1")
    playwright.expect(progress).to_contain_text("99%")
    assert "Uploaded" not in progress.inner_text()
    ui.evaluate('transfers[0].state="done"')
    playwright.expect(progress).to_contain_text("Uploaded to Google Drive")
    assert not progress.locator("progress").count()
    assert "received" not in progress.inner_text()


def test_fast_events_batch_repeated_names_failure_and_disconnect(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,syncing:true});
        for (const [i,state] of ["done","active","failed","done"].entries()) {
            transfers.push({id:"event-"+i,direction:i===3?"receive":"send",name:"same.txt",
                            progress:.25,state,at:Date.now()/1000});
        }
        transfers.push({id:"old",name:"obsolete.txt",direction:"send",state:"done",at:10});
        window.dispatchEvent(new Event("focus"));
    }""")
    stack = ui.locator("#phoneProgress")
    playwright.expect(stack.locator(".phoneUpload")).to_have_count(3)
    assert stack.locator(".phoneReceive").count() == 1
    assert "obsolete" not in stack.inner_text()
    assert "Upload failed" in stack.inner_text()
    assert stack.locator("progress").count() == 1
    assert stack.count() == 1
    ui.click("#nPhone")
    ui.click("#deviceOptions")
    ui.wait_for_selector("#phoneProgressSlot > #phoneProgress")
    ui.click("#phoneSyncStop")
    ui.click("#phoneConfirm")
    ui.wait_for_selector("#phoneProgress", state="detached")
    assert not ui.evaluate('document.body.innerText.includes("same.txt")')


def test_transfer_poll_lifecycle_and_late_reply(ui):
    ui.wait_for_function("transferCalls.length>0")
    n = ui.evaluate("transferCalls.length")
    ui.wait_for_timeout(1150)
    assert ui.evaluate("transferCalls.length") == n
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,syncing:true});
        window.delayTransfers = true;
        window.dispatchEvent(new Event("focus"));
    }""")
    ui.wait_for_function("!!window.resumeTransfers")
    ui.evaluate('for(let i=0;i<3;i++) window.dispatchEvent(new Event("focus"))')
    ui.wait_for_timeout(1150)
    assert ui.evaluate("transferCalls.length") == n + 1
    ui.evaluate('document.body.classList.add("locked")')
    ui.evaluate("""() => {
        transfers.push({id:"private",name:"secret.txt",direction:"receive",state:"done",at:Date.now()/1000});
        window.delayTransfers=false;
        resumeTransfers();
    }""")
    ui.wait_for_timeout(1100)
    assert ui.evaluate("transferCalls.length") == n + 1
    assert not ui.locator("#phoneProgress").count()
    ui.evaluate("""() => {
        transfers.length=0;
        document.body.classList.remove("locked");
        Object.defineProperty(document, "hidden", {get:()=>window.testHidden});
    }""")
    ui.wait_for_function("transferCalls.length > " + str(n+1))
    ui.evaluate('window.testHidden=true;document.dispatchEvent(new Event("visibilitychange"))')
    n = ui.evaluate("transferCalls.length")
    ui.wait_for_timeout(1200)
    assert ui.evaluate("transferCalls.length") == n
    ui.evaluate('window.testHidden=false;document.dispatchEvent(new Event("visibilitychange"))')
    ui.wait_for_function("transferCalls.length > " + str(n))


def test_device_page_restores_nav_order_and_distinguishes_presence(ui):
    ui.evaluate("""() => {
        applyNavOrder(["nDay","nChats","nToday"]);
        Object.assign(statusData,{syncing:true,nativeDrive:true,paired:true});
    }""")
    assert ui.evaluate("navNow().slice(0,4)") == ["nDay","nPhone","nChats","nToday"]
    ui.click("#nPhone")
    ui.wait_for_selector("#deviceList .deviceEmpty")
    assert ui.is_visible("#devicePair")
    assert ui.inner_text("#deviceState.offline") == "Offline"
    assert ui.locator("#deviceState").evaluate(
        "s => getComputedStyle(s,'::before').backgroundColor") == "rgb(147, 148, 158)"
    assert "Open DeskMemory" in ui.inner_text("#deviceGuideTitle")
    assert ui.locator("#nPhone").get_attribute("aria-label") == "iPhone"
    assert ui.locator("#nPhone").evaluate("s => getComputedStyle(s,'::after').content") == "none"
    assert not ui.locator("#nPhone.online").count()
    ui.evaluate("statusData.phoneOnline=true;window.dispatchEvent(new Event('focus'))")
    ui.wait_for_selector("#nPhone.online")
    assert ui.inner_text("#deviceState") == "Online"
    assert not ui.is_visible("#deviceGuide")
    assert ui.evaluate("transferCalls.at(-1).body.focused")
    dot = "getComputedStyle(document.querySelector('#nPhone'),'::after').animationName"
    assert ui.evaluate(dot) == "none"
    ui.emulate_media(reduced_motion="no-preference")
    assert ui.evaluate(dot) == "presencePulse"
    ui.evaluate("statusData.phoneOnline=false;window.dispatchEvent(new Event('focus'))")
    ui.wait_for_selector("#nPhone.online",state="detached")
    assert ui.inner_text("#deviceState") == "Offline"
    assert ui.is_visible("#devicePair")
    assert not ui.locator("#nPhone.offline").count()
    assert ui.evaluate("inboxCalls") == [{"action":"list"}]
    ui.click("#devicePair")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body.action") == "syncQR"


@pytest.mark.parametrize("language,label,button", [
    ("en", "Offline", "Show QR code"), ("zh-Hans", "离线", "显示二维码"), ("zh-Hant", "離線", "顯示 QR 碼")
])
def test_offline_first_pair_guide_is_visible_before_upload_and_one_click(ui, language, label, button):
    ui.set_viewport_size({"width": 760, "height": 680})
    ui.evaluate("""lang => {
        LANG = lang; applyLang();
        Object.assign(statusData,{syncing:true,nativeDrive:true,paired:false});
    }""", language)
    ui.click("#nPhone")
    ui.wait_for_selector("#devicePair")
    assert ui.inner_text("#deviceState") == label
    assert ui.inner_text("#devicePair").strip() == button
    assert "DeskMemory" in ui.inner_text("#deviceGuideHint")
    assert not ui.locator("#phoneQR").count()
    assert not ui.evaluate("calls.some(c => c.body?.action === 'syncQR')")
    box = ui.locator("#devicePair").bounding_box()
    assert box["height"] >= 44 and box["width"] >= 125
    assert box["y"] + box["height"] <= ui.locator("#deviceDrop").bounding_box()["y"]
    assert ui.locator("#deviceGuide").evaluate("e => e.scrollWidth <= e.clientWidth")
    ui.click("#devicePair")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.filter(c => c.body?.action === 'syncQR').length") == 1
    ui.click("#phoneClose")
    ui.wait_for_selector("#phoneQR", state="detached")


def test_device_receipts_actions_and_late_response_on_lock(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{syncing:true,nativeDrive:true,paired:true});
        inboxItems.push({name:"合同 <b>final</b>.pdf",id:"a",ts:1752651405,size:3401,canOpen:true},
                        {name:"unsafe.command",id:"b",ts:1752651400,size:300,canOpen:false});
    }""")
    ui.click("#nPhone")
    ui.wait_for_selector(".deviceRow")
    assert ui.inner_text("#deviceCount") == "2"
    assert not ui.locator(".deviceOpen b b").count()
    ui.click('[data-receipt=a] .deviceOpen')
    ui.click('[data-receipt=b] .deviceOpen')
    ui.click('[data-receipt=a] [data-op=copy]')
    ui.click('[data-receipt=a] [data-op=menu]')
    ui.wait_for_timeout(320)  # desktop menu guards against click-through
    ui.get_by_role("menuitem", name="Save a copy to Downloads").click()
    assert ui.evaluate("inboxCalls.slice(1)") == [
        {"action":"open","id":"a"},{"action":"reveal","id":"b"},
        {"action":"copy","id":"a"},{"action":"save","id":"a"}]
    ui.click("#deviceFolder")
    assert ui.evaluate("calls.at(-1).body") == {"what":"phoneSyncReceived"}
    ui.evaluate("window.inboxDelay=true;void phonePage.inbox()")
    ui.wait_for_function("!!window.resumeInbox")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#devicePage", state="detached")
    ui.evaluate("resumeInbox()")
    assert "unsafe.command" not in ui.locator("body").text_content()


def test_device_changed_google_account_hides_old_items(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,syncing:true,phoneOnline:true,paired:true});
        inboxItems.push({name:"report.pdf",id:"x",ts:1752651400,size:5,canOpen:true});
    }""")
    ui.click("#nPhone")
    ui.wait_for_selector(".deviceRow")
    ui.evaluate("statusData.driveBound=false; window.dispatchEvent(new Event('focus'))")
    ui.wait_for_selector("#deviceRebind")
    assert not ui.locator("#deviceDrop, .deviceRow, #nPhone.online").count()
    ui.click("#deviceRebind")
    ui.wait_for_selector("#phoneSyncStop")
    assert not ui.locator("#phonePick,#phoneShow").count()


def test_phone_page_direct_drop_and_narrow_window(ui):
    sent = _mock_send(ui)
    ui.set_viewport_size({"width": 510, "height": 690})
    ui.evaluate("""() => {
        LANG = "zh-Hans";applyLang();applyTheme("dark");applyFont("xl");
        Object.assign(statusData,{nativeDrive:true,syncing:true,paired:true});
        inboxItems.push({name:"a".repeat(210)+".pdf",id:"code",ts:1752651400,size:20,canOpen:true});
    }""")
    ui.click("#nPhone")
    ui.wait_for_selector(".deviceRow")
    assert ui.locator("#main").evaluate("n=>n.scrollWidth<=n.clientWidth+1")
    transfer = ui.evaluate_handle("""() => {
        const dt = new DataTransfer(); dt.items.add(new File(['ok'],'start.txt')); return dt;
    }""")
    for event in ("dragenter","dragover","drop"):
        ui.dispatch_event("#deviceList",event,{"dataTransfer":transfer})
    transfer.dispose()
    ui.wait_for_selector("#deviceProgress progress")
    assert len(sent) == 1 and sent[0][1]["name"] == ["start.txt"]
    assert not ui.is_visible("#phoneDialog") and not ui.is_visible("#dropOv")
    assert "start.txt" in ui.inner_text("#deviceProgress")


def _open_transfer(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{syncing:true,nativeDrive:true,paired:true});
        mini.resume(); window.deskMode("phone");
    }""")
    ui.wait_for_selector("#devicePaste")


def test_tray_shortcut_restores_full_window_and_obeys_lock(ui):
    ui.evaluate("""() => {
        Object.assign(statusData,{syncing:true,nativeDrive:true,paired:true});
        mini.resume(); window.deskMode("mini"); window.deskMode("phone");
    }""")
    ui.wait_for_selector("#devicePaste")
    assert not ui.locator(".miniMode").count()
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#devicePage",state="detached")
    ui.evaluate("window.deskMode('phone')")
    assert not ui.locator("#devicePage").count()
    ui.evaluate("document.body.classList.remove('locked');mini.resume()")
    ui.wait_for_selector("#devicePaste")
    assert not ui.evaluate("pasteCalls.length")


def test_explicit_native_paste_and_shortcut_without_clipboard_contents(ui):
    _open_transfer(ui)
    ui.evaluate("window.delayPaste = true")
    ui.click("#devicePaste")
    ui.wait_for_selector("#deviceProgress progress")
    assert ui.is_disabled("#devicePaste")
    assert "Preparing" in ui.inner_text("#deviceProgress")
    data, = ui.evaluate("pasteCalls")
    assert data["method"]=="POST" and data["body"] == {}
    assert data["headers"]["X-Token"] == "fixture" and data["headers"]["X-Unlock"] == "desktop-only"
    ui.evaluate("window.delayPaste=false;window.completePaste()")
    playwright.expect(ui.locator("#deviceProgress")).to_contain_text("copied file.pdf")
    ui.evaluate("window.pasteResult={ok:false,error:'empty',names:[]}")
    ui.keyboard.press("Control+v")
    playwright.expect(ui.locator("#deviceProgress")).to_contain_text("Copy a file")
    assert ui.evaluate("pasteCalls.length")==2


def test_keyboard_file_paste_once_and_text_fields_not_intercepted(ui):
    sent = _mock_send(ui)
    _open_transfer(ui)
    ui.evaluate("""() => {
        const data = new DataTransfer();
        data.items.add(new File(['abc'],'from paste.txt'));
        const input = document.createElement('textarea'); document.body.append(input);
        input.focus();
        input.dispatchEvent(new ClipboardEvent('paste',{bubbles:true,clipboardData:data}));
        input.remove();
        document.body.dispatchEvent(new KeyboardEvent("keydown",{key:"v",metaKey:true,bubbles:true}));
        document.body.dispatchEvent(new ClipboardEvent("paste",{bubbles:true,clipboardData:data}));
    }""")
    playwright.expect(ui.locator("#deviceProgress")).to_contain_text("from paste.txt")
    ui.wait_for_timeout(250)
    assert len(sent)==1 and sent[0][3]==b"abc" and not ui.evaluate("pasteCalls.length")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#devicePage",state="detached")
    ui.keyboard.press("Control+v")
    ui.wait_for_timeout(225)
    assert not ui.evaluate("pasteCalls.length")


def test_drop_anywhere_with_no_local_import_even_for_fast_drop(ui):
    sent = _mock_send(ui)
    ui.evaluate("""() => {
        Object.assign(statusData,{nativeDrive:true,syncing:true,paired:true});
        const dt = new DataTransfer(); dt.items.add(new File(['ok'],'anywhere.txt'));
        for (let type of ['dragenter','dragover','drop']) {
          document.querySelector('#nPhone').dispatchEvent(new DragEvent(type,{bubbles:true,cancelable:true,dataTransfer:dt}));
        }
    }""")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("anywhere.txt")
    # The filename is painted before the send request reaches the route.
    playwright.expect(ui.locator("#phoneProgress .phoneLocal span")).to_contain_text("queued")
    assert len(sent)==1 and sent[0][1]["mode"]==["drive"]
    assert not ui.is_visible("#upGo") and not ui.is_visible("#dropOv")


def test_live_progress_warns_on_stall_and_recovers_without_resending(ui):
    _open_transfer(ui)
    ui.evaluate("""() => {
        transfers.push({id:"slow",direction:"send",name:"video.mov",state:"active",progress:0.025,at:Date.now()/1000});
        window.dispatchEvent(new Event("focus"));
    }""")
    row=ui.locator("#phoneProgress .phoneUpload")
    playwright.expect(row).to_contain_text("2%")
    playwright.expect(row).to_contain_text("Waiting for Google Drive",timeout=9500)
    ui.evaluate("transfers[0].progress=.25; window.dispatchEvent(new Event('focus'))")
    playwright.expect(row).to_contain_text("25%")
    ui.evaluate("transfers[0].state='done'; window.dispatchEvent(new Event('focus'))")
    playwright.expect(row).to_contain_text("Uploaded")
    assert not ui.evaluate("pasteCalls.length")


def test_send_received_png_back_stays_indeterminate_until_drive_confirms(ui, tmp_path):
    sent = _mock_send(ui)
    received = tmp_path / "From iPhone" / "roundtrip.png"
    received.parent.mkdir()
    received.write_bytes(b"x" * 65126)
    ui.evaluate("""() => {
        statusData.phoneOnline = true;
        inboxItems.push({name:"roundtrip.png",id:"in",ts:Date.now()/1000,size:65126,canOpen:true});
        transfers.push({id:"in",direction:"receive",name:"roundtrip.png",state:"done",progress:1,at:Date.now()/1000});
    }""")
    _open_transfer(ui)
    _native_drag(ui, "#deviceDrop", received)
    playwright.expect(ui.locator("#deviceProgress")).to_contain_text("1 queued")
    ui.evaluate("""() => {
        statusData.drivePending = 1;
        transfers.push({id:"out",direction:"send",name:"roundtrip.png",state:"active",progress:0,
                        stage:"checking",at:Date.now()/1000});
        window.dispatchEvent(new Event("focus"));
    }""")
    row = ui.locator("#deviceProgress .phoneUpload")
    playwright.expect(row).to_contain_text("Connecting to Google Drive")
    assert not ui.locator("#deviceProgress .phoneLocal").count()
    assert not ui.is_visible("#deviceNotice")
    assert row.locator("progress").get_attribute("value") is None
    assert row.locator("progress").is_visible()
    ui.evaluate("""() => {
        const nativeNow = performance.now.bind(performance);
        performance.now = () => nativeNow() + 6500;
        window.dispatchEvent(new Event("focus"));
    }""")
    playwright.expect(row).to_contain_text("Waiting for Google Drive")
    assert "Check your connection" not in row.inner_text()
    ui.evaluate("""() => {
        statusData.drivePending = 2;
        transfers[1].stage = "uploading";
        window.dispatchEvent(new Event("focus"));
    }""")
    playwright.expect(row).to_contain_text("Uploading to Google Drive…")
    assert "0%" not in row.inner_text()
    playwright.expect(ui.locator("#deviceNotice")).to_have_text("Waiting to sync · 1")
    ui.evaluate("""() => {
        statusData.drivePending = 1;
        Object.defineProperty(navigator, "onLine", {configurable:true, value:false});
        window.dispatchEvent(new Event("offline"));
    }""")
    playwright.expect(row).to_contain_text("Offline")
    ui.evaluate("""() => {
        statusData.drivePending = 0;
        delete navigator.onLine;
        Object.assign(transfers[1], {state:"done",progress:1});
        window.dispatchEvent(new Event("online"));
    }""")
    playwright.expect(row).to_contain_text("Uploaded to Google Drive")
    assert not row.locator("progress").count()
    assert len(sent) == 1 and sent[0][1]["name"] == [received.name]


def test_failed_upload_shows_specific_reason_and_recovers(ui):
    _open_transfer(ui)
    ui.evaluate("""() => {
        Object.assign(statusData, {drivePending:1,driveError:true});
        transfers.push({id:"failed",direction:"send",name:"test.png",state:"failed",progress:0,
                        reason:"storage",at:Date.now()/1000});
        window.dispatchEvent(new Event("focus"));
    }""")
    row = ui.locator("#deviceProgress .phoneUpload")
    for reason, expected in [("storage", "Free up space"), ("rate", "limiting requests"),
                             ("denied", "denied access"), ("network", "Check your connection"),
                             ("service", "temporarily unavailable"), ("local", "read the queued file"),
                             ("unknown", "Upload failed")]:
        ui.evaluate("reason => {transfers[0].reason = reason;window.dispatchEvent(new Event('focus'))}", reason)
        playwright.expect(row).to_contain_text(expected)
        assert "Retrying automatically" in row.inner_text()
        assert not ui.is_visible("#deviceNotice")
    ui.evaluate("""() => {
        Object.assign(transfers[0], {state:"active",stage:"checking"});
        window.dispatchEvent(new Event("focus"));
    }""")
    playwright.expect(row).to_contain_text("Connecting to Google Drive")
    assert "Retrying" not in row.inner_text()
    assert not ui.is_visible("#deviceNotice")


def test_retry_only_unqueued_files(ui):
    _open_transfer(ui)
    sent = []
    def intake(route):
        sent.append(route.request.post_data_buffer)
        if len(sent) == 2:
            return route.fulfill(status=503, json={"error":"busy"})
        route.fulfill(json={"ok":True, "mode":"drive"})
    ui.route("**/api/phone/send?*", intake)
    with ui.expect_file_chooser() as picker:
        ui.click("#deviceChoose")
    picker.value.set_files([{"name":name+".txt", "mimeType":"text/plain", "buffer":name.encode()}
                            for name in ("one", "two", "three")])
    ui.click("#phoneProgress .linkbtn")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("2 queued")
    assert sent == [b"one", b"two", b"two", b"three"]


def test_locked_mid_paste_discards_names_and_next_paste_works(ui):
    _open_transfer(ui)
    ui.evaluate("window.delayPaste = true")
    ui.click("#devicePaste")
    ui.wait_for_function("window.completePaste !== undefined")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#devicePage",state="detached")
    ui.evaluate("window.completePaste(); window.delayPaste=false")
    assert not ui.locator("#phoneProgress").count()
    ui.evaluate("document.body.classList.remove('locked')")
    ui.wait_for_selector("#devicePaste")
    ui.click("#devicePaste")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("copied file.pdf")
