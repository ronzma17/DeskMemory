"""End-to-end snapshots on fresh SQLCipher profiles only, never a real cloud account."""
import base64
import io
import json
import zlib
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from deskmemory import clipboard, crypto, jobs, phone_sync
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
    monkeypatch.setattr(phone_sync, "_folder_default", lambda: "")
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


def _start(api, drive):
    state = api.phone().command({"action": "export", "parent": str(drive)}, "")
    assert state["syncing"] and state["state"] == "off" and "error" not in state, state.keys()
    assert base64.b64decode(state["snapshotQR"]).startswith(b"\x89PNG")
    return api.phone().mirror, drive / phone_sync.FOLDER / phone_sync.FILE


def test_disabled_then_export_cloud_copy_and_reopen_after_exit(fixture):
    api, drive, clips = fixture
    assert api._phone is None
    assert not list(drive.iterdir())
    assert not api.phone().command({"action": "status"}, "")["syncing"]
    assert not list(drive.iterdir())
    _add(api, "苹果 project")
    clips.add("Pages", "text", "workshop")
    mirror, target = _start(api, drive)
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
    second = phone_sync.Mirror(api.data_dir, api.lock, lambda: False)
    try:
        assert second.current == key
        _add(api, "new OCR")
        clips.setting("paused", "1")
        second.refresh()
        assert {r["text"] for r in _read(target, key)["items"]} == {"Draft\n苹果project", "Draft\nnew OCR"}
        second.suspend(forget=True)
        assert not second.config.exists()
        assert target.exists()
        with pytest.raises(FileExistsError):
            second.refresh(parent=drive)
    finally:
        second.suspend()


def test_failures_leave_last_good_copy_and_lock_revokes_access(fixture, monkeypatch):
    api, drive, clips = fixture
    mirror, target = _start(api, drive)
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
    phone = api.phone()
    def race(reader, allowed):
        phone.mirror.suspend(forget=True)
        assert not allowed()
        return {"items": [], "images": {}}
    monkeypatch.setattr(phone_sync, "collect", race)
    assert "error" in phone.command({"action":"export", "parent":str(drive)}, "")
    assert not phone.mirror.current and not phone.mirror.config.exists()
    assert not (drive / phone_sync.FOLDER / phone_sync.FILE).exists()


def test_only_the_selected_transfer_directories(fixture):
    api, drive, _ = fixture
    with pytest.raises(ValueError):
        api.phone().mirror.refresh(parent=api.data_dir)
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
    home = drive / "home"
    home.mkdir()
    from pathlib import Path
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    phone = api.phone()
    idle = {"active": False, "transfers": []}
    assert phone.transfers("") == idle
    mirror, target = _start(api, drive)
    assert phone.open_folder("phoneSyncReceived") == target.parent / FROM_PHONE
    assert phone.open_folder("phoneReceived") == home / "DeskMemory Drop" / FROM_PHONE
    assert phone.transfers("") == {"active": True, "transfers": []}
    mirror.arrivals._arrived("私人.pdf")
    assert phone.transfers("")["transfers"][0]["name"] == "私人.pdf"
    api.lock.setup("1357", "pin")
    proof = api.lock.set_mode("1357", True)["key"]
    assert phone.transfers("") == idle
    assert phone.transfers(proof)["active"]
    api.lock.lock_now()
    assert phone.transfers(proof) == idle
    mirror.suspend(forget=True)
    assert phone.transfers(api.lock.unlock("1357")["key"]) == idle
