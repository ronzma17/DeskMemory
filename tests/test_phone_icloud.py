"""Upgrade from retired iCloud and folder configurations without accessing old files."""
from contextlib import closing
import hashlib
import json
from pathlib import Path

import pytest

from deskmemory import cloud, crypto, phone_drive, phone_sync as sync
from test_phone_sync import fixture as profile, prepare_drive


def _legacy(api, path, kind):
    old = dict(owner=hashlib.sha256((api.data_dir / crypto.KEY_FILE).read_bytes()).hexdigest(),
               key=(b"old!" * 8).hex(), parent=str(path), synced=123)
    if kind != "folder":
        old.update(iCloudChannel="a" * 32, binding="b" * 64)
        if kind == "ambiguous":
            old.update(channel="c" * 32)
    config = api.data_dir / sync.CONFIG
    config.write_bytes(crypto._protect(json.dumps(old).encode()))
    return config


@pytest.mark.parametrize("kind", ["folder", "icloud", "ambiguous"])
def test_retired_pairing_is_inert_and_requires_explicit_drive_opt_in(profile, monkeypatch, kind):
    api, home, _ = profile
    legacy = home / "prior-user-documents"
    legacy.mkdir()
    old_copy = legacy / sync.FILE
    old_copy.write_bytes(b"previous export")
    config = _legacy(api, legacy, kind)
    before = config.read_bytes()
    prepare_drive(api, home, monkeypatch)
    real_stat = Path.stat

    def no_legacy_stat(self, *args, **kwargs):
        if self == legacy or legacy in self.parents:
            pytest.fail("Tried to follow a saved provider path")
        return real_stat(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "stat", no_legacy_stat)
        phone = api.phone()
        status = phone.command({"action": "status"}, "")
        assert status["driveReady"] and status["reconnectDrive"]
        assert not status["syncing"] and not status["nativeDrive"] and not status["phoneOnline"]
        assert "iCloudSupported" not in status and "nativeICloud" not in status
        assert not status["snapshotFolder"] and str(legacy) not in json.dumps(status)
        assert not phone.mirror.worker and not phone.mirror.current
        assert not (api.data_dir / "phone-drive").exists()
        for action in ("icloudStart", "export"):
            assert phone.command({"action": action, "parent": str(legacy)}, "") == {"error": "unsupported"}
        for mode in ("folder", "icloud", "live", "drive"):
            with pytest.raises(ValueError):
                phone.send_target(mode, "")
            with pytest.raises(PermissionError):
                phone.received_folder(mode, "")
        assert "snapshotQR" not in phone.command({"action": "syncQR"}, "")
        phone.command({"action": "syncNow"}, "")
        assert not phone.transfers("")["active"]
        assert config.read_bytes() == before

        def offline(*_):
            raise OSError("could not upload")

        with monkeypatch.context() as paused:
            paused.setattr(phone_drive.DriveBox, "publish", offline)
            failed = phone.command({"action": "driveStart"}, "")
            assert failed["error"] and not failed["syncing"] and failed["reconnectDrive"]
            assert config.read_bytes() == before

        ready = phone.command({"action": "driveStart", "parent": str(legacy)}, "")
        assert ready["nativeDrive"] and ready["syncing"] and not ready["reconnectDrive"]
        saved = json.loads(crypto._unprotect(config.read_bytes()))
        assert saved["channel"] == phone.mirror.delivery.channel
        assert saved["key"] != (b"old!" * 8).hex()
        assert "iCloudChannel" not in saved and not saved["parent"]
        assert str(legacy) not in json.dumps(saved)
        api.stop_phone()
        with closing(sync.Phone(api)) as reopened:
            assert reopened.mirror.delivery.channel == saved["channel"]
            assert not reopened.mirror.reconnect_drive
    assert old_copy.read_bytes() == b"previous export"
    assert list(legacy.iterdir()) == [old_copy]


def test_discarding_legacy_configuration_keeps_existing_user_files(profile):
    api, home, _ = profile
    config = _legacy(api, home, "folder")
    original = home / "original.bin"
    original.write_bytes(b"keep me")
    status = api.phone().command({"action": "syncStop"}, "")
    assert not status["reconnectDrive"] and not config.exists()
    assert original.read_bytes() == b"keep me"


def test_discarded_pairing_not_resumed_from_other_account(profile, monkeypatch):
    api, home, _ = profile
    _legacy(api, home, "icloud")
    monkeypatch.setattr(sync.Mirror, "_owner", lambda self: "new-owner")
    assert not api.phone().mirror.reconnect_drive
    assert not api.phone().mirror.delivery


def test_fresh_account_never_starts_folder_sync_when_drive_is_missing(profile, monkeypatch):
    api, home, _ = profile
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    folder = home / "iCloudDrive"
    folder.mkdir()
    assert not (api.data_dir / cloud.REFRESH_FILE).exists()
    data = api.phone().command({"action": "driveStart", "parent": str(folder)}, "")
    assert data["error"] == "drive_auth" and not data["syncing"] and not data["snapshotFolder"]
    assert not list(folder.iterdir())
