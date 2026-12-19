"""Exercise the desktop phone settings and transfer workers with zero credentials."""
import io
import threading
from pathlib import Path

import pytest

from deskmemory import cloud, phone_delivery, phone_drive, phone_sync
from test_phone_send import _post, _query
from test_phone_sync import fixture as profile, _read, _add


@pytest.fixture
def linked(profile, monkeypatch):
    api, folder, clips = profile
    root = Path(api.data_dir)
    home = folder / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(cloud, "has_drive", lambda *_: True)
    monkeypatch.setattr(phone_sync, "_qr", lambda key, channel=None: channel or "folder")
    monkeypatch.setattr(phone_delivery, "POLL_SECONDS", .1)
    (root / cloud.REFRESH_FILE).write_bytes(b"test grant")
    history = []
    arrived = threading.Event()
    sent = threading.Event()

    class Box:
        def __init__(self, root, channel, key, inbox, get_token):
            self.key = key
            self.channel = channel
            self.inbox = inbox

        def publish(self, source, active):
            assert active()
            history.append(_read(source, self.key))

        def send(self, path, name, active):
            assert active()
            history.append((name, path.read_bytes()))
            sent.set()

        def receive(self, active):
            if active():
                arrived.set()
            return 0

    monkeypatch.setattr(phone_drive, "DriveBox", Box)
    _add(api, "Meeting")
    return api, history, sent, arrived


def start(api):
    data = api.phone().command({"action": "driveStart"}, "")
    assert not data.get("error"), data.get("error")
    assert data["nativeDrive"] and data["syncing"] and data["driveReady"]
    assert data["state"] == "off" and data["parent"] == ""
    assert data["snapshotQR"] == api.phone().mirror.delivery.channel
    assert len(data["snapshotQR"]) == 32
    assert Path(data["snapshotFolder"]) == Path.home() / "DeskMemory Drop" / "From iPhone"
    return data


def test_automatic_delivery_wakes_on_drop_without_tailscale(linked):
    api, history, sent, arrived = linked
    first = start(api)
    assert arrived.wait(2)
    assert "Meeting" in history[0]["items"][0]["text"]
    assert api.phone().open_folder("phoneSync") == Path(first["snapshotFolder"])
    assert _post(api, _query("doc.txt", "folder"), io.BytesIO(b"x"), 1)[0] == 409
    assert _post(api, _query("doc.txt", "drive"), io.BytesIO(b"hello"), 5)[0] == 200
    assert sent.wait(3)
    assert history[1] == ("doc.txt", b"hello")
    assert api.phone().command({"action": "syncQR"}, "")["snapshotQR"] == first["snapshotQR"]
    api.stop_phone()
    restarted = phone_sync.Phone(api)
    try:
        state = restarted.command({"action":"status"}, "")
        assert state["nativeDrive"] and not state["driveError"]
        assert restarted.mirror.delivery.channel == first["snapshotQR"]
        _add(api, "Updated")
        restarted.command({"action": "syncNow"}, "")
        assert any("Updated" in item["text"] for item in history[-1]["items"])
        target, allowed = restarted.send_target("drive", "")
        assert target.is_dir() and allowed()
        assert not restarted.command({"action":"syncStop"}, "")["syncing"]
        assert not allowed()
        assert not restarted.mirror.config.exists()
        with pytest.raises(ValueError):
            restarted.send_target("drive", "")
    finally:
        restarted.close()


def test_wrong_account_does_not_retry_or_accept_drops(linked):
    api, _, _, _ = linked
    start(api)
    _, allowed = api.phone().send_target("drive", "")
    (Path(api.data_dir) / cloud.REFRESH_FILE).write_bytes(b"replaced grant")
    assert not allowed()
    assert api.phone().command({"action":"status"}, "")["driveError"]
    with pytest.raises(PermissionError):
        api.phone().send_target("drive", "")


def test_no_drive_permission_or_failed_initial_publish(linked, monkeypatch):
    api, history, *_ = linked
    monkeypatch.setattr(cloud, "has_drive", lambda *_: False)
    assert api.phone().command({"action":"driveStart"}, "")["error"] == "drive_auth"
    assert not history
    monkeypatch.setattr(cloud, "has_drive", lambda *_: True)

    def offline(*_):
        raise OSError("unreachable")

    monkeypatch.setattr(phone_drive.DriveBox, "publish", offline)
    result = api.phone().command({"action":"driveStart"}, "")
    assert result["error"] == "unavailable" and not result["syncing"] and "snapshotQR" not in result
    assert not api.phone().mirror.config.exists()


def test_failed_send_retries_after_restart_but_unlink_keeps_received_files(linked, monkeypatch):
    api, history, sent, arrived = linked
    failed = threading.Event()
    start(api)
    box = api.phone().mirror.delivery.box

    def fail(*_):
        failed.set()
        raise OSError("unreachable")

    monkeypatch.setattr(box, "send", fail)
    assert _post(api, _query("queue.txt", "drive"), io.BytesIO(b"hello"), 5)[0] == 200
    assert failed.wait(3)
    assert api.phone().mirror.status()["drivePending"] == 1
    api.stop_phone()
    restarted = phone_sync.Phone(api)
    try:
        assert sent.wait(3) and history[-1] == ("queue.txt", b"hello")
        delivery = restarted.mirror.delivery
        delivery.stop()
        original = delivery.inbox / "keep.txt"
        original.write_bytes(b"inbox")
        staging = delivery.outgoing / "discard.txt"
        staging.write_bytes(b"temp")
        restarted.mirror.suspend(forget=True)
        assert not staging.exists()
        assert original.read_bytes() == b"inbox"
    finally:
        restarted.close()
