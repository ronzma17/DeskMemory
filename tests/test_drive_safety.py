"""Storage, cancellation and deletion tests run against an in-memory Drive."""
import io
import json
import threading
import time

import pytest

from deskmemory import cloud, drive
from deskmemory.privacy import load_settings, save_settings
from test_forget import api_of
from test_web import data  # noqa: F401


@pytest.fixture
def desktop(data, monkeypatch):
    root, _ = data
    s = load_settings(root)
    s.cloud_mode = "convenient"
    save_settings(root, s)
    api = api_of(root)
    monkeypatch.setattr(cloud, "drive_token", lambda *a: "fake")
    monkeypatch.setattr(drive, "free_bytes", lambda t: 15_000_000_000)
    monkeypatch.setattr(drive, "list_backups", lambda t: [])
    monkeypatch.setattr(drive, "upload", lambda *a, **kw: pytest.fail("unexpected upload"))
    monkeypatch.setattr(drive, "delete", lambda *a: pytest.fail("unexpected deletion"))
    monkeypatch.setattr(api, "_relay_post", lambda *a, **kw: {})
    yield api
    api.store.close()


def test_first_status_and_upload_share_one_device_id(desktop, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import secrets

    store = desktop.store
    store.set_meta(cloud.DEVICE_ID, "")
    ready = threading.Barrier(2)
    token_hex = secrets.token_hex

    def new_id(n):
        # Give both callers a chance to see the missing ID before the first write.
        time.sleep(.025)
        return token_hex(n)

    monkeypatch.setattr(secrets, "token_hex", new_id)

    def uploader():
        ready.wait(timeout=3)
        return cloud.device(store)[0]

    with ThreadPoolExecutor(max_workers=1) as worker:
        upload = worker.submit(uploader)
        ready.wait(timeout=3)
        status = desktop.cloud_status()
        assert status["device"] == upload.result(timeout=3) == store.get_meta(cloud.DEVICE_ID)


def test_drive_quota_uses_total_usage_and_handles_unlimited(monkeypatch):
    quota = {"usage": "14900000000", "usageInDrive": "1", "limit": "15000000000"}

    def read(method, url, token, **kw):
        assert method == "GET" and "/about?fields=storageQuota" in url
        return io.BytesIO(json.dumps({"storageQuota": quota}).encode())

    monkeypatch.setattr(drive, "_call", read)
    assert drive.free_bytes("t") == 100_000_000
    quota["limit"] = "123"
    assert drive.free_bytes("t") == 0
    del quota["limit"]
    assert drive.free_bytes("t") is None
    del quota["usage"]
    with pytest.raises(drive.DriveError):
        drive.free_bytes("t")


def test_preview_and_execution_both_protect_storage(desktop, monkeypatch):
    assert desktop.cloud_now({"full": True, "bg": True}) == {"error": "confirmation_required"}
    assert desktop.cloud_now({"full": True, "confirmed": 1}) == {"error": "confirmation_required"}
    assert desktop.cloud_space()["estimate"] > 0
    for available, why in [(500_000_000, "drive_low"), (0, "drive_full")]:
        monkeypatch.setattr(drive, "free_bytes", lambda t: available)
        assert desktop.cloud_space()["free"] == available
        assert desktop.cloud_now()["error"] == why
        assert not desktop.store.get_meta(cloud.PENDING)
        assert not list(desktop.data_dir.glob("cloud-upload-*.tmp"))
    assert {n["kind"] for n in desktop.notices()["items"]} >= {"drivefull", "drivelow"}


def test_full_upload_can_cancel_mid_piece_without_resuming(desktop, monkeypatch):
    started, go = threading.Event(), threading.Event()

    def transfer(method, url, token, data=None, headers=None, **kw):
        if method == "POST":
            assert json.loads(data)["appProperties"]["full"] == "1"
            response = io.BytesIO()
            response.headers = {"Location": "https://example.invalid/upload"}
            return response
        assert method == "PUT" and data.read(8)
        started.set()
        assert go.wait(5)
        data.read(8)
        pytest.fail("next write was not canceled")

    monkeypatch.setattr(drive, "_call", transfer)
    monkeypatch.setattr(drive, "upload", REAL_UPLOAD)
    st = desktop.cloud_now({"full": True, "confirmed": True})
    try:
        assert st["busy"] and st["full_upload"] and started.wait(5)
        assert "error" in desktop.cloud_cancel({"job": st["job"] - 1})
        assert desktop.cloud_cancel({"job": st["job"]})["canceling"]
        assert desktop.cloud_status()["canceling"]
    finally:
        go.set()
    for _ in range(200):
        if not desktop.cloud_status()["busy"]:
            break
        time.sleep(.01)
    assert desktop.cloud_status()["error"] == "stopped"
    assert not desktop.store.get_meta(cloud.PENDING)
    assert not desktop.store.get_meta(cloud.LAST_CLOUD)
    assert not list(desktop.data_dir.glob("cloud-upload-*.tmp"))
    assert desktop._settings().cloud_mode == "convenient"
    assert desktop.cloud_cancel({"job": st["job"]})["error"] == "finished"


REAL_UPLOAD = drive.upload


def test_only_confirmed_older_copies_in_review_can_be_deleted(desktop, monkeypatch):
    def copy(n):
        return {"id": str(n), "name": f"screenmemory-backup-acct-2026-11-20_12345{n}-aabbcc.smbak",
                "appProperties": {"stream": "account"}, "size": "1024"}

    files = [copy(2), copy(1), {**copy(3), "name": "other.smbak"}, {**copy(4), "appProperties": {}}]
    deleted = []
    monkeypatch.setattr(drive, "list_backups", lambda t: list(files))
    monkeypatch.setattr(drive, "delete", lambda t, fid: deleted.append(fid))
    plan = desktop.cloud_space(True)["cleanup"]
    assert plan["count"] == 1 and plan["bytes"] == 1024
    assert desktop.cloud_cleanup(plan)["error"] == "confirmation_required"
    files.insert(0, copy(5))
    assert desktop.cloud_cleanup({**plan, "confirmed": True})["error"] == "changed"
    assert not deleted
    plan = desktop.cloud_space(True)["cleanup"]
    result = desktop.cloud_cleanup({"confirmed": True, "version": plan["version"], "id": "5"})
    assert result == {"removed": 2, "bytes": 2048} and deleted == ["2", "1"]
    assert desktop.store.conn.execute("SELECT count(*) FROM captures").fetchone()[0] == 3
