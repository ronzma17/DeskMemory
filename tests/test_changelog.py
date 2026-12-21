"""The update log and the "newer version?" check (12-08)."""
from deskmemory import __version__, changelog
from deskmemory.store import Store


def test_log_starts_with_this_version_in_three_languages():
    top = changelog.CHANGES[0]
    assert top["version"] == __version__                       # forgot to add the log entry?
    for e in changelog.CHANGES:
        assert set(e["items"]) == {"en", "zh-Hans", "zh-Hant"}
        assert len({len(v) for v in e["items"].values()}) == 1   # same number of lines in each


def test_versions_compare_as_numbers():
    assert changelog.is_newer("0.10.0", "0.9.9") and changelog.is_newer("v1.0", "0.9")
    assert not changelog.is_newer("0.2.0", "0.2.0") and not changelog.is_newer("0.1.9", "0.2.0")


def test_check_asks_github_once_a_day(tmp_path):
    store, calls = Store(tmp_path / "db.sqlite"), []
    def fake():
        calls.append(1); return {"latest": "9.0.0", "url": "u", "notes": "n", "date": "2027-01-01"}
    r = changelog.check(store, fetch=fake)
    assert r["newer"] and r["latest"] == "9.0.0" and r["current"] == __version__
    changelog.check(store, fetch=fake)                         # cached: GitHub not asked again
    assert len(calls) == 1
    changelog.check(store, force=True, fetch=fake)             # the button: always asks
    assert len(calls) == 2


def test_check_survives_being_offline(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    def boom(): raise OSError("offline")
    r = changelog.check(store, force=True, fetch=boom)
    assert r["error"] and r["newer"] is False


def test_beta_versions_sit_between_releases():
    """12-14: 0.2.0 < 0.3.0-beta.1 < 0.3.0-beta.2 < 0.3.0."""
    assert changelog.is_newer("0.3.0-beta.1", "0.2.0")
    assert changelog.is_newer("0.3.0-beta.2", "0.3.0-beta.1")
    assert changelog.is_newer("0.3.0", "0.3.0-beta.2")
    assert not changelog.is_newer("0.3.0-beta.9", "0.3.0")
    assert changelog.is_beta("v0.3.0-beta.1") and not changelog.is_beta("0.3.0")


def test_the_beta_channel_picks_the_highest_release_including_test_versions():
    rel = [{"tag_name": "v0.3.0-beta.2", "prerelease": True}, {"tag_name": "v0.2.1"},
           {"tag_name": "v0.4.0-beta.1", "draft": True}, {"tag_name": "v0.3.0-beta.10", "prerelease": True}]
    assert changelog.newest_release(rel)["tag_name"] == "v0.3.0-beta.10"


def test_switching_channel_asks_github_again(tmp_path):
    store, calls = Store(tmp_path / "db.sqlite"), []
    def fake(beta=False):
        calls.append(beta); return {"latest": "9.0.0-beta.1" if beta else "9.0.0"}
    assert changelog.check(store, fetch=fake)["latest"] == "9.0.0"
    r = changelog.check(store, fetch=fake, beta=True)            # not the stable answer from the cache
    assert r["latest"] == "9.0.0-beta.1" and r["beta_channel"] and calls == [False, True]


def test_direct_installer_is_release_and_platform_specific(tmp_path, monkeypatch):
    store = Store(tmp_path / "db.sqlite")
    base = changelog.REPO_URL + "/releases/download/v9.9.9/"
    win = "DeskMemory-9.9.9-windows-x64-Setup.exe"
    mac = "DeskMemory-9.9.9-macos-arm64.dmg"
    rel = {"tag_name": "v9.9.9", "assets": [
        {"name": name, "browser_download_url": base + name} for name in
        (win, mac, "DeskMemory-9.9.9-windows-x64.zip", "SHA256SUMS.txt")]}
    monkeypatch.setattr(changelog.sys, "platform", "win32")
    monkeypatch.setattr(changelog.platform, "machine", lambda: "arm64")
    assert changelog.release_asset(rel)["installer_url"] == base + win
    rel["assets"][0]["browser_download_url"] = "https://example.com/" + win
    assert "installer_url" not in changelog.release_asset(rel)
    for url in ("https://example.com/" + win, base + mac, base + "../" + win, base + win):
        result = changelog.check(store, force=True, fetch=lambda: {"latest": "9.9.9", "installer_url": url})
        assert ("installer_url" in result) == (url == base + win)
    monkeypatch.setattr(changelog.sys, "platform", "darwin")
    assert changelog.release_asset(rel)["installer_url"] == base + mac
    assert "installer_url" not in changelog.check(
        store, force=True, fetch=lambda: {"latest": "9.9.9", "installer_url": base + win})
