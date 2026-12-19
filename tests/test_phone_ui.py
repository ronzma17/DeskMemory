"""Desktop pairing with synthetic profiles, no user accounts or cloud services.

Optional integration suite: install playwright and zxing-cpp, then install
Chromium with Playwright or set PHONE_CHROMIUM to a local browser executable.
"""
import base64
import io
import json
import os
import time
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
    # Keep unrelated requests, including the boot flow, pending. The real settings
    # page, its POST wrapper and all of the desktop interactions run unmodified.
    page.add_init_script("""
        window.calls = [];
        window.statusData = {state:"off", driveReady:false, syncing:false, synced:0, hosts:[],
            phoneOnline:false,pairedAt:0};
        window.transferCalls = [];
        window.transfers = [];
        window.inboxItems = [];
        window.inboxCalls = [];
        window.fetch = async (url, opts) => {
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
              case "start": Object.assign(d,{state:"waiting",expires:Date.now()/1000 + 180, qr:fixtureQR}); break;
              case "stop": d.state = "off"; break;
            }
            return Response.json(body.what ? {ok:true} : d);
        };""")
    page.route("**/*", lambda route: route.fulfill(body=page_html(tmp_path),
                                                    content_type="text/html; charset=utf-8"))
    page.goto("http://localhost:8410/?t=fixture")
    page.evaluate("qr => window.fixtureQR = qr", base64.b64encode(qr.getvalue()).decode())
    page.evaluate("""() => {
        UNLOCK = 'desktop-only'; applyLang();
        document.body.classList.remove('boot'); openSettings('general');
    }""")
    page.wait_for_selector("#phoneOpen")
    assert not page.evaluate("calls.length")
    yield page
    page.close()
    assert not errors


def test_offline_first_without_tailscale(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#phoneOpen")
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
    ui.click("#phoneOpen")
    ui.wait_for_selector("#phoneSyncStop")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneSyncStop")
    assert "key" in ui.inner_text("#phonePanel")
    ui.click("#phoneSyncCancel")
    assert ui.evaluate("statusData.syncing")
    ui.click("#phoneSyncStop")
    ui.click("#phoneConfirm")
    ui.wait_for_selector("#phoneDriveStart")
    assert ui.evaluate("calls.at(-1).body.action") == "syncStop"
    assert ui.evaluate("""calls.every(c => c.method==='POST' && c.headers['X-Token']==='fixture'
        && c.headers['X-Unlock']==='desktop-only' && !c.url.includes('?'))""")


def test_live_opt_in_revoke_and_lock(ui):
    ui.click("#phoneOpen")
    ui.click("#phoneLive")
    playwright.expect(ui.locator("#phoneError")).to_contain_text("Tailscale")
    ui.evaluate('statusData.hosts = ["100.107.0.42","100.103.1.8"]')
    ui.click("#phoneRetry")
    assert not ui.is_checked("#phoneAI")
    ui.select_option("#phoneHost", "100.103.1.8")
    ui.click("#phoneStart")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body") == {"action": "start", "ai": False, "host": "100.103.1.8"}
    ui.evaluate("""Object.assign(statusData,{state:"connected",expires:Date.now()/1000+86400})""")
    ui.wait_for_selector("#phoneQR", state="detached")
    ui.wait_for_selector("#phoneStop")
    assert not ui.locator("#phoneQR,#phonePick,#phoneFolder").count()
    ui.click("#phoneStop")
    ui.wait_for_selector("#phoneAI", state="attached")
    assert ui.evaluate("calls.at(-1).body") == {"action": "stop"}
    ui.locator("#phoneAI").evaluate("e => e.click()")
    ui.click("#phoneStart")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body.ai")
    ui.evaluate('document.body.classList.add("locked")')
    ui.wait_for_selector("#phoneDialog", state="detached")
    n = ui.evaluate("calls.length")
    ui.wait_for_timeout(2050)
    assert ui.evaluate("calls.length") == n


@pytest.mark.parametrize("lang,label", [("zh-Hans", "离线同步"), ("zh-Hant", "離線同步")])
def test_automatic_setup_in_small_dark_window(ui, lang, label):
    ui.set_viewport_size({"width": 540, "height": 490})
    ui.evaluate("""l => {
        LANG=l; applyTheme("dark"); applyFont("xl");
        statusData.driveReady = true;
    }""", lang)
    ui.click("#phoneOpen")
    assert ui.inner_text("#phoneOffline") == label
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
    assert not ui.is_visible("#devicePair")
    assert not ui.locator("#nPhone.online").count()


def test_pairing_success_waits_for_new_import_receipt_and_keeps_transfer(ui):
    ui.evaluate("Object.assign(statusData,{driveReady:true,pairedAt:10})")
    ui.click("#phoneOpen")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector("#phoneQR")
    ui.wait_for_timeout(1200)
    assert ui.is_visible("#phoneQR")
    ui.evaluate("statusData.pairedAt=11")
    playwright.expect(ui.locator("#phonePanel")).to_contain_text("iPhone paired")
    assert not ui.locator("#phoneQR").count()
    assert ui.is_enabled("#phonePick")
    ui.click("#phoneShow")
    ui.wait_for_selector("#phoneQR")
    ui.wait_for_timeout(1200)
    assert ui.is_visible("#phoneQR")


def test_rendered_code_opens_readonly_loopback_live(browser, tmp_path, monkeypatch):
    """Decode the rendered image, not the plain QR contents fed to the encoder."""
    zxing = pytest.importorskip("zxingcpp")
    from PIL import Image
    from deskmemory import config, crypto, phone_live, phone_sync, web
    from test_phone_live import Client

    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setenv("DESKMEMORY_HOME", str(profile))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(crypto, "_protect", bytes)
    monkeypatch.setattr(crypto, "_unprotect", bytes)
    monkeypatch.setattr(web.diagnostics, "start", lambda *args: None)
    monkeypatch.setattr(phone_live, "_hosts", lambda: ["127.0.0.1"])
    monkeypatch.setattr(phone_live, "_tail", lambda ip: ip == "127.0.0.1")
    ui = browser.new_page(viewport={"width": 1100, "height": 760}, reduced_motion="reduce")
    ui.set_default_timeout(7500)
    desktop = web.WebUI(config.Config(data_dir=profile), port=28056).start()

    def read_qr():
        image = ui.locator("#phoneQR")
        image.evaluate("img => img.decode()")
        decoded = zxing.read_barcode(Image.open(io.BytesIO(image.screenshot())).convert("L"))
        assert decoded, "Displayed QR could not be read"
        return decoded.text

    def capture(n):
        desktop.store.add(ts=time.time(), image_path="", dhash=str(n), app="Synthetic",
                          window_title="示例", size=(300, 200), text=f"Sample-{n}")

    try:
        capture(1)
        capture(2)
        # Only the authenticated page and its desktop iPhone controls are reachable.
        origin = f"http://127.0.0.1:{desktop.port}"
        ui.route("**/*", lambda route: route.continue_()
                 if route.request.url in (desktop.url, origin + "/api/phone", origin + "/api/phone/transfers")
                 or route.request.url.startswith(origin + "/api/phone/send?") else route.abort())
        ui.add_init_script("""const originalFetch = window.fetch;
            window.fetch=(url,opt)=>url.startsWith("/api/phone")?originalFetch(url,opt):new Promise(()=>{});""")
        ui.goto(desktop.url)
        ui.evaluate("""() => {applyLang();document.body.classList.remove("boot");openSettings("general");}""")
        ui.click("#phoneOpen")
        ui.click("#phoneLive")
        ui.click("#phoneStart")
        client = Client(json.loads(read_qr()))
        assert client.pair()["ai"] is False
        ui.wait_for_selector("#phoneQR", state="detached")
        ui.wait_for_selector("#phoneStop")
        assert not ui.locator("#phonePick").count()
        assert not ui.locator("#phoneQR").count()
        status, page = client.call("v1/list", {"kind": "timeline", "q": "", "day": "", "cursor": ""})
        assert status == 200 and len(page["items"]) == 2
        ui.click("#phoneStop")
        ui.wait_for_selector("#phoneStart")
    finally:
        ui.close()
        desktop.stop()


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
    ui.evaluate("""Object.assign(statusData,{syncing:true,nativeDrive:true,state:"connected",
                  expires:Date.now()/1000+600})""")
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
    _drag(ui, '#dropOv [data-send=""]')
    ui.wait_for_selector("#upGo")
    assert len(sent) == 1


def test_unpaired_drag_opens_setup_without_transferring(ui):
    sent = _mock_send(ui)
    _drag(ui, '#dropOv [data-send="setup"]')
    ui.wait_for_selector("#phoneDriveStart")
    assert not sent


def test_native_drive_start_and_modal_transfer(ui):
    sent = _mock_send(ui)
    ui.evaluate("statusData.driveReady=true")
    ui.click("#phoneOpen")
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
    ui.click("#phoneOpen")
    ui.wait_for_selector("#phoneDriveStart")
    assert not ui.locator("#phoneICloudStart,#phoneRoot,#phoneBrowse").count()
    ui.click("#phoneDriveStart")
    playwright.expect(ui.locator(".phoneWait")).to_contain_text("Google authorization")
    ui.wait_for_selector("#phoneQR")
    assert [c["url"] for c in ui.evaluate("calls")] == [
        "/api/phone","/api/restore/google","/api/restore/state","/api/phone"]
    assert ui.evaluate("calls.at(-1).body") == {"action": "driveStart"}
    assert ui.evaluate("""calls.every(c => c.headers['X-Token']==='fixture'
        && c.headers['X-Unlock']==='desktop-only')""")


def test_no_upload_after_closing_during_consent(ui):
    ui.click("#phoneOpen")
    ui.click("#phoneDriveStart")
    ui.wait_for_selector(".phoneWait")
    ui.click("#phoneClose")
    ui.wait_for_timeout(1150)
    assert len(ui.evaluate("calls")) == 2
    assert not ui.evaluate("statusData.syncing")


def test_drive_stale_credential_and_decline_retry_without_leaving_pairing(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#phoneOpen")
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
    ui.click("#phoneOpen")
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
    assert not ui.is_visible("#devicePair")
    assert ui.inner_text("#deviceState") == "Paired"
    assert not ui.locator("#nPhone.online").count()
    ui.evaluate("statusData.phoneOnline=true;window.dispatchEvent(new Event('focus'))")
    ui.wait_for_selector("#nPhone.online")
    assert ui.inner_text("#deviceState") == "Online"
    assert ui.evaluate("transferCalls.at(-1).body.focused")
    dot = "getComputedStyle(document.querySelector('#nPhone'),'::after').animationName"
    assert ui.evaluate(dot) == "none"
    ui.emulate_media(reduced_motion="no-preference")
    assert ui.evaluate(dot) == "presencePulse"
    ui.evaluate("statusData.phoneOnline=false;window.dispatchEvent(new Event('focus'))")
    ui.wait_for_selector("#nPhone.online",state="detached")
    assert ui.inner_text("#deviceState") == "Paired"
    assert ui.evaluate("inboxCalls") == [{"action":"list"}]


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
