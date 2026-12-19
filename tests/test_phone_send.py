"""Exercise desktop sends over the authenticated loopback UI and a fresh test directory."""
import http.client
import io
import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from deskmemory import phone_drop, phone_send
from deskmemory.web import make_handler
from test_phone_sync import fixture as fresh_profile  # noqa: F401


def _query(name="sample.txt", mode="folder"):
    return urlencode({"name": name, "mode": mode})


@pytest.fixture
def target(tmp_path):
    dest = tmp_path / "To iPhone"
    dest.mkdir()
    state = SimpleNamespace(dest=dest, mode="folder", valid=True, wakeups=[], lock=SimpleNamespace(on=True))
    state.lock.valid = lambda proof: state.valid and proof == "unlocked"

    def select(mode, proof):
        if not state.lock.valid(proof):
            raise PermissionError
        if state.mode != mode:
            raise ValueError
        return dest, lambda: state.lock.valid(proof) and mode == state.mode

    state.phone = lambda: state
    state.send_target = select
    state.sent = state.wakeups.append
    return state


def _post(api, query, stream, size, modify=None):
    headers = http.client.HTTPMessage()
    headers["X-Unlock"] = "unlocked"
    headers["Content-Type"] = "application/octet-stream"
    headers["Content-Length"] = str(size)
    if modify:
        modify(headers)
    return phone_send.send(api, query, headers, stream)


def test_drag_to_iphone_over_local_ui(target):
    with ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
        server.RequestHandlerClass = make_handler(target, "ui-token", server.server_port)
        runner = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        runner.start()

        def post(**extra):
            client = http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                headers = {"X-Token": "ui-token", "X-Unlock": "unlocked",
                           "Content-Type": "application/octet-stream", **extra}
                client.request("POST", "/api/phone/send?" + _query("报价 + #1.pdf"), b"document", headers)
                response = client.getresponse()
                raw = response.read()
                return response.status, json.loads(raw) if response.status != 403 else {}
            finally:
                client.close()

        try:
            assert post(**{"X-Token": "wrong"})[0] == 403
            assert post(Host="wrong.example")[0] == 403
            assert post(**{"X-Unlock": "wrong"})[0] == 423
            assert post(**{"Content-Type": "application/json"})[0] == 400
            assert not list(target.dest.iterdir())
            assert post() == (200, {"ok": True, "mode": "folder", "name": "报价 + #1.pdf"})
            assert (target.dest / "报价 + #1.pdf").read_bytes() == b"document"
            assert target.wakeups == ["folder"]
        finally:
            server.shutdown()
            runner.join(timeout=5)


@pytest.mark.parametrize("mode", ["folder", "drive", "live"])
def test_stream_bounded_and_never_overwrite(target, mode):
    target.mode = mode
    content = b"01234567" * 300000
    (target.dest / "invoice.xlsx").write_bytes(b"original")

    class Reader(io.BytesIO):
        def read(self, n=-1):
            assert 0 < n <= phone_drop.BLOCK
            assert not (target.dest / "invoice (1).xlsx").exists()
            return super().read(min(n, 32767))

    query = _query("invoice.xlsx", mode)
    status, data = _post(target, query, Reader(content), len(content))
    assert status == 200 and data["name"] == "invoice (1).xlsx"
    assert (target.dest / data["name"]).read_bytes() == content
    assert (target.dest / "invoice.xlsx").read_bytes() == b"original"
    assert _post(target, query, io.BytesIO(), 0)[1]["name"] == "invoice (2).xlsx"
    assert target.wakeups == [mode, mode]
    assert len(list(target.dest.iterdir())) == 3


@pytest.mark.parametrize("query", [
    _query("../outside"), _query(r"..\outside"), _query("evil:stream"), _query("PRN.txt"),
    _query(".tmp"), _query("A\x00"), _query("foo."), _query("a" * 226), _query(""),
    _query(mode="unknown"), _query() + "&name=evil", _query() + "&mode=live",
    "mode=drive", "name=report", "name=%ff&mode=folder",
])
def test_no_bad_names_or_ambiguous_targets(target, query):
    assert _post(target, query, io.BytesIO(b"file"), 4) == (400, {"error": "invalid"})
    assert not target.wakeups and not list(target.dest.iterdir())


def test_validate_framing_before_reading(target):
    stream = io.BytesIO(b"file")
    for n in ("", "-1", "+1", "2.5"):
        assert _post(target, _query(), stream, n)[0] == 400
    assert _post(target, _query(), stream, phone_drop.MAX_BYTES + 1) == (413, {"error": "too_large"})
    for key, value in [("Transfer-Encoding", "chunked"), ("Content-Length", "4")]:
        assert _post(target, _query(), stream, 4, lambda h: h.add_header(key, value))[0] == 400
    assert _post(target, _query(mode="drive"), stream, 4) == (409, {"error": "unpaired"})
    assert stream.tell() == 0
    assert not target.wakeups and not list(target.dest.iterdir())


@pytest.mark.parametrize("case", ["locked", "unpaired", "short", "canceled", "disk"])
def test_failed_transfer_cleans_partials(target, monkeypatch, case):
    class Reader(io.BytesIO):
        def read(self, n=-1):
            if case == "locked":
                target.valid = False
            elif case == "unpaired":
                target.mode = "drive"
            elif case == "canceled":
                raise ConnectionResetError("No path or system details in UI")
            return super().read(n)

    if case == "disk":
        def fail(*args):
            raise OSError("private path")
        monkeypatch.setattr(phone_drop.os, "fsync", fail)

    raw = b"file"
    result = _post(target, _query(), Reader(raw), len(raw) + (case == "short"))
    expected = {"locked": (423, "locked"), "unpaired": (409, "unpaired"), "short": (400, "incomplete"),
                "canceled": (400, "incomplete"), "disk": (507, "storage")}
    status, error = expected[case]
    assert result == (status, {"error": error})
    assert not target.wakeups and not list(target.dest.iterdir())


def test_reject_symlinked_outbox(target, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    target.dest.rmdir()
    try:
        target.dest.symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("Directory links not available")
    assert _post(target, _query(), io.BytesIO(b"file"), 4)[0] == 507
    assert not target.wakeups and not list(other.iterdir())


def test_actual_offline_folder_sends_do_not_import_or_cross_modes(fresh_profile):
    api, drive, _ = fresh_profile
    phone = api.phone()
    assert _post(api, _query(), io.BytesIO(), 0)[0] == 409
    state = phone.command({"action": "export", "parent": str(drive)}, "")
    assert state["syncing"]
    outbox = phone.mirror.folder / phone_drop.TO_PHONE
    history_changes = api.store.conn.total_changes
    raw = bytes(range(256)) * 4097
    assert _post(api, _query(mode="drive"), io.BytesIO(raw), len(raw))[0] == 409
    assert _post(api, _query(mode="live"), io.BytesIO(raw), len(raw))[0] == 409
    assert not list(outbox.iterdir())
    assert _post(api, _query(), io.BytesIO(raw), len(raw))[0] == 200
    assert (outbox / "sample.txt").read_bytes() == raw
    assert api.store.conn.total_changes == history_changes

    class StopSync(io.BytesIO):
        def read(self, n=-1):
            phone.command({"action": "syncStop"}, "")
            return super().read(n)

    assert _post(api, _query(), StopSync(raw), len(raw))[0] == 409
    assert len(list(outbox.iterdir())) == 1


def test_actual_live_handoff_requires_paired_phone(fresh_profile, tmp_path, monkeypatch):
    from deskmemory import phone_live
    from test_phone_live import Client

    api, _, _ = fresh_profile
    phone = api.phone()
    phone.live.folder = tmp_path / "test-drop"
    invite = {}
    monkeypatch.setattr(phone_live, "_hosts", lambda: ["127.0.0.1"])
    monkeypatch.setattr(phone_live, "_tail", lambda address: address == "127.0.0.1")
    monkeypatch.setattr(phone_live, "_qr", lambda payload: invite.update(payload) or "test")
    query = _query("receipt.pdf", "live")
    assert phone.command({"action": "start"}, "")["state"] == "waiting"
    assert _post(api, query, io.BytesIO(), 0)[0] == 409
    client = Client(invite)
    client.pair()
    raw = bytes(range(256)) * 16385
    assert _post(api, query, io.BytesIO(raw), len(raw))[0] == 200
    received, = client.call("v1/files")[1]["files"]
    assert received["name"] == "receipt.pdf"
    assert client.call("v1/download", {"id": received["id"]}) == (200, raw)
    assert client.call("v1/disconnect") == (200, {})
    assert _post(api, query, io.BytesIO(raw), len(raw))[0] == 409


def test_large_drop_flushes_progress_before_publishing(target, monkeypatch):
    interval = phone_drop.FLUSH_BYTES
    checkpoints = []
    def sync(fd):
        checkpoints.append(phone_drop.os.fstat(fd).st_size)
        assert not (target.dest / "sample.txt").exists()
    monkeypatch.setattr(phone_drop.os, "fsync", sync)
    raw = b"x" * (2 * interval + 7)
    assert _post(target, _query(), io.BytesIO(raw), len(raw))[0] == 200
    assert checkpoints == [interval, 2 * interval, len(raw)]
    assert (target.dest / "sample.txt").read_bytes() == raw
