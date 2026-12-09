"""One-click update (12-08): download with progress, check the SHA-256, unpack safely."""
import hashlib
import io
import time
import zipfile

import pytest

from deskmemory import updater


def make_zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


class Resp(io.BytesIO):
    def __init__(self, data):
        super().__init__(data); self.headers = {"Content-Length": str(len(data))}
    def __enter__(self): return self
    def __exit__(self, *a): self.close()


def serve(monkeypatch, zip_bytes, sums_text):
    def urlopen(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        return Resp(sums_text.encode() if url.endswith("SHA256SUMS.txt") else zip_bytes)
    monkeypatch.setattr(updater.urllib.request, "urlopen", urlopen)


INFO = {"latest": "9.9.9", "zip_url": "https://github.com/x/y/releases/download/v9.9.9/DeskMemory-9.9.9-windows-x64.zip",
        "sums_url": "https://github.com/x/y/releases/download/v9.9.9/SHA256SUMS.txt"}


def wait(u):
    for _ in range(200):
        if u.snapshot()["phase"] in ("ready", "error"):
            return u.snapshot()
        time.sleep(0.02)
    return u.snapshot()


def test_downloads_checks_and_unpacks(tmp_path, monkeypatch):
    z = make_zip({"DeskMemory/DeskMemory.exe": b"new", "DeskMemory/_internal/a.dll": b"x"})
    serve(monkeypatch, z, f"{hashlib.sha256(z).hexdigest()}  DeskMemory-9.9.9-windows-x64.zip\n")
    u = updater.Updater(tmp_path)
    u.start(INFO)
    st = wait(u)
    assert st["phase"] == "ready" and st["done"] == st["total"] == len(z)
    assert (u.staged / "DeskMemory.exe").read_bytes() == b"new"


def test_a_changed_download_is_never_installed(tmp_path, monkeypatch):
    z = make_zip({"DeskMemory/DeskMemory.exe": b"evil"})
    serve(monkeypatch, z, "0" * 64 + "  DeskMemory-9.9.9-windows-x64.zip\n")
    u = updater.Updater(tmp_path)
    u.start(INFO)
    assert wait(u)["phase"] == "error" and u.staged is None


def test_zip_with_dotdot_paths_is_refused(tmp_path, monkeypatch):
    z = make_zip({"../../evil.exe": b"x", "DeskMemory/DeskMemory.exe": b"new"})
    serve(monkeypatch, z, f"{hashlib.sha256(z).hexdigest()}  DeskMemory-9.9.9-windows-x64.zip\n")
    u = updater.Updater(tmp_path)
    u.start(INFO)
    assert wait(u)["phase"] == "error" and not (tmp_path.parent / "evil.exe").exists()


def test_only_github_downloads(tmp_path):
    with pytest.raises(RuntimeError):
        updater._check_url("https://evil.example.com/DeskMemory.zip")
    with pytest.raises(RuntimeError):
        updater._check_url("http://github.com/x.zip")                  # not https
    updater._check_url("https://github.com/ronzma17/DeskMemory/releases/download/v1/x.zip")
    assert updater.expected_sum("abc  a.zip\ndef *b.zip\n", "b.zip") == "def"


def test_preview_walks_the_bar_without_downloading(tmp_path):
    u = updater.Updater(tmp_path)
    u.start({"latest": "9.9.9"}, preview=True)
    for _ in range(100):
        if u.snapshot()["phase"] == "ready":
            break
        time.sleep(0.1)
    assert u.snapshot()["phase"] == "ready"
    assert u.install(lambda: None)["phase"] == "installing"            # preview: nothing really runs


def test_installs_by_itself_when_ready_even_with_the_window_closed(tmp_path, monkeypatch):
    """12-08: the tray finishes the update; nobody has to press anything after "Update now"."""
    z = make_zip({"DeskMemory/DeskMemory.exe": b"new"})
    serve(monkeypatch, z, f"{hashlib.sha256(z).hexdigest()}  DeskMemory-9.9.9-windows-x64.zip\n")
    monkeypatch.setattr(updater, "READY_PAUSE", 0)
    called = []
    u = updater.Updater(tmp_path)
    u.start(INFO, on_ready=lambda: called.append(u.snapshot()["phase"]))
    for _ in range(200):
        if called:
            break
        time.sleep(0.02)
    assert called == ["ready"]
