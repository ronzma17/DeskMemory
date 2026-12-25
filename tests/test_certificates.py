"""Windows and macOS decide whether a server is who it says it is (deskmemory/__main__.py)."""
import ipaddress
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from ssl import SSLContext            # Python's own, for the server

import pytest
import truststore
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from deskmemory import __main__ as app


@pytest.fixture
def asked():
    app.ask_the_system_about_certificates()
    yield
    truststore.extract_from_ssl()


def test_every_command_asks_the_system():
    code = """if True:
        import ssl, sys
        from deskmemory.__main__ import main
        try:
            main(["--help"])
        except SystemExit:
            pass
        import truststore
        sys.exit(ssl.SSLContext is not truststore.SSLContext)"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).parents[1], stdout=subprocess.DEVNULL, timeout=60)


def test_a_server_that_nobody_vouches_for_is_refused(asked, tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]), datetime.now(timezone.utc)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
            .sign(key, hashes.SHA256()))
    (tmp_path / "both.pem").write_bytes(made.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    reached = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):                                                                    # noqa: N802
            reached.append(self.path)
            self.send_response(204)
            self.end_headers()

    class Server(HTTPServer):
        def handle_error(self, request, client_address):
            pass                                               # the visitor leaves in the middle of the greeting

    server = Server(("127.0.0.1", 0), Site)
    mine = SSLContext(ssl.PROTOCOL_TLS_SERVER)
    mine.load_cert_chain(tmp_path / "both.pem")
    server.socket = mine.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with pytest.raises(urllib.error.URLError) as e:
            urllib.request.urlopen(f"https://localhost:{server.server_address[1]}/", timeout=20)
        assert isinstance(e.value.reason, ssl.SSLCertVerificationError)
        assert not reached
    finally:
        server.shutdown()
        server.server_close()


def test_the_source_still_starts_without_it_but_a_package_does_not(monkeypatch):
    monkeypatch.setitem(sys.modules, "truststore", None)
    app.ask_the_system_about_certificates()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(ImportError):
        app.ask_the_system_about_certificates()
