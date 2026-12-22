"""Desktop consent, delivery fallback and confirmed backup vs. retention."""
import io
import json
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from deskmemory import cloud, diagnostics as diag, drive, login, packs
from deskmemory.privacy import Settings
from deskmemory.store import Store
from deskmemory.web import Api
from test_cloud import fake_cloud  # noqa: F401


@pytest.fixture
def reports(monkeypatch, tmp_path):
    received = []
    monkeypatch.setattr(diag, "_post", lambda event: received.append(event) or True)
    diag.configure(tmp_path, True)
    return received


@pytest.mark.parametrize(("elapsed", "age"), [(None, "never"), (10, "lt24h"), (86400, "d1_7"),
                                              (8 * 86400, "gt7d"), (-180, "unknown")])
def test_drive_age_and_consent(tmp_path, reports, elapsed, age):
    secret = "invoice.pdf private@example.com?token=secret"
    err = drive.DriveError(secret, 503, stage="upload")
    store = SimpleNamespace(lock=threading.Lock(), get_meta=lambda key:
                            time.time() - elapsed if key == cloud.LAST_DB and elapsed is not None else None)
    api = SimpleNamespace(data_dir=tmp_path, store=store)
    assert Api._cloud_why(api, err) == "failed"
    diag.flush(tmp_path)
    assert len(reports) == 1 and reports[0]["code"] == f"drive.upload.server.503.failed.{age}"
    assert set(reports[0]) == {"module", "code", "site", "version", "os", "count"}
    assert not any(v in json.dumps(reports) for v in secret.split())
    assert not diag.record(tmp_path, "capture", code=reports[0]["code"])
    assert not diag.record(tmp_path, "backup", drive.DriveError(secret, stage=secret))
    diag.configure(tmp_path, False)
    assert not diag.record(tmp_path, "backup", err, store=store)
    diag.configure(tmp_path, True)
    diag.flush(tmp_path)
    assert len(reports) == 1


def test_drive_retry_scoped_to_operation(tmp_path, reports, monkeypatch):
    responses = iter([drive.DriveError("x", 429), {"storageQuota": {"limit": "320", "usage": "120"}}])

    def fetch(*args, **kwargs):
        result = next(responses)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(drive, "_get_json", fetch)
    monkeypatch.setattr(drive.time, "sleep", lambda _: None)
    with diag.observe_drive(tmp_path, None):
        assert drive.free_bytes("token") == 200
    diag.flush(tmp_path)
    assert [r["code"] for r in reports] == ["drive.quota.rate.429.recovered.unknown"]


def test_old_relay_does_not_block_or_count_recoveries_as_failures(tmp_path, reports, monkeypatch):
    def send(event):
        if event["code"].startswith("drive."):
            raise HTTPError("", 400, "old relay", {}, io.BytesIO())
        reports.append(event)
        return True

    monkeypatch.setattr(diag, "_post", send)
    err = drive.DriveError("internal", 503, stage="list")
    assert diag.record(tmp_path, "backup", err)
    assert diag.record(tmp_path, "backup", err, recovered=True)
    assert diag.record(tmp_path, "app", code="fatal")
    diag.flush(tmp_path)
    diag.flush(tmp_path)
    assert [r["code"] for r in reports] == ["runtime", "fatal"]


def test_cleanup_failure_preserves_snapshot_and_packs(tmp_path, fake_cloud, monkeypatch, reports):
    files, _ = fake_cloud
    path = tmp_path / "screenmemory.db"
    store = Store(path)
    try:
        now = time.time()
        for i in (2, 1):
            cloud.cloud_backup(store, tmp_path, path, Settings(), now=now - i * 86400)

        def denied(*args):
            raise drive.DriveError("private", 403, stage="cleanup")

        monkeypatch.setattr(drive, "delete", denied)
        monkeypatch.setattr(packs, "forget_retired", lambda *a: pytest.fail("retired packs are still needed"))
        result = cloud.cloud_backup(store, tmp_path, path, Settings(), now=now)
        assert result["removed"] == 0 and result["name"] in files and len(files) == 3
        assert store.get_meta(cloud.LAST_DB) == store.get_meta(cloud.LAST_CLOUD) == str(now)
        assert store.get_meta(cloud.ACCT_SYNCED) == result["name"]
        assert not store.get_meta(cloud.PENDING) and not store.get_meta(cloud.RETRY_AT)
        diag.flush(tmp_path)
        assert [e["code"] for e in reports] == ["drive.cleanup.permission.403.failed.lt24h"]
    finally:
        store.close()


@pytest.mark.parametrize(("status", "offline", "ui", "reason"), [
    (400, False, "signin", "auth"), (0, True, "offline", "network"), (502, False, "failed", "server")])
def test_refresh_does_not_leak_oauth_response(tmp_path, monkeypatch, reports, status, offline, ui, reason):
    monkeypatch.setattr(cloud, "load_google", lambda *_: "token")

    def fail(*a):
        raise login.LoginError("private", status=status, offline=offline)

    monkeypatch.setattr(login, "refresh_access", fail)
    with pytest.raises(cloud.CloudError) as result:
        cloud.drive_token(tmp_path, SimpleNamespace(google_client_id="a", google_client_secret="b"))
    assert "private" not in str(result.value)
    assert Api._cloud_why(SimpleNamespace(data_dir=tmp_path), result.value) == ui
    diag.flush(tmp_path)
    assert [r["code"] for r in reports] == [f"drive.other.{reason}.{status}.failed.unknown"]
