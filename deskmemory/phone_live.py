"""Optional, one-phone HTTPS reader. No listener until an unlocked desktop asks for one.

The QR pins a per-start certificate and contains a one-use invitation. Neither
the desktop web session nor any decryption keys cross this boundary. No web UI,
generic API forwarding, discovery broadcast, persisted token or request log.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import ipaddress
import json
import secrets
import socket
import ssl
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Callable

from .phone_drop import BLOCK, MAX_BYTES, Drop, _name

TAIL = ipaddress.IPv4Network("100.64.0.0/10")
INVITE_SECONDS = 180
SESSION_SECONDS = 7 * 86400
RECEIPT_SECONDS = 60


def _tail(ip):
    try:
        return ipaddress.IPv4Address(ip) in TAIL
    except ValueError:
        return False


def _hosts():
    import psutil
    # Carrier NAT uses this range too. Do not offer ordinary Wi-Fi or Ethernet.
    try:
        adapters = psutil.net_if_addrs()
    except (OSError, psutil.Error):
        return []  # Offline sync must work even without network permissions.
    return sorted({a.address for name, addresses in adapters.items()
                   if name.lower().startswith(("tailscale", "utun"))
                   for a in addresses if a.family == socket.AF_INET and _tail(a.address)})


def _tls(host):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DeskMemory")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=8))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .sign(key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    pem = serialization.Encoding.PEM
    # SSLContext requires a path. The private staging directory is removed
    # before listening. Encrypt the temporary key even in case of a crash.
    password = secrets.token_bytes(32).hex().encode()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "identity.pem"
        path.write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                           serialization.BestAvailableEncryption(password))
                         + cert.public_bytes(pem))
        context.load_cert_chain(path, password=password)
    return context, cert.fingerprint(hashes.SHA256()).hex()


def _qr(payload):
    import qrcode
    out = io.BytesIO()
    qrcode.make(json.dumps(payload, separators=(",", ":")), box_size=6).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


class _Server(ThreadingHTTPServer):
    timeout = 1.0
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, host, data_dir, folder, ai, active, notify=None):
        from .phone_records import PhoneRecords
        self.records = PhoneRecords(data_dir)
        self.drop = Drop(folder)
        self.ai = ai
        self.allowed = active
        self.closed = threading.Event()
        self.mu = threading.Lock()
        self.notify = notify
        self._receiving = {}  # bounded by the two transfer slots
        self._recent = deque(maxlen=12)
        self.workers = threading.BoundedSemaphore(8)
        self.gates = {key: threading.BoundedSemaphore(n)
                      for key, n in (("transfer", 2), ("image", 2), ("ask", 1), ("read", 3))}
        self.peer = self.digest = None
        self.code = secrets.token_urlsafe(32)
        self.context, pin = _tls(host)
        super().__init__((host, 0), _Handler, bind_and_activate=False)
        try:
            self.server_bind()
            self.qr = _qr(dict(v=1, host=host, port=self.server_port, pin=pin, code=self.code))
            self.expires = time.time() + INVITE_SECONDS
            self.server_activate()
        except Exception:
            self.server_close()
            raise

    def server_bind(self):
        # Do not do HTTPServer's reverse DNS lookup of the private IP.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def active(self):
        if self.closed.is_set():
            return False
        try:
            if time.time() < self.expires and self.allowed() and not self.closed.is_set():
                return True
        except Exception:
            pass
        self.revoke()
        return False

    def revoke(self):
        self.closed.set()
        with self.mu:
            self.qr = self.code = self.digest = self.peer = None
            self.notify = None
            self._receiving.clear()
            self._recent.clear()

    def _expire_receipts(self):
        cutoff = time.time() - RECEIPT_SECONDS
        while self._recent and self._recent[-1]["at"] <= cutoff:
            self._recent.pop()

    def transfers(self):
        """Only the unlocked local desktop may see these short-lived receipts."""
        if not self.active():
            return []
        with self.mu:
            if self.closed.is_set() or not self.peer:
                return []
            self._expire_receipts()
            return [row.copy() for row in (*reversed(self._receiving.values()), *self._recent)]

    def receive(self, name, stream, size, active):
        ident = secrets.token_hex(16)
        row = dict(id=ident, mode="live", direction="receive", name=_name(name),
                   progress=0., state="active", at=time.time())
        with self.mu:
            if self.closed.is_set() or not self.peer:
                raise PermissionError
            self._receiving[ident] = row

        class Reader:
            read_bytes = 0

            def read(reader, count):
                data = stream.read(count)
                reader.read_bytes += len(data)
                with self.mu:
                    # The last bytes still need to be flushed and published.
                    row.update(progress=min(.99, reader.read_bytes / max(size, 1)), at=time.time())
                return data

        result = None
        try:
            result = self.drop.receive(row["name"], Reader(), size, active)
        finally:
            with self.mu:
                notify = self.notify
                if self._receiving.pop(ident, None) is not None and not self.closed.is_set():
                    row.update(state="failed", at=time.time())
                    if result is not None:
                        row.update(state="done", progress=1., name=result["name"])
                    self._recent.appendleft(row)
        if notify and self.active():
            try:
                notify(result["name"])
            except Exception:
                pass  # A tray failure cannot undo a published file.
        return result

    def run(self):
        try:
            with self:
                while self.active():
                    self.handle_request()
                    if self._recent:
                        with self.mu:
                            self._expire_receipts()
        finally:
            self.revoke()

    def verify_request(self, request, client_address):
        return _tail(client_address[0]) and (not self.peer or client_address[0] == self.peer)

    def process_request(self, request, client_address):
        if not self.workers.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            # A slow handshake must not block accept or the revocation loop.
            request.settimeout(5)
            with self.context.wrap_socket(request, server_side=True) as secured:
                secured.settimeout(20)
                self.finish_request(secured, client_address)
                # A client may still be sending its body when we reject a
                # request. Send TLS close_notify before dropping the socket so
                # a TCP reset cannot discard a short auth/error response.
                secured.settimeout(.2)
                secured.unwrap().close()
        except Exception:
            pass  # includes invalid handshakes and dropped clients
        finally:
            request.close()
            self.workers.release()

    def handle_error(self, request, client_address):
        pass

    def session(self):
        now = datetime.now().astimezone()
        return dict(name=socket.gethostname(), ai=self.ai, today=now.date().isoformat(),
                    maxBytes=MAX_BYTES, expires=self.expires, tzOffset=int(now.utcoffset().total_seconds()))

    def pair(self, peer, code):
        with self.mu:
            if (self.closed.is_set() or not self.code or not isinstance(code, str)
                    or not code.isascii() or not hmac.compare_digest(self.code, code)
                    or time.time() >= self.expires):
                return None
            self.qr = self.code = None
            self.peer = peer
            token = secrets.token_urlsafe(32)
            self.digest = hashlib.sha256(("Bearer " + token).encode()).digest()
            self.expires = time.time() + SESSION_SECONDS
            return dict(token=token, session=self.session())

    def authorized(self, peer, header):
        with self.mu:
            return (self.peer == peer and self.digest is not None and header.isascii()
                    and hmac.compare_digest(self.digest, hashlib.sha256(header.encode()).digest()))


_ROUTES = {"list": "read", "detail": "read", "files": "read", "image": "image",
           "download": "transfer", "upload": "transfer", "ask": "ask",
           "pair": "", "status": "", "disconnect": ""}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def handle_one_request(self):
        self.started = False
        self.reusable = False
        super().handle_one_request()

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._error(code, "invalid")

    def _headers(self, status, mime, length):
        self.started = True
        self.close_connection = not (self.reusable and status == 200)
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        else:
            self.connection.settimeout(15 if length > BLOCK else 8)
        self.end_headers()

    def _bytes(self, raw, mime, status=200):
        self._headers(status, mime, len(raw))
        view = memoryview(raw)
        for offset in range(0, len(raw), BLOCK):
            if offset and not self.server.active():
                self.close_connection = True
                return
            self.wfile.write(view[offset:offset+BLOCK])

    def _json(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        self._bytes(raw, "application/json", status)

    def _error(self, status, code):
        self.close_connection = True
        if not self.started:
            self._json({"error": code}, status)

    def _request(self):
        s = self.server
        route = self.path.removeprefix("/v1/")
        peer = self.client_address[0]
        if (self.path != "/v1/" + route or route not in _ROUTES
                or (self.command == "PUT") != (route == "upload")
                or self.headers.get_all("Host") != [f"{s.server_name}:{s.server_port}"]
                or "Origin" in self.headers or "Transfer-Encoding" in self.headers):
            return self._error(400, "invalid")
        if not s.active():
            return self._error(423, "locked")
        if route != "pair" and (len(self.headers.get_all("Authorization", [])) != 1
                                or not s.authorized(peer, self.headers["Authorization"])):
            return self._error(401, "unauthorized")
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit():
            return self._error(400, "invalid")
        size = int(sizes[0])
        upload = route == "upload"
        if size > (MAX_BYTES if upload else 32768):
            return self._error(413, "too_large")
        expected = "application/octet-stream" if upload else "application/json"
        if self.headers.get_content_type() != expected:
            return self._error(415, "invalid")
        if upload:
            if len(self.headers.get_all("X-DM-Name", [])) != 1:
                return self._error(400, "invalid")
            body = {}
            self.connection.settimeout(20)
        else:
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self._error(400, "invalid")
            body = json.loads(raw.decode())
        if not isinstance(body, dict):
            return self._error(400, "invalid")
        if not s.active():
            return self._error(423, "locked")
        if route == "pair":
            result = s.pair(peer, body.get("code"))
            return self._json(result) if result else self._error(401, "unauthorized")
        if route == "disconnect":
            s.revoke()
            return self._json({})
        # Reuse TLS for a page of thumbnails without reusing authentication.
        self.reusable = not self.close_connection and route in ("list", "detail", "image", "status", "files")
        if route == "status":
            return self._json(s.session())
        gate = s.gates[_ROUTES[route]]
        if not gate.acquire(timeout=.4 if route in ("image", "list", "detail") else 0):
            return self._error(503, "busy")
        try:
            self._serve(route, body, size)
        finally:
            gate.release()

    def _serve(self, route, body, size):
        s = self.server
        kind, record = body.get("kind"), body.get("id")
        deadline = time.monotonic() + 1800

        def active():
            return time.monotonic() < deadline and s.active()

        if not active():
            return self._error(423, "locked")
        if route == "list":
            result = s.records.list(kind, body.get("q", ""), body.get("day", ""), body.get("cursor", ""))
        elif route == "detail":
            result = s.records.detail(kind, record)
        elif route == "image":
            if type(body.get("thumb")) is not bool:
                return self._error(400, "invalid")
            mime, raw = s.records.image(kind, record, body["thumb"])
            if not active():
                return self._error(423, "locked")
            return self._bytes(raw, mime)
        elif route == "ask":
            if not s.ai:
                return self._error(403, "ai_disabled")
            from .phone_ask import ask
            result = ask(s.records.data_dir, body.get("question"), active=active)
        elif route == "files":
            result = {"files": s.drop.files()}
        elif route == "download":
            f, length = s.drop.open(record)
            with f:
                self.connection.settimeout(20)
                if not active():
                    return self._error(423, "locked")
                self._headers(200, "application/octet-stream", length)
                while length and active():
                    chunk = f.read(min(BLOCK, length))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    length -= len(chunk)
            return
        elif route == "upload":
            name = base64.b64decode(self.headers.get("X-DM-Name", ""), validate=True).decode()
            result = s.receive(name, self.rfile, size, active)
        else:
            return self._error(400, "invalid")
        if not active():
            return self._error(423, "locked")
        return self._json(result, 400 if result.get("error") else 200)

    def do_POST(self):
        try:
            self._request()
        except (TimeoutError, ConnectionError):
            self._error(503, "busy")
        except KeyError:
            self._error(404, "missing")
        except (ValueError, TypeError, OverflowError, RecursionError):
            self._error(400, "invalid")
        except PermissionError:
            self._error(423, "locked")
        except OSError:
            self._error(507, "storage")
        except Exception:
            self._error(503, "unavailable")

    do_PUT = do_POST


class Live:
    """Desktop controller. One explicit invitation or connected iPhone at a time."""

    def __init__(self, data_dir: Path, folder: Path):
        self.data_dir, self.folder = data_dir, folder
        self.mu = threading.RLock()
        self.server = None
        self.notify = lambda name: None

    def stop(self):
        with self.mu:
            if self.server:
                self.server.revoke()
                self.server = None

    def command(self, body: dict, active: Callable[[], bool]) -> dict:
        with self.mu:
            action = body.get("action")
            if action == "stop":
                self.stop()
            try:
                if self.server and not self.server.active():
                    self.stop()
                if not active():
                    self.stop()
                    return dict(state="off", hosts=[], ai=False, error="locked")
                hosts = [self.server.server_name] if self.server else _hosts()
                result = dict(state="off", hosts=hosts, ai=False)
                if action == "start" and self.server:
                    result["error"] = "busy"
                elif action == "start":
                    host = body.get("host") or next(iter(hosts), None)
                    if host not in hosts or not _tail(host):
                        return {**result, "error": "network"}
                    self.server = _Server(host, self.data_dir, self.folder, body.get("ai") is True,
                                          active, lambda name: self.notify(name))
                    if not self.server.active():
                        self.server.server_close()
                        self.stop()
                        return {**result, "error": "locked"}
                    threading.Thread(target=self.server.run, name="PhoneLive", daemon=True).start()
                if self.server:
                    with self.server.mu:
                        s = self.server
                        result.update(state="connected" if s.peer else "waiting", host=s.server_name,
                                      ai=s.ai, expires=s.expires)
                        if s.qr:
                            result["qr"] = s.qr
                return result
            except Exception:
                self.stop()
                return dict(state="off", hosts=[], ai=False, error="unavailable")
