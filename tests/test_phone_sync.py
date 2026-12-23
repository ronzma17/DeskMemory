"""End-to-end snapshots on fresh SQLCipher profiles only, never a real cloud account."""
import base64
import io
import json
from pathlib import Path
import zlib
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from deskmemory import clipboard, cloud, crypto, jobs, phone_drive, phone_sync
from deskmemory.phone_drop import Drop, FROM_PHONE, TO_PHONE
from deskmemory.store import Store
from deskmemory.web import Api


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    root = tmp_path / "private"
    root.mkdir()
    drive = tmp_path / "Drive"
    drive.mkdir()
    key = bytes(range(32))
    monkeypatch.setattr(crypto, "_protect", lambda data: data[::-1])
    monkeypatch.setattr(crypto, "_unprotect", lambda data: data[::-1])
    (root / crypto.KEY_FILE).write_bytes(key[::-1])
    store = Store(root / "screenmemory.db", key)
    api = Api(store, root)
    clips = clipboard.History(root / "clipboard.db", key)
    clips.set_history(True, False)
    try:
        yield api, drive, clips
    finally:
        api.stop_phone()
        store.close()
        clips.db.close()


def test_iphone_intro_is_per_profile_independent_of_pairing(fixture):
    api, _, _ = fixture
    status = api.phone().command({"action": "status", "intro": True, "appStoreID": "1234567890"}, "")
    assert status["introPending"] and not status["syncing"]
    assert "introStoreQR" not in status and "snapshotQR" not in status
    assert api.phone().command({"action": "introSeen"}, "") == {"ok": True}
    assert not (api.data_dir / phone_sync.CONFIG).exists()
    assert not (api.data_dir / cloud.REFRESH_FILE).exists()
    api.stop_phone(forget=True)
    assert api.phone().command({"action": "status", "intro": True}, "")["introPending"] is False


def test_iphone_intro_respects_lock(fixture):
    api, _, _ = fixture
    api.lock.setup("1357", "pin")
    proof = api.lock.set_mode("1357", True)["key"]
    assert api.phone().command({"action": "introSeen"}, "") == {"error": "locked"}
    assert api.phone().command({"action": "status", "intro": True}, proof)["introPending"]


def test_store_qr_only_encodes_release_url_on_first_iphone_page(fixture, monkeypatch):
    api, _, _ = fixture
    codes = []
    monkeypatch.setattr(phone_sync, "_qr_png", lambda text: codes.append(text) or "png")
    command = api.phone().command
    for invalid in ("", "com.mydeskmemory.companion", "12345678?x", "１２３４５６７８"):
        monkeypatch.setattr(phone_sync, "APP_STORE_ID", invalid)
        assert "introStoreQR" not in command({"action": "status", "intro": True}, "")
    monkeypatch.setattr(phone_sync, "APP_STORE_ID", "1234567890")
    assert "introStoreQR" not in command({"action": "status"}, "")
    result = command({"action": "status", "intro": True}, "")
    assert result["introStoreQR"] == "png" and "snapshotQR" not in result
    command({"action": "introSeen"}, "")
    assert "introStoreQR" not in command({"action": "status", "intro": True}, "")
    assert codes == ["https://apps.apple.com/app/id1234567890"]


def _add(api, text):
    return api.store.add(ts=1710000000, image_path="", dhash="1", app="Editor",
                         window_title="Draft", size=(640, 480), text=text)


def _read(path, secret):
    b = path.read_bytes()
    assert b.startswith(b"DMSNAP1\n")
    plain = AESGCM(secret).decrypt(b[12:24], b[24:], b[:12])
    raw = zlib.decompress(plain, -15)
    assert int.from_bytes(b[8:12], "big") == len(raw)
    return json.loads(raw)


def prepare_drive(api, home, monkeypatch):
    """Supply the real worker with a synthetic grant and no internet transport."""
    def publish(box, source, active):
        assert active()
        assert source.read_bytes().startswith(phone_sync.MAGIC)

    def offline(*args, **kwargs):
        raise OSError("deliberately offline")

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(cloud, "has_drive", lambda *_: True)
    monkeypatch.setattr(phone_drive.DriveBox, "publish", publish)
    monkeypatch.setattr(phone_drive.DriveBox, "receive", lambda self, active: 0)
    monkeypatch.setattr(phone_drive.DriveBox, "read_todos", lambda self, previous, active: None)
    monkeypatch.setattr(phone_drive.DriveBox, "write_todos", lambda self, data, active: None)
    monkeypatch.setattr(phone_drive.DriveBox, "read_import", lambda self, previous, active: None)
    monkeypatch.setattr(phone_drive.DriveBox, "read_messages", lambda self, previous, active: None)
    monkeypatch.setattr(phone_drive.DriveBox, "write_messages", lambda self, data, active: None)
    monkeypatch.setattr(phone_drive.DriveBox, "send", offline)
    (api.data_dir / cloud.REFRESH_FILE).write_bytes(b"synthetic grant")


def _start(api, drive, monkeypatch):
    prepare_drive(api, drive, monkeypatch)
    state = api.phone().command({"action": "driveStart"}, "")
    assert state["syncing"] and state["nativeDrive"] and "error" not in state, state.keys()
    assert base64.b64decode(state["snapshotQR"]).startswith(b"\x89PNG")
    mirror = api.phone().mirror
    return mirror, mirror.delivery.folder / phone_sync.FILE


def test_only_drive_pairing_no_interface_discovery_or_listener(fixture, monkeypatch):
    import psutil
    import socket
    api, drive, _ = fixture

    def unexpected(*args, **kwargs):
        pytest.fail("Pairing must not enumerate interfaces or start another listener")

    monkeypatch.setattr(psutil, "net_if_addrs", unexpected)
    monkeypatch.setattr(socket.socket, "bind", unexpected)
    phone = api.phone()
    retired = {"state", "ai", "host", "hosts", "expires", "qr"}
    for paired in (False, True):
        if paired:
            mirror, _ = _start(api, drive, monkeypatch)
            original = mirror.delivery
        for action in ("start", "stop", "ask"):
            assert phone.command({"action": action, "ai": True, "host": "127.0.0.1"}, "") == {
                "error": "unsupported"}
        status = phone.command({"action": "status"}, "")
        assert not retired.intersection(status)
        assert status["syncing"] is paired
        if paired:
            assert phone.mirror.delivery is original
            qr = phone.command({"action": "syncQR"}, "")
            assert qr["snapshotQR"] and not retired.intersection(qr)
        else:
            assert not phone.mirror.config.exists() and not phone.mirror.worker


def test_drive_permissions_are_independent_of_desktop_ai(fixture, monkeypatch):
    from deskmemory import ask
    api, drive, _ = fixture
    _start(api, drive, monkeypatch)
    _, allowed = api.phone().send_target("drive", "")
    (api.data_dir / ask.AI_KEY_FILE).write_bytes(b"changed provider")
    assert allowed()
    (api.data_dir / ask.RELAY_TOKEN_FILE).write_bytes(b"changed account")
    assert not allowed()


def test_account_change_while_waiting_for_google_cannot_start_export(fixture, monkeypatch):
    api, drive, _ = fixture
    prepare_drive(api, drive, monkeypatch)

    def switch(root, _settings):
        (root / cloud.REFRESH_FILE).write_bytes(b"a different Google account")
        return True

    monkeypatch.setattr(cloud, "has_drive", switch)
    result = api.phone().command({"action": "driveStart"}, "")
    assert result["error"] and "snapshotQR" not in result
    assert not api.phone().mirror.delivery and not api.phone().mirror.config.exists()


def test_disabled_then_export_cloud_copy_and_reopen_after_exit(fixture, monkeypatch):
    api, drive, clips = fixture
    assert api._phone is None
    assert not list(drive.iterdir())
    assert not api.phone().command({"action": "status"}, "")["syncing"]
    assert not list(drive.iterdir())
    _add(api, "苹果 project")
    clips.add("Pages", "text", "workshop")
    mirror, target = _start(api, drive, monkeypatch)
    key = mirror.current
    assert key != api.store.key
    assert b"workshop" not in target.read_bytes() and key not in target.read_bytes()
    with pytest.raises(InvalidTag):
        _read(target, api.store.key)
    data = _read(target, key)
    assert {item["text"] for item in data["items"]} == {"Draft\n苹果project", "workshop"}
    assert "snapshotQR" not in api.phone().command({"action": "status"}, "")
    before = target.read_bytes()
    mirror.refresh()
    assert target.read_bytes() == before
    api.stop_phone()
    # Desktop stopped and database unavailable. The previous copy is self-contained.
    assert _read(target, key) == data
    second = phone_sync.Mirror(api.data_dir, api.lock, lambda: False, api._settings)
    try:
        assert second.current == key
        _add(api, "new OCR")
        clips.setting("paused", "1")
        second.refresh()
        assert {r["text"] for r in _read(target, key)["items"]} == {"Draft\n苹果project", "Draft\nnew OCR"}
        second.suspend(forget=True)
        assert not second.config.exists()
        assert target.exists()
        second.refresh()
        assert not second.current
    finally:
        second.suspend()


def test_ask_picker_change_alone_updates_encrypted_copy(fixture, monkeypatch):
    api, drive, _ = fixture
    mirror, target = _start(api, drive, monkeypatch)
    assert _read(target, mirror.current)["askModel"] == "auto"
    prefs = {"askModel": "claude-sonnet-5-5", "keyModel": "private-provider", "sort": "recent"}
    api.set_flag({"name": "prefs", "value": json.dumps(prefs)})
    mirror.refresh()
    selected = target.read_bytes()
    data = _read(target, mirror.current)
    assert data["askModel"] == "claude-sonnet-5-5"
    assert b"claude-sonnet-5-5" not in selected
    assert "private-provider" not in json.dumps(data)
    # Other UI preferences must not trigger a redundant upload.
    prefs["sort"] = "name"
    api.set_flag({"name": "prefs", "value": json.dumps(prefs)})
    mirror.refresh()
    assert target.read_bytes() == selected
    prefs["askModel"] = "auto"
    api.set_flag({"name": "prefs", "value": json.dumps(prefs)})
    mirror.refresh()
    assert _read(target, mirror.current)["askModel"] == "auto"


def test_failures_leave_last_good_copy_and_lock_revokes_access(fixture, monkeypatch):
    api, drive, clips = fixture
    mirror, target = _start(api, drive, monkeypatch)
    previous = target.read_bytes()
    api.lock.setup("1357", "pin")
    proof = api.lock.set_mode("1357", True)["key"]
    assert api.phone().command({"action": "syncQR"}, "") == {"error": "locked"}
    assert "snapshotQR" in api.phone().command({"action": "syncQR"}, proof)
    with jobs.heavy("delete"):
        assert api.phone().command({"action": "syncNow"}, proof)["error"] == "busy"
    api.lock.lock_now()
    with pytest.raises(PermissionError):
        mirror.refresh(force=True)
    proof = api.lock.unlock("1357")["key"]
    with monkeypatch.context() as m:
        def stalled(data, key):
            clips.setting("paused", "1")
            return b"not for publication"
        m.setattr(phone_sync, "seal", stalled)
        assert api.phone().command({"action": "syncNow"}, proof)["error"] == "busy"
    assert target.read_bytes() == previous
    assert not list(target.parent.glob(".phone-*"))
    (api.data_dir / crypto.KEY_FILE).write_bytes(b"new profile")
    with pytest.raises(PermissionError):
        mirror.refresh(force=True)
    assert target.read_bytes() == previous


def test_stop_while_collecting_prevents_publish(fixture, monkeypatch):
    api, drive, clips = fixture
    prepare_drive(api, drive, monkeypatch)
    phone = api.phone()
    def race(reader, allowed):
        phone.mirror.suspend(forget=True)
        assert not allowed()
        return {"items": [], "images": {}}
    monkeypatch.setattr(phone_sync, "collect", race)
    assert "error" in phone.command({"action":"driveStart"}, "")
    assert not phone.mirror.current and not phone.mirror.config.exists()
    assert not list(api.data_dir.rglob(phone_sync.FILE))


def test_only_the_selected_transfer_directories(fixture):
    api, drive, _ = fixture
    assert api.phone().command({"action": "export", "parent": str(api.data_dir)}, "")["error"] == "unsupported"
    drop = Drop(drive)
    first = drop.receive("file.pdf", io.BytesIO(b"abc"), 3, lambda: True)
    second = drop.receive("file.pdf", io.BytesIO(b"xyz"), 3, lambda: True)
    assert first["name"] == "file.pdf" and second["name"] == "file (1).pdf"
    assert not drop.files()
    for name in ["../x", "a:b", r"x\y", ".hidden", "CON.exe", "a.png.", "file\x00"]:
        with pytest.raises(ValueError):
            drop.receive(name, io.BytesIO(), 0, lambda: True)
    with pytest.raises(PermissionError):
        drop.receive("incomplete", io.BytesIO(b"abc"), 3, lambda: False)
    with pytest.raises(ValueError):
        drop.receive("incomplete", io.BytesIO(b"abc"), 30, lambda: True)
    assert len(list((drive / FROM_PHONE).iterdir())) == 2
    outbound = drive / TO_PHONE / "Send.txt"
    outbound.write_bytes(b"out")
    item, = drop.files()
    outbound.write_bytes(b"updated")
    with pytest.raises(KeyError):
        drop.open(item["id"])
    with pytest.raises(KeyError):
        drop.open("../Send.txt")


def test_recent_inbox_is_scoped_to_the_paired_routes(fixture, monkeypatch):
    api, drive, _ = fixture
    phone = api.phone()
    idle = {"active": False, "transfers": [], "phoneOnline": False, "paired": False, "driveBound": False}
    assert phone.transfers("") == idle
    mirror, target = _start(api, drive, monkeypatch)
    assert phone.open_folder("phoneSyncReceived") == drive / "DeskMemory Drop" / FROM_PHONE
    for invalid in ("phoneReceived", "phone"):
        with pytest.raises(ValueError):
            phone.open_folder(invalid)
    assert phone.transfers("")["active"] and not phone.transfers("")["transfers"]
    mirror.delivery._progress("receive", "id", "私人.pdf", 1, "done")
    assert phone.transfers("")["transfers"][0]["name"] == "私人.pdf"
    api.lock.setup("1357", "pin")
    proof = api.lock.set_mode("1357", True)["key"]
    assert phone.transfers("") == idle
    with pytest.raises(PermissionError):
        phone.received_folder("drive", "")
    assert phone.transfers(proof)["active"]
    api.lock.lock_now()
    assert phone.transfers(proof) == idle
    mirror.suspend(forget=True)
    assert phone.transfers(api.lock.unlock("1357")["key"]) == idle


def test_only_drive_qr_and_only_explicit_requests_reveal_invitation(fixture, monkeypatch):
    import qrcode
    api, drive, _ = fixture
    make = qrcode.make
    captured = []

    def capture(data):
        captured.append(data)
        return make(data)

    monkeypatch.setattr(qrcode, "make", capture)
    mirror, _ = _start(api, drive, monkeypatch)
    phone = api.phone()
    scheme, channel, encoded = captured[0].split(":")
    assert scheme == "dmcloud1" and channel == mirror.delivery.channel
    assert base64.b64decode(encoded, validate=True) == mirror.current
    for data in (phone.command({"action": "status"}, ""), phone.transfers("")):
        assert "snapshotQR" not in data
        assert not any(value in json.dumps(data) for value in (encoded, channel))
    assert len(captured) == 1
    assert phone.command({"action": "syncQR"}, "")["snapshotQR"]
    assert captured[0] == captured[1]
    assert phone.command({"action": "driveStart"}, "")["error"] == "busy"


def test_online_indicator_follows_only_active_drive_foreground_lease(fixture, monkeypatch):
    import hmac
    import time
    api, drive, _ = fixture
    mirror, _ = _start(api, drive, monkeypatch)
    phone = api.phone()
    box = mirror.delivery.box
    box.paired_at = time.time()
    idle = phone.transfers("", focused=False)
    assert not mirror.delivery._focus_until
    assert not idle["phoneOnline"] and idle["pairedAt"] == box.paired_at
    assert idle["driveBound"] and not idle["paired"]
    stamp = int(time.time())
    payload = f"DeskMemory:foreground:v1:{mirror.delivery.channel}:{stamp}"
    tag = hmac.digest(mirror.current, payload.encode(), "sha256")[:16].hex()
    box._observe_presence({"description": f"{stamp}:{tag}", "size": "0"}, None)
    assert phone.transfers("")["phoneOnline"] and phone.transfers("")["paired"]
    assert mirror.delivery._focus_until > 0
    assert phone.command({"action": "status"}, "")["phoneOnline"]
    api.lock.setup("3179", "pin")
    proof = api.lock.set_mode("3179", True)["key"]
    assert phone.transfers(proof)["phoneOnline"]
    api.lock.lock_now()
    assert not phone.transfers(proof)["phoneOnline"]
    proof = api.lock.unlock("3179")["key"]
    (api.data_dir / cloud.REFRESH_FILE).write_bytes(b"changed grant")
    switched = phone.transfers(proof)
    assert not switched["phoneOnline"] and not switched["pairedAt"]
    assert not switched["paired"] and not switched["driveBound"]
    with pytest.raises(PermissionError):
        phone.received_folder("drive", proof)
    assert "snapshotQR" not in phone.command({"action": "syncQR"}, proof)
    phone.command({"action": "syncStop"}, proof)
    assert not phone.transfers(proof)["phoneOnline"]


def test_paired_survives_restart_without_new_import_or_presence(fixture, monkeypatch):
    from contextlib import closing
    api, drive, _ = fixture
    mirror, _ = _start(api, drive, monkeypatch)
    mirror.delivery.box._remember_pair("import-file-id")
    assert api.phone().transfers("")["pairedAt"]
    api.stop_phone()
    with closing(phone_sync.Phone(api)) as again:
        for state in (again.transfers(""), again.command({"action": "status"}, "")):
            assert state["driveBound"] and state["paired"]
            assert not state["phoneOnline"] and not state["pairedAt"]
        again.command({"action": "syncStop"}, "")
        fresh = again.command({"action": "driveStart"}, "")
        assert fresh["driveBound"] and not fresh["paired"] and not fresh["pairedAt"]


@pytest.mark.parametrize("error,bound", [
    (cloud.CloudError("offline"), True),
    (cloud.CloudError('Google 400: {"error":"invalid_grant"}'), False),
    (cloud.NoDrive("scope"), False),
])
def test_bound_tracks_grants_independently_of_network_failure(fixture, monkeypatch, error, bound):
    api, drive, _ = fixture
    mirror, _ = _start(api, drive, monkeypatch)
    def fail(*args):
        raise error
    monkeypatch.setattr(cloud, "drive_token", fail)
    with pytest.raises(cloud.CloudError):
        mirror.delivery.box.get_token()
    for state in (api.phone().transfers(""), api.phone().command({"action": "status"}, "")):
        assert state["driveBound"] is bound
    (api.data_dir / cloud.REFRESH_FILE).unlink()
    assert not api.phone().transfers("")["driveBound"]


def test_corrupt_saved_drive_state_cannot_create_a_partial_session(fixture, monkeypatch):
    from contextlib import closing
    api, drive, _ = fixture
    mirror, _ = _start(api, drive, monkeypatch)
    saved = json.loads(crypto._unprotect(mirror.config.read_bytes()))
    api.stop_phone()
    del saved["synced"]
    mirror.config.write_bytes(crypto._protect(json.dumps(saved).encode()))
    with closing(phone_sync.Phone(api)) as again:
        assert not again.mirror.current and not again.mirror.worker
        assert not again.transfers("")["active"]
        assert "snapshotQR" not in again.command({"action": "syncQR"}, "")
        assert again.command({"action": "driveStart"}, "")["syncing"]


def test_auto_refresh_retry_and_quiet_resume(fixture, monkeypatch):
    from contextlib import closing
    import threading
    import time
    api, drive, _ = fixture
    monkeypatch.setattr(phone_sync, "RESUME_DELAY", .03)
    monkeypatch.setattr(phone_sync, "RETRY_DELAY", .03)
    monkeypatch.setattr(phone_sync, "INTERVAL", .1)
    monkeypatch.setattr(phone_sync.busy, "busy", lambda: "game")
    mirror, target = _start(api, drive, monkeypatch)
    first = mirror.synced
    api.stop_phone()
    _add(api, "resumed")
    entered, resume = threading.Event(), threading.Event()
    real = phone_sync.collect
    attempts = []

    def failing_first(reader, active):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("offline")
        entered.set()
        assert resume.wait(4)
        return real(reader, active)

    monkeypatch.setattr(phone_sync, "collect", failing_first)
    with closing(phone_sync.Phone(api)) as again:
        assert not entered.wait(.1) and not attempts
        assert again.send_target("drive", "")[1]()
        monkeypatch.setattr(phone_sync.busy, "busy", lambda: "")
        try:
            assert entered.wait(4)
            state = again.transfers("")
            assert state["syncError"] == "unavailable" and state["syncBusy"] and state["synced"] == first
        finally:
            resume.set()
        deadline = time.monotonic() + 3
        while again.mirror.synced == first or again.mirror.writing.locked():
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert not again.transfers("")["syncError"]
        assert _read(target, again.mirror.current)["items"][0]["text"].endswith("resumed")


def test_cancelling_pending_google_access_prevents_late_publication(fixture, monkeypatch):
    import threading
    api, drive, _ = fixture
    prepare_drive(api, drive, monkeypatch)
    phone = api.phone()
    checking, release = threading.Event(), threading.Event()

    def paused(*_):
        checking.set()
        assert release.wait(4)
        return True

    monkeypatch.setattr(cloud, "has_drive", paused)
    worker = threading.Thread(target=phone.command, args=({"action": "driveStart"}, ""))
    worker.start()
    try:
        assert checking.wait(3)
        phone.command({"action": "syncStop"}, "")
    finally:
        release.set()
        worker.join(4)
    assert not worker.is_alive() and not phone.mirror.current and not phone.mirror.config.exists()
    assert not list(api.data_dir.rglob(phone_sync.FILE))
