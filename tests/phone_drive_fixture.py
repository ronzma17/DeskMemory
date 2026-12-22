"""Synthetic Drive API for local desktop integration tests, no browser required."""
from pathlib import Path
import time

from deskmemory import cloud, phone_delivery, phone_drive
import test_phone_drive as drive_fixture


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
