"""Local file actions with an isolated test user, fake Drive and synthetic clipboard."""
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest

from deskmemory import cloud, osopen, phone_delivery, phone_drive, phone_inbox, phone_sync, web
from test_phone_delivery import panel  # noqa: F401
import test_phone_drive as drive_fixture


@pytest.fixture
def phone(panel):
    p = phone_sync.Phone.__new__(phone_sync.Phone)
    p.closed = False
    p.mirror = SimpleNamespace(delivery=panel)
    p.api = SimpleNamespace(lock=SimpleNamespace(on=True, valid=lambda key: key == "unlocked"),
                            _restore={}, _clean_status={}, _switched=False)
    p.api.phone = lambda: p
    return p


def request(phone, action="list", **kw):
    return phone_inbox.command(phone, {"action": action, **kw}, "unlocked")


def complete(phone, name, payload=b"example"):
    delivery = phone.mirror.delivery
    path = delivery.inbox / name
    path.write_bytes(payload)
    delivery._progress("receive", "private-" + name, name, 1, "done")
    return path


def test_only_verified_drive_receipts_survive_restart(phone, monkeypatch):
    delivery = phone.mirror.delivery
    original = delivery.inbox / "报价.pdf"
    original.write_bytes(b"keep me")
    assert request(phone) == {"ok": True, "files": [], "more": False}
    cloud_drive = drive_fixture.FakeDrive()
    monkeypatch.setattr(phone_drive, "_http", cloud_drive.request)
    monkeypatch.setattr(drive_fixture, "PREFIX", delivery.box.prefix)
    monkeypatch.setattr(drive_fixture, "KEY", delivery.key)
    monkeypatch.setattr(delivery.box, "get_token", lambda: drive_fixture.TOKEN)
    cloud_drive.phone(b"new", original.name)
    assert delivery.box.receive(lambda: True) == 1
    files = request(phone)["files"]
    assert len(files) == 1
    item = files[0]
    assert item["name"] == "报价 (1).pdf" and item["size"] == 3 and item["canOpen"]
    assert set(item) == {"id", "name", "size", "ts", "canOpen"}
    assert item["name"].encode() not in delivery.recent.index.read_bytes()
    assert original.read_bytes() == b"keep me"
    delivery.stop()
    restarted = phone_delivery.Delivery(delivery.root, delivery.channel, delivery.key,
                                        delivery.expected, lambda: None)
    phone.mirror.delivery = restarted
    assert request(phone)["files"] == files
    restarted.clear_staging()
    assert not restarted.recent.index.exists()
    assert request(phone)["files"] == []
    assert (delivery.inbox / item["name"]).read_bytes() == b"new"


def test_newest_first_bounded_excludes_partial_failed_and_uploads(phone, monkeypatch):
    monkeypatch.setattr(phone_inbox, "LIMIT", 2)
    delivery = phone.mirror.delivery
    for i in range(5):
        complete(phone, f"file{i}.txt")
    for direction, state in (("receive", "active"), ("receive", "failed"), ("send", "done")):
        delivery._progress(direction, state, "file0.txt", 0, state)
    response = request(phone)
    assert [row["name"] for row in response["files"]] == ["file4.txt", "file3.txt"]
    assert response["more"]
    (delivery.inbox / "file4.txt").unlink()
    assert [row["name"] for row in request(phone)["files"]] == ["file3.txt", "file2.txt"]


def test_file_actions_and_no_arbitrary_paths(phone, monkeypatch):
    acted = []
    monkeypatch.setattr(osopen, "open_path", lambda x: acted.append(("open", x)))
    monkeypatch.setattr(osopen, "reveal", lambda x: acted.append(("reveal", x)))
    monkeypatch.setattr(phone_inbox, "_copy", lambda x: acted.append(("copy", x)) or True)
    path = complete(phone, "客户 #1.pdf")
    secret = path.parent / "other.pdf"
    secret.write_text("not a transfer")
    item, = request(phone)["files"]
    assert not acted
    for action in ("open", "reveal", "copy", "path", "save"):
        assert not request(phone, action, id=str(secret))["ok"]
        assert not request(phone, action, path=str(secret))["ok"]
        assert not request(phone, action, id="f"*64)["ok"]
    assert request(phone, "path", id=item["id"]) == {"ok": True, "path": str(path)}
    for action in ("open", "reveal", "copy"):
        assert request(phone, action, id=item["id"], path=str(secret)) == {"ok": True}
        assert acted.pop() == (action, path)
    downloads = Path.home() / "Downloads"
    downloads.mkdir()
    other = downloads / path.name
    other.write_bytes(b"other")
    result = request(phone, "save", id=item["id"])
    assert result == {"ok": True, "name": "客户 #1 (1).pdf"}
    assert (downloads / result["name"]).read_bytes() == path.read_bytes()
    assert other.read_bytes() == b"other"
    path.write_bytes(b"changed")
    assert request(phone)["files"] == []
    assert request(phone, "open", id=item["id"])["error"] == "missing"
    assert not acted


@pytest.mark.parametrize("name", ["photo.jpg.exe", "go.command", "URL.url", "unsafe.lnk", "script.sh", "setup.msi"])
def test_never_dispatch_unknown_or_executable_files(phone, monkeypatch, name):
    monkeypatch.setattr(osopen, "open_path", lambda *_: pytest.fail("unsafe dispatch"))
    complete(phone, name)
    item, = request(phone)["files"]
    assert not item["canOpen"]
    assert request(phone, "open", id=item["id"]) == {"ok": False, "error": "unsafe"}


@pytest.mark.parametrize("link", ["symlink", "hardlink", "directory"])
def test_link_swaps_do_not_grant_access(phone, tmp_path, monkeypatch, link):
    monkeypatch.setattr(osopen, "open_path", lambda *_: pytest.fail("unsafe dispatch"))
    path = complete(phone, "safe.txt")
    item, = request(phone)["files"]
    try:
        if link == "directory":
            moved = path.parent.rename(tmp_path / "elsewhere")
            path.parent.symlink_to(moved, target_is_directory=True)
        elif link == "hardlink":
            os.link(path, tmp_path / "outside")
        else:
            original = path.rename(tmp_path / "real")
            path.symlink_to(original)
    except OSError:
        pytest.skip("Links unavailable")
    assert not request(phone).get("files")
    for action in ("open", "reveal", "copy", "save", "path"):
        assert not request(phone, action, id=item["id"])["ok"]


def test_index_damage_isolated_and_saving_does_not_replay_transfers(phone, monkeypatch):
    delivery = phone.mirror.delivery
    path = complete(phone, "report.txt")
    delivery.recent.index.write_bytes(b"bad")
    assert not request(phone)["files"] and path.is_file()
    complete(phone, "report2.txt")
    assert [item["name"] for item in request(phone)["files"]] == ["report2.txt"]
    monkeypatch.setattr(delivery.recent, "record", lambda *_: (_ for _ in ()).throw(OSError()))
    complete(phone, "report3.txt")
    assert delivery.transfers()["transfers"][0]["name"] == "report3.txt"


def test_unlink_and_account_switch_block_actions(phone):
    complete(phone, "report.txt")
    item, = request(phone)["files"]
    delivery = phone.mirror.delivery
    (delivery.root / cloud.REFRESH_FILE).write_bytes(b"new account")
    assert not request(phone)["ok"]
    assert not request(phone, "path", id=item["id"])["ok"]
    phone.mirror.delivery = None
    assert not request(phone)["ok"]


def test_inbox_http_handler_enforces_lock_token_and_host(phone):
    path = complete(phone, "safe.pdf")
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = web.make_handler(phone.api, "test-only", server.server_port)
        runner = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        runner.start()

        def post(**extra):
            client = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                headers = {"X-Token": "test-only", "X-Unlock": "unlocked", **extra}
                client.request("POST", "/api/phone/inbox", b'{"action":"list"}', headers)
                reply = client.getresponse()
                return reply.status, reply.read()
            finally:
                client.close()

        try:
            assert post(Host="untrusted.example")[0] == 403
            assert post(**{"X-Token": "wrong"})[0] == 403
            assert post(**{"X-Unlock": "wrong"})[0] == 423
            status, data = post()
            assert status == 200 and json.loads(data)["files"][0]["name"] == path.name
            phone.api._switched = True
            assert not json.loads(post()[1])["ok"]
        finally:
            server.shutdown()
            runner.join(timeout=3)


def test_windows_file_clipboard_contains_exactly_one_file(monkeypatch):
    calls = []
    board = SimpleNamespace(OpenClipboard=lambda: calls.append("open"),
                            EmptyClipboard=lambda: calls.append("empty"),
                            SetClipboardData=lambda fmt, raw: calls.append((fmt, raw)),
                            CloseClipboard=lambda: calls.append("close"))
    monkeypatch.setitem(sys.modules, "win32clipboard", board)
    monkeypatch.setattr(sys, "platform", "win32")
    path = Path("图片 #1.png")
    assert phone_inbox._copy(path)
    assert not phone_inbox._copy(Path("x\u2028y.txt"))
    assert len(calls) == 4 and calls[-1] == "close"
    fmt, raw = calls[2]
    assert fmt == 15 and raw[20:].decode("utf-16le") == str(path) + "\0\0"


def test_mac_file_clipboard_writes_file_url(monkeypatch):
    from contextlib import nullcontext
    urls = []
    board = SimpleNamespace(clearContents=lambda: None, writeObjects_=lambda items: urls.extend(items) or True)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSPasteboard=SimpleNamespace(
        generalPasteboard=lambda: board)))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSURL=SimpleNamespace(
        fileURLWithPath_=lambda s: ("file", s))))
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=nullcontext))
    monkeypatch.setattr(sys, "platform", "darwin")
    path = Path("报价.pdf")
    assert phone_inbox._copy(path)
    assert urls == [("file", str(path))]


def test_save_aborts_when_lock_changes_and_does_not_leave_partials(phone, monkeypatch):
    from deskmemory import phone_drop
    original = complete(phone, "large.txt", b"q" * (phone_drop.BLOCK + 10))
    item, = request(phone)["files"]
    write = phone_drop._write_chunk

    def revoke(*args, **kwargs):
        phone.api.lock.valid = lambda *_: False
        return write(*args, **kwargs)

    monkeypatch.setattr(phone_drop, "_write_chunk", revoke)
    assert not request(phone, "save", id=item["id"])["ok"]
    assert original.exists() and not list((Path.home() / "Downloads").iterdir())


def test_bad_index_cannot_expose_other_pair(phone):
    delivery = phone.mirror.delivery
    complete(phone, "private.txt")
    other = phone_delivery.Delivery(delivery.root, "a" * 32, delivery.key, delivery.expected, lambda: None)
    phone.mirror.delivery = other
    other.recent.index.write_bytes(delivery.recent.index.read_bytes())
    assert request(phone)["files"] == []
    assert request(phone, mode="live")["error"] == "invalid"


def test_no_dispatch_after_inflight_repair(phone, monkeypatch):
    complete(phone, "ok.txt")
    item, = request(phone)["files"]
    delivery = phone.mirror.delivery
    other = phone_delivery.Delivery(delivery.root, "a" * 32, delivery.key, delivery.expected, lambda: None)
    check = phone.received_folder
    seen = []

    def replace(*args):
        seen.append(True)
        if len(seen) == 2:
            phone.mirror.delivery = other
        return check(*args)

    monkeypatch.setattr(phone, "received_folder", replace)
    monkeypatch.setattr(osopen, "open_path", lambda _: pytest.fail("changed pair"))
    assert not request(phone, "open", id=item["id"])["ok"]
