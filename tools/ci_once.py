"""Only for one run on GitHub's machines: the fix for root certificates that this computer doesn't have for Python."""
import hashlib
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
WHO = "this-address-does-not-exist-example"
NAMES = ("GTS Root R1", "GTS Root R4", "GlobalSign Root CA", "USERTrust RSA Certification Authority", "DigiCert TLS RSA4096 Root G5",
         "DigiCert Global Root G2", "ISRG Root X1", "ISRG Root X2")
SITES = ["https://mcp.notion.com/.well-known/oauth-authorization-server", "https://mydeskmemory.com/", "https://api.github.com/zen"]
BAD = ["https://expired.badssl.com/", "https://wrong.host.badssl.com/", "https://self-signed.badssl.com/", "https://untrusted-root.badssl.com/"]


def common(cert):
    subject = dict(x[0] for x in cert["subject"])
    return subject.get("commonName") or subject.get("organizationalUnitName")


def there():
    context = ssl.create_default_context()
    return [(hashlib.sha1(der).hexdigest(), common(cert)) for der, cert in zip(context.get_ca_certs(binary_form=True), context.get_ca_certs()) if common(cert) in NAMES]


def like_a_new_windows():
    for thumb, _ in there():
        for store in ("Root", "AuthRoot"):
            subprocess.run(["certutil", "-delstore", store, thumb], capture_output=True)
    subprocess.run(["reg", "delete", r"HKLM\SOFTWARE\Policies\Microsoft\SystemCertificates\AuthRoot", "/v", "DisableRootAutoUpdate", "/f"], capture_output=True)
    print("root certificates left:", [name for _, name in there()], flush=True)


def try_all(title):
    from deskmemory import mailbox
    from deskmemory.config import DEFAULT_RELAY
    print(f"\n== {title}", flush=True)
    for url in [DEFAULT_RELAY + "/v1/config", *SITES, *BAD]:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "certificate-check/1.0"}), timeout=30) as r:
                print("  ", url.split("/")[2], "=>", r.status, flush=True)
        except Exception as e:
            print("  ", url.split("/")[2], "=>", type(e).__name__, str(e)[:160], flush=True)
    for source, domain in (("gmail", "gmail.com"), ("icloud", "icloud.com"), ("qq", "qq.com"), ("163", "163.com")):
        box = mailbox.Mailbox(source, f"{WHO}@{domain}", "abcdefghijklmnop")
        try:
            box.check()
        except Exception as e:
            print("  ", domain, "=>", type(e).__name__, str(e)[:120], flush=True)
        box.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["now"]:
        try_all("as it is now")
    elif sys.argv[1:] == ["fix"]:
        from deskmemory.__main__ import ask_the_system_about_certificates
        ask_the_system_about_certificates()
        try_all("with the fix")
    else:
        if sys.platform == "win32":
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", "requirements.txt"], check=True)
            like_a_new_windows()
        for how in ("now", "fix"):
            subprocess.run([sys.executable, __file__, how])
        print("\nDONE")
