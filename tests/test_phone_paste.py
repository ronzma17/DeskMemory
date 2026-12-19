"""No real clipboard or internet. Exercise the authenticated UI and native adapters."""
from contextlib import nullcontext
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from deskmemory import phone_drop, phone_paste
from deskmemory.web import make_handler
from test_phone_send import target  # noqa: F401
from test_phone_sync import _start, fixture as fresh_profile  # noqa: F401


def test_post_gate_and_file_only_batch(target, tmp_path, monkeypatch):
    source = tmp_path / "方案 #1.pdf"
    source.write_bytes(b"document")
    reads = []
    monkeypatch.setattr(phone_paste, "_clipboard_files",
                        lambda: reads.append(True) or [str(source), str(source)])
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = make_handler(target, "token", server.server_port)
        runner = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        runner.start()

        def post(body=None, **extra):
            client = HTTPConnection(*server.server_address, timeout=5)
            try:
                headers = {"X-Token": "token", "X-Unlock": "unlocked", **extra}
                client.request("POST", "/api/phone/paste", json.dumps(body or {}), headers)
                response = client.getresponse()
                data = response.read()
                return response.status, {} if response.status == 403 else json.loads(data)
            finally:
                client.close()

        try:
            assert post(**{"X-Token": "wrong"})[0] == 403
            assert post(Host="other.invalid")[0] == 403
            assert post(**{"X-Unlock": "wrong"})[0] == 423
            assert post({"path": str(source)})[1]["error"] == "invalid"
            target.mode = None
            assert post()[1]["error"] == "unpaired"
            assert not reads
            target.mode = "drive"
            names = [source.name, "方案 #1 (1).pdf"]
            assert post() == (200, {"ok": True, "names": names})
            assert reads == [True] and target.wakeups == ["drive"] * 2
            assert all((target.dest / name).read_bytes() == b"document" for name in names)
        finally:
            server.shutdown()
            runner.join(timeout=5)


def test_paste_is_durable_while_offline_and_never_imports(fresh_profile, monkeypatch):
    api, drive, _ = fresh_profile
    mirror, _ = _start(api, drive, monkeypatch)
    source = drive / "copied.bin"
    source.write_bytes(os.urandom(phone_drop.BLOCK + 1))
    previous = api.store.conn.total_changes
    monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: [str(source)])
    assert phone_paste.paste(api, "") == {"ok": True, "names": [source.name]}
    assert (mirror.delivery.outgoing / source.name).read_bytes() == source.read_bytes()
    assert api.store.conn.total_changes == previous


@pytest.mark.parametrize("case", ["locked", "unpaired", "changed", "storage"])
def test_recheck_before_atomic_publication(target, tmp_path, case, monkeypatch):
    source = tmp_path / "data.bin"
    source.write_bytes(b"original")
    write = phone_drop._write_chunk

    def during(*args, **kwargs):
        if case == "locked":
            target.valid = False
        elif case == "unpaired":
            target.mode = None
        elif case == "changed":
            source.write_bytes(b"changed")
        elif case == "storage":
            raise OSError("private path")
        return write(*args, **kwargs)

    monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: [str(source)])
    monkeypatch.setattr(phone_drop, "_write_chunk", during)
    result = phone_paste.paste(target, "unlocked")
    assert result == {"ok": False, "error": "invalid" if case == "changed" else case, "names": []}
    assert not target.wakeups and not list(target.dest.iterdir())


def test_ignore_non_files_and_report_partial_batch(target, tmp_path, monkeypatch):
    source = tmp_path / "data.bin"
    source.write_bytes(b"original")
    files = []
    monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: files)
    assert phone_paste.paste(target, "unlocked")["error"] == "empty"
    files.extend([str(source), str(tmp_path)])
    assert phone_paste.paste(target, "unlocked") == {
        "ok": False, "error": "invalid", "names": ["data.bin"]}
    files[:] = [str(source)]
    monkeypatch.setattr(phone_paste, "MAX_BYTES", 1)
    assert phone_paste.paste(target, "unlocked")["error"] == "too_large"
    assert target.wakeups == ["drive"]


def test_mid_batch_lock_hides_previous_names_and_skips_remaining_files(target, tmp_path, monkeypatch):
    source = tmp_path / "report.pdf"
    source.write_bytes(b"document")
    monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: [str(source)] * 2)
    target.sent = lambda mode: setattr(target, "valid", False)
    assert phone_paste.paste(target, "unlocked") == {"ok": False, "error": "locked", "names": []}
    assert list(target.dest.iterdir()) == [target.dest / source.name]


def test_no_symlinks(target, tmp_path, monkeypatch):
    original = tmp_path / "private"
    original.write_bytes(b"data")
    link = tmp_path / "symlink"
    try:
        link.symlink_to(original)
    except OSError:
        pytest.skip("File links unavailable")
    monkeypatch.setattr(phone_paste, "_clipboard_files", lambda: [str(link)])
    assert phone_paste.paste(target, "unlocked")["error"] == "invalid"
    assert not list(target.dest.iterdir())


def test_explorer_files_only_and_clipboard_released_before_copy(monkeypatch):
    seen = []
    clip = SimpleNamespace(CF_HDROP=15, OpenClipboard=lambda: seen.append("open"),
                           CloseClipboard=lambda: seen.append("close"),
                           IsClipboardFormatAvailable=lambda fmt: fmt == 13,
                           GetClipboardData=lambda fmt: seen.append(fmt) or ("C:/one.txt",))
    monkeypatch.setattr(phone_paste, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "win32clipboard", clip)
    assert phone_paste._clipboard_files() == []
    clip.IsClipboardFormatAvailable = lambda _: True
    assert phone_paste._clipboard_files() == ("C:/one.txt",)
    assert seen == ["open", "close", "open", 15, "close"]


def test_finder_paste_never_treats_text_or_remote_urls_as_a_path(monkeypatch):
    fmt = "public.file-url"
    local = SimpleNamespace(isFileURL=lambda: True, host=lambda: None, path=lambda: "/local.pdf")
    remote = SimpleNamespace(isFileURL=lambda: True, host=lambda: "remote.invalid")

    def item(kind, value):
        return SimpleNamespace(types=lambda: [kind], stringForType_=lambda _: value)

    board = SimpleNamespace(pasteboardItems=lambda: [
        item("public.utf8-plain-text", "/private"), item(fmt, remote), item(fmt, local)])
    monkeypatch.setattr(phone_paste, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSPasteboard=SimpleNamespace(generalPasteboard=lambda: board), NSPasteboardTypeFileURL=fmt))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSURL=SimpleNamespace(URLWithString_=lambda value: value)))
    assert phone_paste._clipboard_files() == ["/local.pdf"]
