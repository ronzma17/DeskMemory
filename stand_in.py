"""Answers like GitHub to the app's questions about new versions, on a disposable computer, while the new release is still a draft.
It gives the app exactly what GitHub will say and send once the release is public.

  python stand_in.py <folder for the certificates> <names it stands in for, with commas> <folder with release.json and the files>
"""
import datetime
import json
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

API, WEB, FILES = ALL = ("api.github.com", "github.com", "release-assets.githubusercontent.com")
REPO = "ronzma17/DeskMemory"


def certificates(folder, names):
    """A root of this run and a certificate for those names: root.cer and site.pem."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    root_key, key = (rsa.generate_private_key(65537, 2048) for _ in range(2))
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test root of this run")])

    def certificate(subject, public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(root_name).public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30)))
    root = (certificate(root_name, root_key.public_key()).add_extension(x509.BasicConstraints(True, None), True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), False).sign(root_key, hashes.SHA256()))
    site = (certificate(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, WEB)]), key.public_key()).add_extension(x509.BasicConstraints(False, None), True)
            .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), False).sign(root_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (folder / "root.cer").write_bytes(root.public_bytes(pem))
    (folder / "site.pem").write_bytes(site.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))


def as_public(release):
    """What GitHub will say about this draft when it is published."""
    web, tag = f"https://{WEB}/{REPO}/releases", release["tag_name"]
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {**release, "draft": False, "html_url": f"{web}/tag/{tag}", "published_at": release.get("published_at") or now,
            "assets": [{**a, "browser_download_url": f"{web}/download/{tag}/{a['name']}"} for a in release["assets"]]}


def server(folder, names, packages, port=443):
    release = as_public(json.loads((packages / "release.json").read_text("utf-8")))
    here = {a["name"]: packages / a["name"] for a in release["assets"] if (packages / a["name"]).is_file()}
    api, download = f"/repos/{REPO}/releases", f"/{REPO}/releases/download/{release['tag_name']}/"

    class GitHub(BaseHTTPRequestHandler):
        def do_GET(self):                                                  # noqa: N802
            host, name = self.headers.get("Host", "").split(":")[0], self.path.rsplit("/", 1)[-1]
            code, body, more = 404, b"{}", {}
            if host == API and self.path == api + "/latest":               # what Windows asks for: one release
                code, body = 200, json.dumps(release).encode()
            elif host == API and self.path.startswith(api + "?"):          # the Mac and the test versions: a list
                code, body = 200, json.dumps([release]).encode()
            elif host == WEB and self.path == download + name and name in here:
                code, more = 302, {"Location": f"https://{FILES}/{name}"}
            elif host == FILES and name in here:
                code, body = 200, here[name].read_bytes()
            self.send_response(code)
            for k, v in {**more, "Content-Length": str(len(body))}.items():
                self.send_header(k, v)
            self.end_headers()
            for i in range(0, len(body), 1 << 20):                         # about as fast as at home
                self.wfile.write(body[i:i + (1 << 20)])
                time.sleep(.05)
            print(code, host, self.path, "|", self.headers.get("User-Agent", ""), flush=True)

        def log_message(self, *a):
            pass

    done = ThreadingHTTPServer(("127.0.0.1", port), GitHub)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "site.pem")
    done.socket = context.wrap_socket(done.socket, server_side=True, do_handshake_on_connect=False)
    print("stands in for", ", ".join(names), "with", release["tag_name"], sorted(here), flush=True)
    return done


if __name__ == "__main__":
    where, who, what = Path(sys.argv[1]), sys.argv[2].split(","), Path(sys.argv[3])
    server(where, who, what).serve_forever()
