"""Desktop window → real UI server → disk queue → simulated Google API → inbox.

All files, user directories and authorizations are temporary fixtures. Only
the local desktop UI uses loopback HTTP, as it does in the packaged app.
"""
import json
from types import SimpleNamespace
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from deskmemory import cloud, phone_delivery, phone_drive, phone_paste, phone_sync, web
import test_phone_drive as drive_fixture
from test_phone_sync import fixture as profile, _add
from test_phone_ui import browser, _native_drag, playwright


def _until(check):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(.03)
    raise AssertionError("Timed out waiting for automatic delivery")


def _mock_drive(api, tmp_path, monkeypatch):
    root = Path(api.data_dir)
    home = tmp_path / "synthetic-user"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    (root / cloud.REFRESH_FILE).write_bytes(b"synthetic-grant")
    monkeypatch.setattr(cloud, "drive_token", lambda *args: drive_fixture.TOKEN)
    monkeypatch.setattr(phone_delivery, "POLL_SECONDS", .15)
    # Preserve random key material. Only match the fixture's namespace to the pair.
    fake = drive_fixture.FakeDrive()
    real_box = phone_drive.DriveBox

    def new_box(root, channel, key, inbox, get_token):
        box = real_box(root, channel, key, inbox, get_token)
        monkeypatch.setattr(drive_fixture, "PREFIX", box.prefix)
        monkeypatch.setattr(drive_fixture, "KEY", key)
        return box

    monkeypatch.setattr(phone_drive, "DriveBox", new_box)
    monkeypatch.setattr(phone_drive, "_http", fake.request)
    return home, fake


def test_todo_drive_roundtrip_merges_into_desktop_without_replacing_snapshot(profile, tmp_path, monkeypatch):
    from deskmemory import phone_todos

    api, _, _ = profile
    _, fake = _mock_drive(api, tmp_path, monkeypatch)
    monkeypatch.setattr(phone_todos, "IDLE", .1)
    monkeypatch.setattr(phone_todos, "POLL", .1)
    monkeypatch.setattr(phone_todos, "DEBOUNCE", .01)
    assert api.phone().command({"action": "driveStart"}, "")["syncing"]
    box = api.phone().mirror.delivery.box
    snapshot, = [fid for fid, row in fake.files.copy().items() if row["name"] == box.prefix + "s"]
    original = fake.content[snapshot]

    def desktop():
        rows = [fid for fid, row in fake.files.copy().items() if row["name"] == box.prefix + "ts"]
        if not rows or rows[0] not in fake.content:
            return {"items": [], "acks": {}}
        fid, = rows
        return json.loads(phone_drive._open(box.cipher, box.prefix + "ts", fake.content[fid]))

    try:
        api.update_loop({"action": "add", "text": "Private task"})
        _until(lambda: desktop()["items"])
        created = desktop()
        item, = created["items"]
        assert item["title"] == "Private task"
        # Simulate the phone's cumulative journal in its own, independently
        # authenticated file. Exercise the real desktop download and PATCH.
        client = "e" * 32
        data = {"v": 1, "client": client, "ops": [
            {"seq": 1, "action": "edit", "id": item["id"], "notes": "From phone"},
            {"seq": 2, "action": "done", "id": item["id"], "done": True},
        ]}
        label = box.prefix + "tw"
        mobile = phone_drive._seal(box.cipher, label, json.dumps(data).encode())
        fid = fake.insert(label, mobile)
        fake.files[fid]["version"] = "1"
        _until(lambda: desktop()["acks"].get(client) == 2)
        result = desktop()
        assert result["rev"] > created["rev"]
        changed, = result["items"]
        assert changed["done"] and changed["notes"] == "From phone"
        done, = api.loops()["done"]
        assert done["text"] == item["title"] and done["notes"] == "From phone"
        assert fake.content[fid] == mobile and fake.content[snapshot] == original
        assert len(fake.files) == 3 and not api.phone().transfers("")["transfers"]
        assert all(b"From phone" not in raw and b"Private task" not in raw for raw in fake.content.values())
    finally:
        api.stop_phone()


def test_window_drag_delivery_and_return(browser, profile, tmp_path, monkeypatch):
    api, _, _ = profile
    _add(api, "This is not a file upload")
    notifications = []
    api.recorder = SimpleNamespace(phone_received=lambda: notifications.append("saved"))
    home, fake = _mock_drive(api, tmp_path, monkeypatch)
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(api, "test-only", server.server_port)
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        page = browser.new_page(viewport={"width": 980, "height": 720}, reduced_motion="reduce")
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            # Disable unrelated startup flows. Both transfer endpoints use the
            # unmodified production server, authentication, CSP and HTTP body.
            page.add_init_script("""
                const originalFetch = window.fetch.bind(window);
                window.fetch = (url, opts) => ['/api/phone','/api/phone/transfers','/api/phone/inbox','/api/phone/paste'].includes(url)
                  ? originalFetch(url, opts) : new Promise(() => {});
            """)
            page.goto(f"http://127.0.0.1:{server.server_port}/?t=test-only&page=phone")
            page.evaluate("""() => {
                applyLang(); document.body.classList.remove('boot'); mini.resume();
            }""")
            page.wait_for_selector("#devicePage")
            page.wait_for_selector("#phoneIntro")
            assert api.phone().command({"action": "status"}, "")["introPending"]
            assert not page.locator("#phoneQR, #phoneStoreCode").count()
            page.click("#phoneIntroOK")
            page.wait_for_selector("#phoneIntro", state="hidden")
            _until(lambda: not api.phone().command({"action": "status"}, "")["introPending"])
            # A fresh controller sees the acknowledgement in the same profile
            # without depending on a particular browser session or HTTP port.
            reopened = phone_sync.Phone(api)
            try:
                assert not reopened.command({"action": "status"}, "")["introPending"]
            finally:
                reopened.close()
            assert not fake.calls
            page.click("#deviceConnect")
            page.wait_for_selector("#phoneQR")
            page.click("#phoneClose")
            page.wait_for_selector("#deviceDrop")
            before = api.store.conn.total_changes
            source = tmp_path / "报价 + #1.pdf"
            original = b"private offer 12345" * 73001
            source.write_bytes(original)
            _native_drag(page, '#deviceDrop', source)
            playwright.expect(page.locator("#phoneProgress")).to_contain_text("Uploaded to Google Drive", timeout=8000)
            delivery = api.phone().mirror.delivery
            _until(lambda: len(fake.files) == 3 and delivery.status()["drivePending"] == 0)
            assert {delivery.box.prefix + "s", delivery.box.prefix + "ts"} <= {
                r["name"] for r in fake.files.values()}
            row, = [r for r in fake.files.values() if "-p-" in r["name"]]
            assert source.name not in json.dumps(row, ensure_ascii=False)
            assert original[:80] not in fake.content[row["id"]]
            assert source.read_bytes() == original
            assert phone_drive._metadata(delivery.box.cipher, row) == (source.name, len(original))
            target = home / "DeskMemory Drop" / "From iPhone" / source.name
            target.write_bytes(b"keep")
            fid = fake.phone(b"returned content", source.name)
            _until(lambda: fid not in fake.files)
            assert target.read_bytes() == b"keep"
            assert (target.parent / "报价 + #1 (1).pdf").read_bytes() == b"returned content"
            playwright.expect(page.locator("#phoneProgress .phoneReceive b").first).to_contain_text("报价 + #1 (1).pdf")
            playwright.expect(page.locator("#deviceList .deviceOpen b")).to_have_text("报价 + #1 (1).pdf")
            page.click("#nToday")
            page.click("#nPhone")
            playwright.expect(page.locator("#deviceList .deviceOpen b")).to_have_text("报价 + #1 (1).pdf")
            playwright.expect(page.locator("#phoneIntro")).to_be_hidden()
            assert notifications == ["saved"]
            events = api.phone().transfers("")["transfers"]
            assert len(events) == 2
            assert all(e["progress"] == 1 and e["state"] == "done" for e in events)
            assert {e["direction"] for e in events} == {"send", "receive"}
            # Finder/Explorer is the only system stub in this path. The hotkey and
            # paste button both reach the authenticated handler and encrypted queue.
            copied = tmp_path / "粘贴.txt"
            copied.write_bytes(b"copied contents")
            monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: [str(copied)])
            page.click("#devicePaste")
            _until(lambda: any(e["name"] == copied.name and e["state"] == "done"
                               for e in api.phone().transfers("")["transfers"]))
            playwright.expect(page.locator(".phoneUpload").filter(has_text=copied.name)).to_contain_text("Uploaded")
            _until(lambda: delivery.status()["drivePending"] == 0)
            row, = [r for r in fake.files.values() if "-p-" in r["name"] and
                    phone_drive._metadata(delivery.box.cipher, r)[0] == copied.name]
            assert copied.name not in json.dumps(row, ensure_ascii=False)
            assert copied.read_bytes() not in fake.content[row["id"]]
            assert api.store.conn.total_changes == before
            assert not errors
        finally:
            api.stop_phone()
            page.close()
            server.shutdown()
            thread.join(timeout=5)
