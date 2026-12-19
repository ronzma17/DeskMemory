"""Desktop pairing with synthetic profiles, no user accounts or cloud services.

Optional integration suite: install playwright and zxing-cpp, then install
Chromium with Playwright or set PHONE_CHROMIUM to a local browser executable.
"""
import base64
import io
import json
import os
import time
import zlib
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
        window.statusData = {state:"off", parent:"/Drive", syncing:false, synced:0, hosts:[],
            snapshotFolder:"/Drive/<b>Test</b>/DeskMemory Sync", folder:"/Drop"};
        window.fetch = async (url, opts) => {
            if (!["/api/phone","/api/system/open"].includes(url)) return new Promise(()=>{});
            const body = JSON.parse(opts.body);
            calls.push({url, method:opts.method, headers:opts.headers, body});
            const d = statusData;
            if (d.error) return Response.json(d);
            switch (body.action) {
              case "driveStart": d.nativeDrive = true;
              case "export": case "syncQR":
                d.syncing = true; d.synced = 1770000000;
                return Response.json({...d,snapshotQR:fixtureQR});
              case "syncStop": d.syncing = false; break;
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
    ui.click("#phoneOpen")
    playwright.expect(ui.locator("#phoneRoot")).to_have_value("/Drive")
    assert "3,000" in ui.inner_text("#phonePanel")
    ui.fill("#phoneRoot", " ")
    assert ui.is_disabled("#phoneExport")
    ui.fill("#phoneRoot", "/Drive/私用")
    ui.click("#phoneExport")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body") == {"action": "export", "parent": "/Drive/私用"}
    assert ui.evaluate('document.querySelector("#phoneQR").src.startsWith("blob:")')
    assert not ui.locator("#phonePath b").count()
    ui.evaluate("window.dispatchEvent(new Event('blur'))")
    assert not ui.is_visible("#phoneQR")
    ui.evaluate("window.dispatchEvent(new Event('focus'))")
    assert ui.is_visible("#phoneQR")
    ui.click("#phoneFolder")
    assert ui.evaluate("calls.at(-1).body") == {"what": "phoneSync"}
    ui.click("#phoneHide")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneNow")
    assert ui.evaluate("calls.at(-1).body.action") == "syncNow"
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
    ui.wait_for_selector("#phoneRoot")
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
    ui.wait_for_selector("#phoneFolder")
    assert not ui.locator("#phoneQR").count()
    ui.click("#phoneFolder")
    assert ui.evaluate("calls.at(-1).body") == {"what": "phone"}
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
def test_picker_and_small_dark_window(ui, lang, label):
    ui.set_viewport_size({"width": 540, "height": 490})
    ui.evaluate("""l => {
        LANG=l; applyTheme("dark"); applyFont("xl");
        window.pywebview = {api:{pick_folder:async()=>["/iCloud/个人"]}};
    }""", lang)
    ui.click("#phoneOpen")
    assert ui.inner_text("#phoneOffline") == label
    ui.click("#phoneBrowse")
    playwright.expect(ui.locator("#phoneRoot")).to_have_value("/iCloud/个人")
    ui.click("#phoneExport")
    ui.wait_for_selector("#phoneQR")
    assert ui.locator("#phoneDialog").evaluate("e => e.scrollWidth<=e.clientWidth+1")
    ui.click("#phoneClose")
    ui.wait_for_selector("#phoneDialog", state="detached")


def test_existing_snapshot_is_explained_and_folder_can_be_changed(ui):
    ui.click("#phoneOpen")
    ui.wait_for_selector("#phoneExport")
    ui.evaluate('statusData.error = "exists"')
    ui.click("#phoneExport")
    playwright.expect(ui.locator("#phoneError")).to_contain_text("already exists")
    ui.evaluate('delete statusData.error')
    ui.fill("#phoneRoot", "/Drive/Other")
    ui.click("#phoneExport")
    ui.wait_for_selector("#phoneQR")
    assert ui.evaluate("calls.at(-1).body.parent") == "/Drive/Other"


def test_rendered_codes_open_actual_sync_and_loopback_live(browser, tmp_path, monkeypatch):
    """Decode the rendered image, not the plain QR contents fed to the encoder."""
    zxing = pytest.importorskip("zxingcpp")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from PIL import Image
    from deskmemory import config, crypto, phone_live, phone_sync, web
    from test_phone_live import Client

    profile = tmp_path / "profile"
    drive = tmp_path / "iCloudDrive"
    profile.mkdir()
    drive.mkdir()
    monkeypatch.setenv("DESKMEMORY_HOME", str(profile))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(crypto, "_protect", bytes)
    monkeypatch.setattr(crypto, "_unprotect", bytes)
    monkeypatch.setattr(web.diagnostics, "start", lambda *args: None)
    monkeypatch.setattr(phone_live, "_hosts", lambda: ["127.0.0.1"])
    monkeypatch.setattr(phone_live, "_tail", lambda ip: ip == "127.0.0.1")
    snapshot = drive / "DeskMemory Sync" / "DeskMemory.dmsnap"
    ui = browser.new_page(viewport={"width": 1100, "height": 760}, reduced_motion="reduce")
    ui.set_default_timeout(7500)
    desktop = web.WebUI(config.Config(data_dir=profile), port=28056).start()

    def read_qr():
        image = ui.locator("#phoneQR")
        image.evaluate("img => img.decode()")
        decoded = zxing.read_barcode(Image.open(io.BytesIO(image.screenshot())).convert("L"))
        assert decoded, "Displayed QR could not be read"
        return decoded.text

    def records(code):
        raw = snapshot.read_bytes()
        assert raw.startswith(b"DMSNAP1\n") and code.startswith("dmsnap1:")
        key = base64.b64decode(code.split(":", 1)[1])
        compact = AESGCM(key).decrypt(raw[12:24], raw[24:], raw[:12])
        body = zlib.decompress(compact, -15)
        assert len(body) == int.from_bytes(raw[8:12], "big")
        return json.loads(body)["items"]

    def capture(n):
        desktop.store.add(ts=time.time(), image_path="", dhash=str(n), app="Synthetic",
                          window_title="示例", size=(300, 200), text=f"Sample-{n}")

    try:
        capture(1)
        # Only the authenticated page and its desktop iPhone controls are reachable.
        origin = f"http://127.0.0.1:{desktop.port}"
        ui.route("**/*", lambda route: route.continue_()
                 if route.request.url in (desktop.url, origin + "/api/phone")
                 or route.request.url.startswith(origin + "/api/phone/send?") else route.abort())
        ui.add_init_script("""const originalFetch = window.fetch;
            window.fetch=(url,opt)=>url==="/api/phone"?originalFetch(url,opt):new Promise(()=>{});""")
        ui.goto(desktop.url)
        ui.evaluate("""() => {applyLang();document.body.classList.remove("boot");openSettings("general");}""")
        ui.click("#phoneOpen")
        playwright.expect(ui.locator("#phoneRoot")).to_have_value(str(drive))
        ui.click("#phoneExport")
        code = read_qr()
        assert len(records(code)) == 1
        ui.click("#phoneHide")
        ui.wait_for_selector("#phoneNow")
        f = tmp_path / "sample.txt"
        f.write_bytes(b"sample bytes")
        _native_drag(ui, "#phonePick", f)
        playwright.expect(ui.locator("#phoneProgress")).to_contain_text("saved to the sync folder")
        assert (snapshot.parent / "To iPhone" / "sample.txt").read_bytes() == f.read_bytes()
        capture(2)
        ui.click("#phoneNow")
        ui.wait_for_selector("#phoneNow:enabled")
        assert len(records(code)) == 2
        ui.click("#phoneShow")
        assert read_qr() == code
        ui.click("#phoneLive")
        ui.click("#phoneStart")
        client = Client(json.loads(read_qr()))
        assert client.pair()["ai"] is False
        ui.wait_for_selector("#phoneFolder")
        _drag(ui, "#phonePick", "live.txt")
        ui.wait_for_selector("#phoneProgress progress", state="detached")
        assert (tmp_path / "DeskMemory Drop" / "To iPhone" / "live.txt").read_bytes() == b"sample bytes"
        assert not ui.locator("#phoneQR").count()
        status, page = client.call("v1/list", {"kind": "timeline", "q": "", "day": "", "cursor": ""})
        assert status == 200 and len(page["items"]) == 2
        ui.click("#phoneStop")
        ui.wait_for_selector("#phoneStart")
        ui.click("#phoneOffline")
        ui.click("#phoneSyncStop")
        ui.click("#phoneConfirm")
        ui.wait_for_selector("#phoneExport")
        assert not (profile / phone_sync.CONFIG).exists() and snapshot.is_file()
        ui.click("#phoneExport")
        playwright.expect(ui.locator("#phoneError")).to_contain_text("already exists")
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
    ui.evaluate("""Object.assign(statusData,{syncing:true,state:"connected",
                  expires:Date.now()/1000+600})""")
    for n, mode in enumerate(["live", "folder"]):
        _drag(ui, f'#dropOv [data-send="{mode}"]')
        ui.wait_for_selector("#phoneProgress progress", state="detached")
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
    assert len(sent) == 2


def test_unpaired_drag_opens_setup_without_transferring(ui):
    sent = _mock_send(ui)
    _drag(ui, '#dropOv [data-send="setup"]')
    ui.wait_for_selector("#phoneRoot")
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
    ui.wait_for_selector("#phoneProgress progress", state="detached")
    assert sent[-1][1]["mode"] == ["drive"]


@pytest.mark.parametrize("name", ["stopped.txt", "wrong.txt"])
def test_drop_failure_does_not_claim_delivery_or_change_channel(ui, name):
    sent = _mock_send(ui)
    ui.evaluate("statusData.syncing=true")
    _drag(ui, '#dropOv [data-send="folder"]', name)
    ui.wait_for_selector("#phoneProgress.failed")
    assert "0/1" in ui.inner_text("#phoneProgress")
    assert len(sent) == 1


def test_cancel_and_lock_stop_transfer(ui):
    ui.evaluate("""() => {
        statusData.syncing = true;
        window.aborts=0;
        XMLHttpRequest.prototype.send = function() {
            this.abort = ()=>{window.aborts++;this.onabort()};
        };
    }""")
    _drag(ui, '#dropOv [data-send="folder"]')
    ui.click("#phoneProgress button")
    playwright.expect(ui.locator("#phoneProgress")).to_contain_text("Stopped")
    assert ui.evaluate("aborts") == 1
    _drag(ui, '#dropOv [data-send="folder"]')
    ui.wait_for_selector("#phoneProgress progress")
    ui.evaluate("document.body.classList.add('locked')")
    ui.wait_for_selector("#phoneProgress",state="detached")
    assert ui.evaluate("aborts") == 2


def test_drive_auth_error_points_to_backup_and_disables_drive_start(ui):
    ui.evaluate("statusData.driveReady=true")
    ui.click("#phoneOpen")
    ui.wait_for_selector("#phoneDriveStart")
    ui.evaluate('Object.assign(statusData,{driveReady:false,error:"drive_auth"})')
    ui.click("#phoneDriveStart")
    playwright.expect(ui.locator("#phoneError")).to_contain_text("Google Drive access")
    assert "Settings" in ui.inner_text("#phoneDriveIntro")
    assert not ui.is_visible("#phoneDriveStart")
    assert ui.is_visible("#phoneExport")
    ui.click("#phoneBackup")
    ui.wait_for_selector("#cloudCard")
    assert not ui.is_visible("#phoneDialog")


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
