"""Native iCloud pairing against isolated OS and account doubles."""
import base64
from contextlib import closing
import io
import json
from pathlib import Path
import re
import sys
import threading
import time

import pytest

from deskmemory import phone_icloud as ic, phone_sync as sync
from deskmemory.phone_drop import FROM_PHONE, TO_PHONE
from test_phone_send import _post, _query
from test_phone_sync import fixture as profile, _read, _add


@pytest.fixture
def account(profile, monkeypatch):
    api, root, _ = profile
    container = root / "private-container"
    container.mkdir()
    home = root / "home"
    home.mkdir()
    state = dict(token=b"Account-A", path=container)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(ic, "supported", lambda: True)
    monkeypatch.setattr(ic, "_identity", lambda: state["token"])
    monkeypatch.setattr(ic, "_resolve", lambda: (state["path"], state["token"]))
    monkeypatch.setattr(sync.busy, "busy", lambda: "")
    _add(api, "cloud test")
    return api, state


def _wait(done):
    deadline = time.monotonic() + 4
    while not done():
        assert time.monotonic() < deadline
        time.sleep(.01)


def _pair(api):
    info = api.phone().command({"action": "icloudStart"}, "")
    assert "error" not in info, info.get("error")
    assert info["nativeICloud"] and info["iCloudSupported"] and not info["nativeDrive"]
    assert info["syncing"] and not info["syncBusy"] and not info["syncError"]
    return info


def test_pair_to_container_no_picker_or_path_in_qr(account, monkeypatch):
    import qrcode
    actual = qrcode.make
    qr = []

    def capture(data):
        qr.append(data)
        return actual(data)

    monkeypatch.setattr(qrcode, "make", capture)
    api, state = account
    phone = api.phone()
    status = phone.command({"action": "status"}, "")
    assert status["iCloudSupported"] and not status["syncing"]
    assert not list(state["path"].iterdir())
    info = phone.command({"action": "icloudStart", "parent": "arbitrary/folder"}, "")
    assert info["syncing"] and not info["parent"]
    assert base64.b64decode(info["snapshotQR"]).startswith(b"\x89PNG")
    scheme, channel, key = qr[0].split(":")
    assert scheme == "dmicloud1" and re.fullmatch("[0-9a-f]{32}", channel)
    assert base64.b64decode(key, validate=True) == phone.mirror.current
    folder = state["path"] / "Channels" / channel / "DeskMemory Sync"
    assert phone.mirror.folder == folder
    snap = folder / sync.FILE
    assert _read(snap, phone.mirror.current)["items"][0]["text"].endswith("cloud test")
    assert not any(item in snap.read_bytes() for item in [b"cloud test", phone.mirror.current])
    assert not any(item in phone.mirror.config.read_bytes()[::-1]
                   for item in (state["token"], str(state["path"]).encode()))
    assert (folder / FROM_PHONE).is_dir()
    assert _post(api, _query("mac.pdf", "folder"), io.BytesIO(b"hello"), 5)[0] == 200
    assert (folder / TO_PHONE / "mac.pdf").read_bytes() == b"hello"
    assert info["snapshotFolder"] == str(phone.open_folder("phoneSyncReceived"))
    assert phone.open_folder("phoneSync") == Path.home() / "DeskMemory Drop" / FROM_PHONE
    assert phone.command({"action": "syncQR"}, "")["snapshotQR"] == info["snapshotQR"]
    assert qr[1] == qr[0]
    events = phone.transfers("")
    assert events["nativeICloud"] and not events["nativeDrive"]
    assert events["synced"] == info["synced"] and not events["syncBusy"]
    assert "snapshotQR" not in events and "snapshotQR" not in phone.command({"action": "status"}, "")
    assert phone.command({"action": "icloudStart"}, "")["error"] == "busy"
    assert not phone.command({"action": "syncStop"}, "")["syncing"]
    assert snap.exists() and not phone.mirror.config.exists()


def test_no_account_or_authority_has_no_fallback(account, monkeypatch):
    api, state = account
    phone = api.phone()
    state["token"] = None
    failed = phone.command({"action": "icloudStart", "parent": str(state["path"])}, "")
    assert failed["error"] == "icloud_unavailable" and not failed["syncing"]
    assert "snapshotQR" not in failed and not phone.mirror.config.exists()
    assert not list(state["path"].iterdir())
    monkeypatch.setattr(ic, "supported", lambda: False)
    state["token"] = b"restored"
    unavailable = phone.command({"action": "icloudStart"}, "")
    assert not unavailable["iCloudSupported"]
    assert unavailable["error"] == "icloud_unavailable" and not unavailable["syncing"]
    assert not list(state["path"].iterdir())


@pytest.mark.parametrize("token", [None, b"Account-B"])
def test_identity_change_blocks_traffic_qr_and_unattended_restart(account, token, monkeypatch):
    api, state = account
    info = _pair(api)
    phone = api.phone()
    folder, active = phone.send_target("folder", "")
    assert active()
    original = (folder.parent / sync.FILE).read_bytes()
    monkeypatch.setattr(sync, "RETRY_DELAY", .05)
    state["token"] = token
    assert not active()
    assert phone.transfers("")["syncError"] == "icloud_unavailable"
    assert not phone.mirror.arrivals.allowed()
    with pytest.raises(ic.Unavailable):
        phone.open_folder("phoneSync")
    with pytest.raises(PermissionError):
        phone.send_target("folder", "")
    for action in ("syncNow", "syncQR"):
        status = phone.command({"action": action}, "")
        assert status["error"] == "icloud_unavailable" and "snapshotQR" not in status
    assert (folder.parent / sync.FILE).read_bytes() == original
    api.stop_phone()
    _add(api, "New on disk")
    new_path = state["path"].parent / "new-container"
    new_path.mkdir()
    state["path"] = new_path
    with closing(sync.Phone(api)) as again:
        _wait(lambda: again.mirror.error == "icloud_unavailable")
        assert not list(new_path.iterdir())
        assert not again.mirror.arrivals
        state["token"] = b"Account-A"
        _wait(lambda: again.mirror.synced > info["synced"] and not again.mirror.writing.locked())
        assert again.mirror.icloud.channel == folder.parent.parent.name
        assert again.mirror.folder.is_relative_to(new_path)
        assert again.mirror.synced > info["synced"]
        assert any("New on disk" in row["text"] for row in
                   _read(again.mirror.folder / sync.FILE, again.mirror.current)["items"])
        assert not again.mirror.error


def test_change_while_exporting_does_not_commit_or_replace(account, monkeypatch):
    api, state = account
    _pair(api)
    phone = api.phone()
    target = phone.mirror.folder / sync.FILE
    before = target.read_bytes()
    previous = sync.seal

    def race(payload, key):
        status = phone.transfers("")
        assert status["syncBusy"]
        state["token"] = b"Account-B"
        return previous(payload, key)

    monkeypatch.setattr(sync, "seal", race)
    assert "error" in phone.command({"action": "syncNow"}, "")
    assert target.read_bytes() == before


def test_resolve_timeout_has_one_worker_and_late_result_is_ignored(account, monkeypatch):
    api, state = account
    started = threading.Event()
    release = threading.Event()
    worker = []

    def slow():
        worker.append(threading.current_thread())
        started.set()
        release.wait(4)
        return state["path"], state["token"]

    monkeypatch.setattr(ic, "_resolve", slow)
    monkeypatch.setattr(ic, "LOOKUP_TIMEOUT", .1)
    try:
        for _ in range(2):
            info = api.phone().command({"action": "icloudStart"}, "")
            assert info["error"] == "icloud_unavailable" and "snapshotQR" not in info
        assert started.wait(1)
        assert len(worker) == 1 and worker[0] is not threading.main_thread()
    finally:
        release.set()
        for thread in worker:
            thread.join(1)
    assert not api.phone().mirror.config.exists() and not list(state["path"].iterdir())


def test_cancel_while_resolving_does_not_publish(account, monkeypatch):
    api, state = account
    phone = api.phone()
    started = threading.Event()
    release = threading.Event()

    def slow():
        started.set()
        release.wait(4)
        return state["path"], state["token"]

    monkeypatch.setattr(ic, "_resolve", slow)
    worker = threading.Thread(target=phone.command, args=({"action": "icloudStart"}, ""))
    worker.start()
    try:
        assert started.wait(1)
        assert phone.command({"action": "status"}, "")["syncBusy"]
        phone.command({"action": "syncStop"}, "")
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive() and not phone.mirror.config.exists()
    assert not list(state["path"].rglob(sync.FILE))


def test_container_ancestors_must_not_be_links(account):
    api, state = account
    outside = state["path"].parent / "outside"
    outside.mkdir()
    try:
        (state["path"] / "Channels").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Link privilege unavailable")
    assert api.phone().command({"action": "icloudStart"}, "")["error"] == "icloud_unavailable"
    assert not list(outside.iterdir())


def test_native_channel_rejects_invalid_config(account):
    api, _ = account
    _pair(api)
    config = api.phone().mirror.config
    api.stop_phone()
    data = json.loads(config.read_bytes()[::-1])
    data["iCloudChannel"] = "../../host"
    config.write_bytes(json.dumps(data).encode()[::-1])
    with closing(sync.Phone(api)) as again:
        assert again.mirror.current is None
        assert again.mirror.error == "unavailable"


@pytest.mark.skipif(sys.platform != "darwin", reason="PyObjC bridge on Mac only")
def test_mac_system_bridge_uses_real_selectors_and_can_archive_a_local_token():
    from Foundation import NSFileManager, NSUUID
    fm = NSFileManager.defaultManager()
    assert callable(fm.URLForUbiquityContainerIdentifier_)
    assert callable(fm.ubiquityIdentityToken)
    token = NSUUID.UUID()
    assert ic._fingerprint(token) == ic._fingerprint(NSUUID.alloc().initWithUUIDString_(token.UUIDString()))


def test_missing_local_inbox_does_not_commit_a_partial_pairing(account):
    api, state = account
    collision = Path.home() / "DeskMemory Drop"
    collision.write_text("preexisting")
    phone = api.phone()
    status = phone.command({"action": "icloudStart"}, "")
    assert status.get("error") and "snapshotQR" not in status
    assert not status["syncing"] and not phone.mirror.config.exists()
    assert not list(state["path"].rglob(sync.FILE))
    assert collision.read_text() == "preexisting"
    collision.unlink()
    _pair(api)


def test_resuming_while_busy_reconnects_inbox_before_export(account, monkeypatch):
    api, _ = account
    info = _pair(api)
    api.stop_phone()
    _add(api, "Back from sleep")
    busy = ["game"]
    monkeypatch.setattr(sync.busy, "busy", lambda: busy[0])
    monkeypatch.setattr(sync, "RETRY_DELAY", .05)
    with closing(sync.Phone(api)) as again:
        _wait(lambda: again.mirror.arrivals is not None)
        assert again.mirror.synced == info["synced"]
        _, allowed = again.send_target("folder", "")
        assert allowed()
        busy[0] = ""
        _wait(lambda: again.mirror.synced > info["synced"])


def test_no_manual_refresh_needed_and_automatic_retry_recovers(account, monkeypatch):
    api, _ = account
    monkeypatch.setattr(sync, "INTERVAL", .05)
    monkeypatch.setattr(sync, "RETRY_DELAY", .05)
    info = _pair(api)
    real = sync.collect
    release = threading.Event()
    began = threading.Event()
    attempt = []

    def once_unavailable(reader, active):
        if not attempt:
            attempt.append(True)
            raise OSError
        began.set()
        assert release.wait(3)
        return real(reader, active)

    monkeypatch.setattr(sync, "collect", once_unavailable)
    _add(api, "Without refresh")
    phone = api.phone()
    try:
        assert began.wait(3)
        status = phone.transfers("")
        assert status["syncError"] == "unavailable" and status["syncBusy"]
        assert status["synced"] == info["synced"]
    finally:
        release.set()
    _wait(lambda: phone.mirror.synced > info["synced"] and not phone.mirror.writing.locked())
    received = _read(phone.mirror.folder / sync.FILE, phone.mirror.current)
    assert any("Without refresh" in r["text"] for r in received["items"])
    assert not phone.transfers("")["syncError"]
