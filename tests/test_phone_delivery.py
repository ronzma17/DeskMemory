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
    monkeypatch.setattr(phone_sync, "_qr", lambda key, channel: channel)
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
    assert data["parent"] == ""
    assert data["snapshotQR"] == api.phone().mirror.delivery.channel
    assert len(data["snapshotQR"]) == 32
    assert Path(data["snapshotFolder"]) == Path.home() / "DeskMemory Drop" / "From iPhone"
    return data


def test_automatic_drive_delivery_wakes_on_drop(linked):
    api, history, sent, arrived = linked
    first = start(api)
    assert arrived.wait(2)
    assert "Meeting" in history[0]["items"][0]["text"]
    assert api.phone().open_folder("phoneSync") == Path(first["snapshotFolder"])
    assert _post(api, _query("doc.txt", "folder"), io.BytesIO(b"x"), 1)[0] == 400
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


@pytest.fixture
def panel(tmp_path, monkeypatch):
    """An unlocked pairing with no background network unless the test starts it."""
    root = tmp_path / "profile"
    root.mkdir()
    (root / cloud.REFRESH_FILE).write_bytes(b"synthetic grant")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    link = phone_delivery.Delivery(root, "b" * 32, bytes(range(32)), phone_delivery.binding(root), lambda: None)
    try:
        yield link
    finally:
        link.stop()


def test_focus_accelerates_idle_wait_has_expiry_and_does_not_spin(panel, monkeypatch):
    from types import SimpleNamespace
    now = [100.]
    waits = []
    monkeypatch.setattr(phone_delivery, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            now[0] += .25
            panel.focus()  # panel opened during the initial slow wait
            return True
        return False

    monkeypatch.setattr(panel._inbox_wake, "wait", wait)
    panel._wait_receive()
    assert waits == [6, .75]
    for _ in range(20):
        panel.focus()
    panel._wait_receive()
    assert waits[-1] == 1
    panel._wait_receive(now[0] - .25)
    assert waits[-1] == .75  # Network time is part of the one-second interval.
    now[0] += 5
    panel._wait_receive()
    assert waits[-1] == 6
    panel._allowed = lambda: False
    panel.focus()
    panel._wait_receive()
    assert waits[-1] == 6


def test_worker_start_and_repeated_focus_do_not_overlap_or_bypass_backoff(panel, monkeypatch):
    import time
    monkeypatch.setattr(phone_delivery, "POLL_SECONDS", .15)
    monkeypatch.setattr(phone_delivery, "FOCUS_POLL", .01)
    first, release, retried = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def check(active):
        calls.append(time.monotonic())
        if len(calls) == 1:
            first.set()
            release.wait(3)
            raise OSError("offline")
        retried.set()
        return 0

    panel.box.receive = check
    panel.start(lambda: True)
    assert first.wait(3)
    try:
        panel.start(lambda: True)
        for _ in range(20):
            panel.focus()
            assert panel.transfers() == {"transfers": []}
        assert calls and len(calls) == 1
        before = time.monotonic()
    finally:
        release.set()
    assert retried.wait(3)
    assert calls[1] - before >= .12
    panel.stop()


def test_progress_private_bounded_active_survive_and_expire(panel, monkeypatch):
    from types import SimpleNamespace
    now = [1700000000.]
    monkeypatch.setattr(phone_delivery, "time", SimpleNamespace(time=lambda: now[0]))
    panel._progress("receive", "private-label", "long.txt", .5, "active")
    for i in range(20):
        now[0] += 1
        panel._progress("send", str(i), f"{i}.txt", 1, "done")
    rows = panel.transfers()["transfers"]
    assert len(rows) == 13 and rows[0]["name"] == "19.txt"
    assert len({r["id"] for r in rows}) == 13
    assert rows[-1]["name"] == "long.txt" and rows[-1]["state"] == "active"
    assert panel.channel not in str(rows) and "private-label" not in str(rows)
    rows[-1]["name"] = "mutated"
    now[0] += 60
    assert [r["name"] for r in panel.transfers()["transfers"]] == ["long.txt"]
    panel._progress("receive", "private-label", "long.txt", 0, "failed")
    assert panel.transfers()["transfers"][0]["progress"] == .5
    now[0] += 60
    assert panel.transfers() == {"transfers": []}


def test_no_stale_notifications_after_disconnect_or_replacement(panel):
    names = []
    panel.notify = names.append
    panel._progress("receive", "a", "locked.txt", .5, "active")
    (panel.root / cloud.REFRESH_FILE).write_bytes(b"new account")
    panel._progress("receive", "a", "locked.txt", 1, "done")
    assert panel.transfers() == {"transfers": []} and not names
    panel.stop()
    panel._progress("receive", "b", "late.txt", 1, "done")
    assert not panel._events and not names


@pytest.mark.parametrize("status,detail,reason", [
    (403, "storageQuotaExceeded", "storage"),
    (403, "userRateLimitExceeded", "rate"),
    (403, "insufficientFilePermissions", "denied"),
    (429, "", "rate"),
    (503, "", "service"),
    (0, "", "network"),
])
def test_send_stage_and_safe_error_then_recovery(panel, monkeypatch, status, detail, reason):
    import json
    from email.parser import BytesParser
    from types import SimpleNamespace
    from urllib.error import HTTPError
    from deskmemory import drive
    from test_phone_drive import Reply

    monkeypatch.setattr(cloud, "drive_token", lambda *_: "test-only")
    target = panel.outgoing / "roundtrip.png"
    target.write_bytes(b"a" * 65126)
    stages = []
    timeouts = []
    failed = True

    def request(req, timeout):
        event, = panel.transfers()["transfers"]
        stages.append(event["stage"])
        timeouts.append(timeout)
        assert event["state"] == "active" and event["progress"] == 0
        assert "reason" not in event
        if req.get_method() == "GET":
            return Reply({"files": []})
        assert req.get_method() == "POST" and "uploadType=multipart" in req.full_url
        if failed:
            if not status:
                raise TimeoutError("private hostname")
            body = {"error": {"errors": [{"reason": detail}], "message": "private diagnostic"}}
            raise HTTPError(req.full_url, status, "private response", {}, io.BytesIO(json.dumps(body).encode()))
        header = ("Content-Type: " + req.get_header("Content-type") + "\r\n\r\n").encode()
        meta, media = BytesParser().parsebytes(header + req.data).get_payload()
        label = json.loads(meta.get_payload(decode=True))["name"]
        return Reply({"name": label, "id": "file", "size": str(len(media.get_payload(decode=True)))})

    monkeypatch.setattr(phone_drive.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=request))
    with pytest.raises(drive.DriveError):
        panel.drain(panel.bound)
    event, = panel.transfers()["transfers"]
    assert event["state"] == "failed" and event["reason"] == reason
    assert "private" not in str(event) and "stage" not in event
    assert target.exists() and panel.status()["drivePending"] == 1
    failed = False
    panel.drain(panel.bound)
    assert stages == ["checking", "uploading"] * 2 and timeouts == [15] * 4
    done, = panel.transfers()["transfers"]
    assert done["id"] == event["id"] and done["state"] == "done"
    assert "reason" not in done and "stage" not in done
    assert not target.exists() and panel.status()["drivePending"] == 0
