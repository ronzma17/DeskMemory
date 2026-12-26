import hashlib
import io
import urllib.error

import pytest

from tools import verify_download as downloads


@pytest.mark.parametrize("platform", ["windows", "arm64", "x86_64"])
def test_only_enable_verified_download(monkeypatch, tmp_path, platform):
    config = tmp_path / "site/config.js"
    config.parent.mkdir()
    original = (downloads.ROOT / "site/config.js").read_text(encoding="utf-8")
    config.write_text(original, encoding="utf-8")
    monkeypatch.setattr(downloads, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["verify_download.py", platform, "8.1.2"])
    names = ["DeskMemory-Setup.exe", "DeskMemory-8.1.2-windows-x64.zip", "DeskMemory-8.1.2.msix"]
    if platform != "windows":
        names = [f"DeskMemory-8.1.2-macos-{platform}.dmg"]
    payload = b"checked"
    sums = "".join(f"{hashlib.sha256(payload).hexdigest()}  {name}\n" for name in names)
    old_name = platform == "windows"           # 1.0.7 and earlier would close for good, see docs/RELEASE.md
    def fake_fetch(url, timeout):
        if url.endswith("/SHA256SUMS.txt") and not old_name:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if url.endswith((".txt", ".sha256")):
            return io.BytesIO(sums.encode())
        assert url.rsplit("/", 1)[1] in names
        return io.BytesIO(payload)
    monkeypatch.setattr(downloads.urllib.request, "urlopen", fake_fetch)
    if old_name:
        with pytest.raises(ValueError, match="Take SHA256SUMS.txt off the release"):
            downloads.main()
        old_name = False
    payload = b"corrupt"
    with pytest.raises(ValueError, match="Checksum mismatch"):
        downloads.main()
    assert config.read_text(encoding="utf-8") == original
    payload = b"checked"
    downloads.main()
    updated = config.read_text(encoding="utf-8")
    assert "/v8.1.2/" + names[0] in updated
    assert [s for s in updated.splitlines() if 'storePublic:' in s] == [s for s in original.splitlines() if 'storePublic:' in s]
    if platform == "windows":
        assert "beta: false" in updated and 'version: "8.1.2"' in updated


def test_releases_from_before_1_0_8_are_checked_with_the_file_they_have(monkeypatch):
    """The website is checked again each time it is published, also while it still offers 1.0.7."""
    names = ["DeskMemory-Setup.exe", "DeskMemory-1.0.7-windows-x64.zip", "DeskMemory-1.0.7.msix"]
    sums = "".join(f"{hashlib.sha256(b'checked').hexdigest()}  {name}\n" for name in names)
    def fake_fetch(url, timeout):
        name = url.rsplit("/", 1)[1]
        if name == "SHA256SUMS.txt":
            return io.BytesIO(sums.encode())
        if name in names:
            return io.BytesIO(b"checked")
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    monkeypatch.setattr(downloads.urllib.request, "urlopen", fake_fetch)
    assert downloads.verify("windows", "1.0.7").endswith("/v1.0.7/DeskMemory-Setup.exe")
