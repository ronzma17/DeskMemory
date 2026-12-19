"""Real TLS and one-use pairing over a loopback-only stand-in for Tailscale."""
import base64
import hashlib
import http.client
import io
import json
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID
from PIL import Image

from deskmemory import crypto, phone_live as live
from deskmemory.phone_drop import FROM_PHONE, TO_PHONE
from deskmemory.store import Store


class Client:
    def __init__(self, qr):
        self.qr = qr
        self.token = ""

    def connect(self):
        # As in the iPhone app, trust this QR's exact leaf certificate only.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        c = http.client.HTTPSConnection(self.qr["host"], self.qr["port"], context=context, timeout=3)
        c.connect()
        certificate = c.sock.getpeercert(binary_form=True)
        assert hashlib.sha256(certificate).hexdigest() == self.qr["pin"]
        cert = x509.load_der_x509_certificate(certificate)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        assert str(san.get_values_for_type(x509.IPAddress)[0]) == self.qr["host"]
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        assert ExtendedKeyUsageOID.SERVER_AUTH in usage
        return c

    def call(self, route, body=None, headers=None):
        c = self.connect()
        try:
            upload = isinstance(body, bytes)
            data = body if upload else json.dumps({} if body is None else body).encode()
            h = {"Content-Type": "application/octet-stream" if upload else "application/json"}
            if self.token:
                h["Authorization"] = "Bearer " + self.token
            h.update(headers or {})
            c.request("PUT" if upload else "POST", "/" + route, data, h)
            r = c.getresponse()
            assert r.getheader("Cache-Control") == "no-store"
            content = r.read()
            return r.status, (json.loads(content) if r.getheader("Content-Type") == "application/json"
                              else content)
        finally:
            c.close()

    def pair(self):
        code, r = self.call("v1/pair", {"code": self.qr["code"]})
        assert code == 200
        self.token = r["token"]
        return r["session"]


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    key = bytes(range(32))
    (tmp_path / crypto.KEY_FILE).write_bytes(b"synthetic")
    monkeypatch.setattr(crypto, "_unprotect", lambda blob: key)
    store = Store(tmp_path / "screenmemory.db", key=key)
    invite = {}
    make = live._qr

    def qr(value):
        invite.update(value)
        return make(value)

    monkeypatch.setattr(live, "_qr", qr)
    monkeypatch.setattr(live, "_hosts", lambda: ["127.0.0.1"])
    monkeypatch.setattr(live, "_tail", lambda address: address == "127.0.0.1")
    controller = live.Live(tmp_path, tmp_path / "exchange")
    app = SimpleNamespace(live=controller, qr=invite, unlocked=True, store=store,
                          client=Client(invite), folder=controller.folder)

    def command(action, **kw):
        return controller.command({"action": action, **kw}, lambda: app.unlocked)

    app.command = command
    try:
        yield app
    finally:
        controller.stop()
        store.close()


def test_only_tailscale_interfaces_and_peers(tmp_path, monkeypatch):
    import psutil
    def address(ip):
        return SimpleNamespace(family=socket.AF_INET, address=ip)
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {
        "en0": [address("100.70.1.2")], "Tailscale": [address("100.66.11.43")],
        "utun2": [address("100.76.11.14")], "utun3": [address("10.1.2.3")],
        "tailscale0": [address("100.128.3.4")]})
    assert live._hosts() == ["100.66.11.43", "100.76.11.14"]
    dummy = SimpleNamespace(peer=None)
    for ip in ("localhost", "127.0.0.1", "192.168.1.2", "100.63.255.255", "100.128.0.0", "::1"):
        assert not live._Server.verify_request(dummy, None, (ip, 1))
        assert live.Live(tmp_path, tmp_path).command(
            {"action": "start", "host": ip}, lambda: True)["error"] == "network"
    for ip in ("100.64.0.1", "100.127.255.254"):
        assert live._Server.verify_request(dummy, None, (ip, 1))
    dummy.peer = "100.64.0.1"
    assert not live._Server.verify_request(dummy, None, ("100.64.0.2", 1))
    assert not list(tmp_path.iterdir())


def test_qr_and_session_lifecycle(bridge):
    a, c = bridge, bridge.client
    assert a.command("status")["state"] == "off"
    assert not a.folder.exists()
    state = a.command("start")
    assert state["state"] == "waiting" and not state["ai"]
    assert 170 < state["expires"] - time.time() <= 180
    assert base64.b64decode(state["qr"]).startswith(b"\x89PNG")
    assert len(a.qr["code"]) == 43 and a.qr["v"] == 1
    assert set(a.qr) == {"v", "host", "port", "pin", "code"}
    assert c.call("v1/pair", {"code": "incorrect"}) == (401, {"error": "unauthorized"})
    assert c.call("v1/status")[0] == 401
    session = c.pair()
    assert len(c.token) == 43 and c.token != a.qr["code"]
    assert 604780 < session["expires"] - time.time() <= 604800
    assert session["maxBytes"] == 512 * 1024**2 and isinstance(session["tzOffset"], int)
    assert c.call("v1/status") == (200, session)
    assert c.call("v1/pair", {"code": a.qr["code"]})[0] == 401
    state = a.command("status")
    assert state["state"] == "connected" and "qr" not in state and "token" not in state
    assert a.command("start")["error"] == "busy"
    assert c.call("v1/disconnect") == (200, {})
    assert a.command("status")["state"] == "off"
    old = a.qr["pin"]
    assert a.command("start")["state"] == "waiting"
    assert old != a.qr["pin"] and c.call("v1/status")[0] == 401


def test_only_one_concurrent_pair_succeeds(bridge):
    bridge.command("start")
    def pair(_):
        return bridge.client.call("v1/pair", {"code": bridge.qr["code"]})[0]
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(pair, range(4))) == [200, 401, 401, 401]


def test_read_only_routes_and_newly_committed_screenshot(bridge, tmp_path):
    a, c = bridge, bridge.client
    a.command("start")
    c.pair()
    assert c.call("v1/list", {"kind": "all"}) == (200, {"items": [], "next": ""})
    raw = io.BytesIO()
    Image.new("RGB", (640, 480), "#fea2b5").save(raw, "JPEG")
    rel = "shots/test.jpg.enc"
    (tmp_path / "shots").mkdir()
    crypto.write_encrypted(a.store.key, tmp_path / rel, raw.getvalue())
    key = a.store.add(ts=time.time(), image_path=rel, dhash="x", app="Finder",
                      window_title="Project", size=(640, 480), text="Palm trees")
    status, page = c.call("v1/list", {"kind": "screen", "q": "Palm"})
    assert status == 200 and page["items"][0]["id"] == str(key)
    params = {"kind": "screen", "id": str(key)}
    assert "Palm trees" in c.call("v1/detail", params)[1]["text"]
    assert c.call("v1/image", dict(params, thumb=False)) == (200, raw.getvalue())
    code, thumb = c.call("v1/image", dict(params, thumb=True))
    assert code == 200 and Image.open(io.BytesIO(thumb)).width == 320
    assert c.call("v1/ask", {"question": "What?"}) == (403, {"error": "ai_disabled"})
    for bad in ("api/forget", "v1/delete", "v1/action", "v1/status?token=x", "v1/../api"):
        assert c.call(bad)[0] == 400
    assert c.call("v1/list", headers={"Origin": "https://example.invalid"})[0] == 400
    assert c.call("v1/status", headers={"Host": "example.invalid"})[0] == 400
    assert c.call("v1/list", headers={"Authorization": "Bearer x"})[0] == 401
    assert c.call("v1/detail", ["x"])[0] == 400
    assert a.store.get(key) is not None


def test_transfers_tls_both_ways_and_missing_file(bridge):
    a, c = bridge, bridge.client
    a.command("start")
    c.pair()
    data = bytes(range(256)) * 2049
    name = "日程 2026.dat"
    head = {"X-DM-Name": base64.b64encode(name.encode()).decode()}
    code, sent = c.call("v1/upload", data, head)
    assert code == 200 and sent["size"] == len(data) and sent["name"] == name
    assert (a.folder / FROM_PHONE / name).read_bytes() == data
    assert c.call("v1/files") == (200, {"files": []})
    assert c.call("v1/upload", b"x", {"X-DM-Name": "Li4veA=="})[0] == 400
    path = a.folder / TO_PHONE / "shared.dat"
    path.write_bytes(data)
    items = c.call("v1/files")[1]["files"]
    assert len(items) == 1
    assert c.call("v1/download", {"id": items[0]["id"]}) == (200, data)
    path.unlink()
    assert c.call("v1/download", {"id": items[0]["id"]}) == (404, {"error": "missing"})
    assert c.call("v1/download", {"id": "../screenmemory.db"})[0] == 404


def test_ask_gate_and_explicit_ai(bridge, monkeypatch):
    from deskmemory import phone_ask
    a, c = bridge, bridge.client
    a.command("start", ai=True)
    assert c.pair()["ai"]
    query = {"question": "What?"}
    assert c.call("v1/ask", query) == (400, {"error": "ai_disabled"})
    def answer(data_dir, question, *, active):
        return {"answer": "hello", "sources": [], "model": "mock"} if active() else {}
    monkeypatch.setattr(phone_ask, "ask", answer)
    with a.live.server.gates["ask"]:
        assert c.call("v1/ask", query) == (503, {"error": "busy"})
    assert c.call("v1/ask", query)[1]["answer"] == "hello"


def test_lock_or_expiry_revokes_invitation_and_session(bridge):
    a = bridge
    a.unlocked = False
    assert a.command("start")["error"] == "locked"
    a.unlocked = True
    a.command("start")
    s = a.live.server
    s.expires = time.time() - 1
    assert a.command("status")["state"] == "off" and s.code is None
    a.command("start")
    a.client.pair()
    s = a.live.server
    a.unlocked = False
    assert s.closed.wait(3)
    assert not s.active()
    a.unlocked = True
    assert a.command("status")["state"] == "off"
    assert s.digest is None
    a.command("start")
    a.client.pair()
    assert a.command("stop")["state"] == "off"


def test_slow_handshake_does_not_block_pairing(bridge):
    a = bridge
    a.command("start")
    with socket.create_connection((a.qr["host"], a.qr["port"]), timeout=2):
        assert a.client.pair()["today"]


def test_off_is_passive_with_no_interfaces(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "_hosts", lambda: [])
    controller = live.Live(tmp_path, tmp_path / "exchange")
    off = {"state": "off", "hosts": [], "ai": False}
    assert controller.command({"action": "status"}, lambda: True) == off
    assert controller.command({"action": "start"}, lambda: True) == {**off, "error": "network"}
    assert not list(tmp_path.iterdir())


def test_keep_alive_needs_auth_on_every_request(bridge):
    bridge.command("start")
    c = bridge.client
    c.pair()
    conn = c.connect()
    try:
        sock = conn.sock
        for route in ("status", "list", "files", "status"):
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + c.token}
            conn.request("POST", "/v1/" + route, b'{"kind":"screen"}', headers)
            response = conn.getresponse()
            assert response.status == 200
            assert json.loads(response.read())
            assert conn.sock is sock
        conn.request("POST", "/v1/status", b"{}", {"Content-Type": "application/json"})
        failed = conn.getresponse()
        assert failed.status == 401 and json.loads(failed.read())["error"] == "unauthorized"
    finally:
        conn.close()


def test_oversize_header_rejected_before_accepting_body(bridge):
    bridge.command("start")
    c = bridge.client
    c.pair()
    conn = c.connect()
    try:
        conn.putrequest("PUT", "/v1/upload")
        conn.putheader("Content-Length", str(512 * 1024**2 + 1))
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("X-DM-Name", "YS50eHQ=")
        conn.putheader("Authorization", "Bearer " + c.token)
        conn.endheaders()
        response = conn.getresponse()
        assert response.status == 413 and json.loads(response.read())["error"] == "too_large"
        assert not list((bridge.folder / FROM_PHONE).iterdir())
    finally:
        conn.close()


def test_lock_during_upload_never_publishes_temporary_file(bridge, monkeypatch):
    bridge.command("start")
    c = bridge.client
    c.pair()
    drop = bridge.live.server.drop
    receive = drop.receive

    def intercept(name, stream, size, active):
        class Interrupt:
            def read(self, n):
                chunk = stream.read(n)
                bridge.unlocked = False
                return chunk

        return receive(name, Interrupt(), size, active)

    monkeypatch.setattr(drop, "receive", intercept)
    assert c.call("v1/upload", b"abc", {"X-DM-Name": "YS50eHQ="}) == (423, {"error": "locked"})
    assert not list((bridge.folder / FROM_PHONE).iterdir())
    assert bridge.live.server.closed.is_set()


def test_real_desktop_pin_and_account_change_invalidate_pairing(bridge, tmp_path, monkeypatch):
    from pathlib import Path
    from deskmemory import ask, web
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    desktop = web.Api(bridge.store, tmp_path)
    try:
        desktop.lock.setup("9324", "pin")
        proof = desktop.lock.set_mode("9324", True)["key"]
        phone = desktop.phone()
        assert phone.command({"action": "start"}, "") == {"error": "locked"}
        assert phone.command({"action": "start"}, proof)["state"] == "waiting"
        bridge.client.pair()
        desktop.lock.revoke(proof)
        assert not phone.live.server.active()
        proof = desktop.lock.unlock("9324")["key"]
        assert phone.command({"action": "status"}, proof)["state"] == "off"
        assert phone.command({"action": "start"}, proof)["state"] == "waiting"
        bridge.client.pair()
        (tmp_path / ask.RELAY_TOKEN_FILE).write_bytes(b"different synthetic account")
        assert not phone.live.server.active()
        assert phone.command({"action": "status"}, proof)["state"] == "off"
    finally:
        desktop.stop_phone()


def test_live_progress_and_receipt_only_after_publication(bridge, monkeypatch):
    import threading

    a, c = bridge, bridge.client
    a.command("start")
    server = a.live.server
    name = "报告.pdf"
    headers = {"X-DM-Name": base64.b64encode(name.encode()).decode()}
    notified = []
    a.live.notify = notified.append
    assert c.call("v1/upload", b"x", headers)[0] == 401
    assert server.transfers() == []
    c.pair()
    assert c.call("v1/upload", b"x", {"X-DM-Name": "Li4veA=="})[0] == 400
    assert server.transfers() == []
    assert c.call("v1/upload", b"prev", headers)[0] == 200
    first, = server.transfers()
    assert first["name"] == name and first["state"] == "done"
    assert notified == [name]

    # Keep a real upload in flight after the first block. Its original
    # filename may change on publication when another file already exists.
    paused, resume = threading.Event(), threading.Event()
    original = server.drop.receive

    def intercept(name, stream, size, active):
        class Pause:
            def read(self, n):
                chunk = stream.read(n)
                if not paused.is_set():
                    paused.set()
                    assert resume.wait(4)
                return chunk

        return original(name, Pause(), size, active)

    monkeypatch.setattr(server.drop, "receive", intercept)
    data = b"x" * live.BLOCK * 2
    with ThreadPoolExecutor(1) as workers:
        result = workers.submit(c.call, "v1/upload", data, headers)
        try:
            assert paused.wait(3)
            row, old = server.transfers()
            assert old == first and row["id"] != first["id"]
            assert row == dict(id=row["id"], mode="live", direction="receive", name=name,
                               at=row["at"], progress=.5, state="active")
            assert isinstance(row["at"], float)
            row["state"] = "changed"
            assert server.transfers()[0]["state"] == "active"
            assert notified == [name]
        finally:
            resume.set()
        status, saved = result.result()
    final, old = server.transfers()
    assert status == 200 and saved["name"] == "报告 (1).pdf"
    assert final["id"] == row["id"] and final["state"] == "done" and final["progress"] == 1
    assert final["name"] == saved["name"] and old == first
    assert notified == [name, saved["name"]]
    assert (a.folder / FROM_PHONE / saved["name"]).read_bytes() == data
    assert "transfers" not in c.call("v1/status")[1]
    c.call("v1/disconnect")
    assert server.transfers() == []


def test_live_write_failure_never_shows_done_or_notifies(bridge, monkeypatch):
    from deskmemory import phone_drop

    notices = []
    bridge.live.notify = notices.append
    bridge.command("start")
    bridge.client.pair()
    server = bridge.live.server

    def fail(*args, **kwargs):
        row, = server.transfers()
        assert row["state"] == "active" and row["progress"] < 1
        raise OSError("disk write failed")

    monkeypatch.setattr(phone_drop, "_write_chunk", fail)
    status, _ = bridge.client.call("v1/upload", b"data", {"X-DM-Name": "YS50eHQ="})
    row, = server.transfers()
    assert status == 507 and row["state"] == "failed" and row["progress"] < 1
    assert not notices and not list((bridge.folder / FROM_PHONE).iterdir())


def test_live_receipts_bounded_expiring_and_resilient_to_notification_error(bridge, monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(live, "time", SimpleNamespace(time=lambda: now[0], monotonic=time.monotonic))
    notified = []

    def unavailable(name):
        notified.append(name)
        raise RuntimeError("notifications unavailable")

    bridge.live.notify = unavailable
    bridge.command("start")
    bridge.client.pair()
    server = bridge.live.server
    for i in range(14):
        name = f"empty-{i}.pdf"
        h = {"X-DM-Name": base64.b64encode(name.encode()).decode()}
        assert bridge.client.call("v1/upload", b"", h)[0] == 200
        now[0] += 1
    recent = server.transfers()
    assert len(notified) == 14 and len(recent) == 12
    assert [r["name"] for r in recent] == list(reversed(notified[-12:]))
    assert all(r["state"] == "done" and r["progress"] == 1 for r in recent)
    now[0] += 58
    assert [r["name"] for r in server.transfers()] == [notified[-1]]
    now[0] += 1
    assert not server.transfers()
