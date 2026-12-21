"""Exercise the real HTTP pairing endpoint and Drive workers behind the UI.

Only the account provider and Google HTTP transport are replaced. No user
account, external network, installed cloud client or local folder grant.
"""
import base64
import hmac
import io
from pathlib import Path
import threading
import time

import pytest

pytest.importorskip("playwright.sync_api")
from test_phone_ui import browser
from test_phone_drive import FakeDrive, TOKEN
from test_phone_sync import _add, _read
import test_phone_drive as fake
from deskmemory import cloud, config, crypto, login, phone_drive, phone_sync, web


@pytest.mark.parametrize("existing", [False, True, "revoked"])
def test_google_phone_page_to_verified_import(browser, tmp_path, monkeypatch, existing):
    zxing = pytest.importorskip("zxingcpp")
    from PIL import Image

    profile = tmp_path / "profile"
    profile.mkdir()
    monkeypatch.setenv("DESKMEMORY_HOME", str(profile))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    for module in (cloud, crypto):
        monkeypatch.setattr(module, "_protect", bytes)
        monkeypatch.setattr(module, "_unprotect", bytes)
    monkeypatch.setattr(web.diagnostics, "start", lambda *args: None)
    monkeypatch.setattr(phone_sync, "INTERVAL", .5)
    # Accelerate both clocks. One busy export must not put the real 20s
    # backoff outside this synthetic account's five-second observation window.
    monkeypatch.setattr(phone_sync, "RETRY_DELAY", .15)
    monkeypatch.setattr(phone_sync.busy, "busy", lambda: "")
    # The QR carries the generated channel. The remote only accepts calls for it.
    channel = "7" * 32
    monkeypatch.setattr(fake, "PREFIX", f"dm1-{channel}-")
    class Channels:
        def token_hex(self, size):
            assert size == 16
            return channel
        def token_bytes(self, size):
            return bytes(range(size))
    monkeypatch.setattr(phone_sync, "secrets", Channels())
    remote = FakeDrive()
    monkeypatch.setattr(phone_drive, "_http", remote.request)
    calls = []
    release = threading.Event()

    def consent(client, secret):
        calls.append(client)
        assert release.wait(8)
        return "permission"

    def authorize(client, secret, grant):
        if grant == "revoked":
            raise login.LoginError('Google 400: {"error": "invalid_grant"}')
        assert grant == "permission"
        return {"access_token": TOKEN, "scope": login.DRIVE_APPDATA}

    def relay(url):
        assert url.endswith("/v1/config")
        return {"google_client_id": "desktop-client"}

    monkeypatch.setattr(login, "_json", relay)
    monkeypatch.setattr(login, "drive_consent", consent)
    monkeypatch.setattr(login, "refresh_access", authorize)
    if existing:
        from deskmemory.privacy import load_settings, save_settings
        settings = load_settings(profile)
        settings.google_client_id = "desktop-client"
        save_settings(profile, settings)
        cloud.save_google(profile, "revoked" if existing == "revoked" else "permission")
    desktop = web.WebUI(config.Config(data_dir=profile), port=28059).start()
    page = browser.new_page(viewport={"width": 970, "height": 730})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        _add(desktop.api, "Before pairing")
        origin = f"http://127.0.0.1:{desktop.port}"
        routes = [origin + path for path in ("/api/restore/state", "/api/restore/google",
                                             "/api/phone", "/api/phone/transfers")]
        page.route("**/*", lambda r: r.continue_() if r.request.url in [desktop.url, *routes] else r.abort())
        page.add_init_script(r"""const fetchReal = window.fetch;
          window.fetch=(url,opt)=>/^\/api\/(phone|restore)/.test(url)?fetchReal(url,opt):new Promise(()=>{});""")
        page.goto(desktop.url)
        page.evaluate("""() => {applyLang();document.body.classList.remove('boot');}""")
        page.click("#nPhone")
        page.click("#phoneIntroOK")
        page.click("#deviceOptions")
        page.click("#phoneDriveStart")
        if existing is not True:
            page.wait_for_selector(".phoneWait")
            assert not remote.calls
            release.set()
        image = page.locator("#phoneQR")
        image.evaluate("img => img.decode()")
        code = zxing.read_barcode(Image.open(io.BytesIO(image.screenshot())).convert("L")).text
        scheme, received, b64 = code.split(":")
        assert scheme == "dmcloud1" and received == channel
        assert "permission" not in code and str(profile) not in code
        key = base64.b64decode(b64, validate=True)
        snap = tmp_path / "snapshot"
        def records():
            fid, = (fid for fid, row in remote.files.copy().items() if row["name"] == fake.PREFIX + "s")
            snap.write_bytes(remote.content[fid])
            return _read(snap, key)["items"]
        assert len(records()) == 1
        assert desktop.api._cloud.get("running") is not True
        tag = hmac.digest(key, b"DeskMemory:imported:v1:" + received.encode(), "sha256")[:16].hex()
        remote.insert(fake.PREFIX + "d-" + tag, b"", "dm-import-v1")
        page.wait_for_selector("#phoneQR", state="detached")
        page.wait_for_selector("#deviceDrop")
        assert not page.locator("#phoneNow, #phoneRoot, #phoneBrowse").count()
        assert not page.locator("#nPhone.online").count()
        # An import confirms pairing only. A foreground signal turns the dot on.
        label = f"DeskMemory:foreground:v1:{received}"
        marker = hmac.digest(key, label.encode(), "sha256")[:16].hex()
        epoch = int(time.time())
        proof = hmac.digest(key, f"{label}:{epoch}".encode(), "sha256")[:16].hex()
        remote.insert(fake.PREFIX + "d-" + marker, b"", f"{epoch}:{proof}")
        page.wait_for_selector("#nPhone.online", state="attached")
        if existing == "revoked":
            # After reconnecting, exercise a real retry of the automatic path.
            mirror = desktop.api.phone().mirror
            refresh = mirror.refresh
            busy_once = threading.Event()

            def transient(*args, **kwargs):
                if kwargs.get("session") is not None and not busy_once.is_set():
                    busy_once.set()
                    raise TimeoutError
                return refresh(*args, **kwargs)

            monkeypatch.setattr(mirror, "refresh", transient)
            assert busy_once.wait(4), "automatic refresh did not run"
        _add(desktop.api, "Automatically published")
        deadline = time.monotonic() + 5
        while len(records()) < 2 and time.monotonic() < deadline:
            time.sleep(.1)
        assert len(records()) == 2
        assert calls == ([] if existing is True else ["desktop-client"])
        assert not errors
    finally:
        release.set()
        page.close()
        desktop.stop()
