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
        return Resp(sums_text.encode() if url.endswith(("SHA256SUMS.txt", ".sha256")) else zip_bytes)
    monkeypatch.setattr(updater.urllib.request, "urlopen", urlopen)


INFO = {"latest": "9.9.9", "zip_url": "https://github.com/ronzma17/DeskMemory/releases/download/v9.9.9/DeskMemory-9.9.9-windows-x64.zip",
        "sums_url": "https://github.com/ronzma17/DeskMemory/releases/download/v9.9.9/SHA256SUMS.txt"}


def wait(u):
    for _ in range(200):
        if u.snapshot()["phase"] in ("ready", "error"):
            return u.snapshot()
        time.sleep(0.02)
    return u.snapshot()


@pytest.mark.parametrize("sums", [INFO["sums_url"], INFO["zip_url"] + ".sha256"])
def test_downloads_checks_and_unpacks(tmp_path, monkeypatch, sums):
    z = make_zip({"DeskMemory/DeskMemory.exe": b"new", "DeskMemory/_internal/a.dll": b"x"})
    serve(monkeypatch, z, f"{hashlib.sha256(z).hexdigest()}  DeskMemory-9.9.9-windows-x64.zip\n")
    u = updater.Updater(tmp_path)
    u.start({**INFO, "sums_url": sums})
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


def test_staging_is_idempotent_and_never_restarts(tmp_path, monkeypatch):
    data = make_zip({"DeskMemory/DeskMemory.exe": b"new"})
    serve(monkeypatch, data, f"{hashlib.sha256(data).hexdigest()}  DeskMemory-9.9.9-windows-x64.zip")
    u = updater.Updater(tmp_path)
    monkeypatch.setattr(u, "install", lambda *a: pytest.fail("unexpected install"))
    u.start(INFO)
    assert wait(u)["phase"] == "ready"
    assert u.start(INFO)["phase"] == "ready"


def test_release_routes_are_isolated(monkeypatch):
    from deskmemory import changelog as c
    def release(*names):
        return {"tag_name": "v9.9.9", "assets": [
            {"name": n, "browser_download_url": f"{c.REPO_URL}/releases/download/v9.9.9/{n}"}
            for n in names]}
    dmg = "DeskMemory-9.9.9-macos-arm64.dmg"
    win = "DeskMemory-9.9.9-windows-x64.zip"
    both = release(dmg, dmg + ".sha256", win, "SHA256SUMS.txt")
    monkeypatch.setattr(c.sys, "platform", "darwin")
    monkeypatch.setattr(c.platform, "machine", lambda: "arm64")
    assert c.release_asset(both)["dmg_url"].endswith(dmg)
    assert c.release_asset(both)["sums_url"].endswith(dmg + ".sha256")
    assert not c.release_asset(release(win, "DeskMemory-9.9.9-arm64-local.zip"))
    monkeypatch.setattr(c.platform, "machine", lambda: "x86_64")
    assert not c.release_asset(both)
    monkeypatch.setattr(c.sys, "platform", "win32")
    assert c.release_asset(both)["zip_url"].endswith(win)
    assert c.release_asset(both)["sums_url"].endswith("/SHA256SUMS.txt")
    for names in ([win, win + ".sha256"], [win, "SHA256SUMS.txt", win + ".sha256"]):      # since 1.0.8
        assert c.release_asset(release(*names))["sums_url"].endswith(win + ".sha256")
    assert "sums_url" not in c.release_asset(release(win))
    assert not c.release_asset(release(dmg))


def test_download_switch_and_explicit_install(tmp_path, monkeypatch):
    from deskmemory import changelog, packaged
    from test_forget import api_of
    api = api_of(tmp_path)
    u = api._updater()
    monkeypatch.setattr(u, "can_self_update", lambda: True)
    monkeypatch.setattr(changelog, "check", lambda *a, **kw: dict(INFO, newer=True))
    calls = []
    monkeypatch.setattr(u, "start", lambda info: calls.append("download") or u.snapshot())
    api.set_flag({"name": "upd_download", "value": "0"})
    api.background_update()
    assert not calls
    api.update_start()
    assert calls == ["download"]
    api.set_flag({"name": "upd_download", "value": "1"})
    api.background_update()
    assert calls == ["download", "download"]
    api.set_flag({"name": "upd_auto", "value": "0"})
    assert api.update_check() == {"off": True}
    monkeypatch.setattr(packaged, "is_packaged", lambda: True)
    api.background_update()
    assert api.update_start()["store"] and len(calls) == 2


def test_quit_and_restart_are_different(tmp_path, monkeypatch):
    from deskmemory import jobs
    from test_forget import api_of
    api = api_of(tmp_path)
    u = api._updater()
    calls = []
    monkeypatch.setattr(u, "install", lambda q, restart=True: calls.append(restart) or u.snapshot())
    api.update_on_exit()
    assert not calls
    u._set(phase="ready")
    with jobs.heavy("backup"):
        api.update_on_exit()
        assert not calls
    api.update_on_exit()
    api.update_install()
    assert calls == [False, True]


def test_mac_detaches_and_rejects_wrong_signature(tmp_path, monkeypatch):
    u = updater.Updater(tmp_path)
    u._team = "1234567890"
    cmds = []
    def fake(args, **kw):
        cmds.append(args)
        if args[0].endswith("hdiutil") and args[1] == "attach":
            (tmp_path / "volume/DeskMemory.app").mkdir()
        if args[0].endswith("ditto"):
            exe = tmp_path / "DeskMemory.app/Contents/MacOS/DeskMemory"
            exe.parent.mkdir(parents=True)
            exe.touch()
        if args[0].endswith("codesign"):
            raise updater.subprocess.CalledProcessError(1, args)
    monkeypatch.setattr(updater.subprocess, "run", fake)
    with pytest.raises(updater.subprocess.CalledProcessError):
        u._stage_mac(tmp_path / "release.dmg", tmp_path)
    assert cmds[2][1] == "detach"
    assert "1234567890" in " ".join(cmds[3])
    assert u.snapshot()["phase"] != "ready"


def test_mac_quit_swap_without_reopening(tmp_path):
    if updater.os.name != "posix":
        pytest.skip("requires POSIX shell")
    old, new = tmp_path / "Desk Memory.app", tmp_path / "new.app"
    old.mkdir()
    new.mkdir()
    (new / "version").write_text("new")
    updater.subprocess.run(["/bin/sh", "-c", updater.APPLY_MAC, "test",
                            str(old), str(new), "no", "99999999"], check=True, timeout=4)
    assert (old / "version").read_text() == "new"
    assert not new.exists()


def test_leaving_beta_drops_pending_install(tmp_path):
    from test_forget import api_of
    api = api_of(tmp_path)
    u = api._updater()
    api._last_update = {"latest": "9.9.9-beta.1"}
    u._set(phase="ready", version="9.9.9-beta.1")
    u.staged = tmp_path / "example"
    u.staged.mkdir()
    api.set_flag({"name": "upd_beta", "value": "0"})
    assert u.snapshot()["phase"] == "idle" and u.staged is None
    assert api._last_update is None
    u._set(phase="ready", version="9.9.9")
    u.leave_beta()
    assert u.snapshot()["phase"] == "ready"


def test_cached_foreign_release_is_refused(tmp_path, monkeypatch):
    u = updater.Updater(tmp_path)
    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected download"))
    u.start({k: v.replace("ronzma17/DeskMemory", "another/project") for k, v in INFO.items()})
    assert wait(u)["error"] == "unexpected release source"


@pytest.mark.parametrize("manual", [False, True])
def test_busy_download_resumes_once_and_only_stages(tmp_path, monkeypatch, manual):
    from deskmemory import changelog
    from test_forget import api_of

    api = api_of(tmp_path)
    u = api._updater()
    monkeypatch.setattr(u, "can_self_update", lambda: True)
    monkeypatch.setattr(changelog, "check", lambda *a, **kw: dict(INFO, newer=True))
    calls = []

    def stage(info):
        calls.append(info["latest"])
        u._set(phase="ready", version=info["latest"])
        return u.snapshot()

    monkeypatch.setattr(u, "start", stage)
    monkeypatch.setattr(u, "install", lambda *a, **kw: pytest.fail("unexpected restart"))
    api._restore = {"running": True, "step": "google"}
    if manual:
        api.set_flag({"name": "upd_download", "value": "0"})
    assert api.update_check()["self_update"]
    if manual:
        assert api.update_progress()["phase"] == "idle"
        assert api.update_start()["phase"] == "deferred"
    state = api.update_progress()
    assert state["phase"] == "deferred" and state["waiting"] == "google"
    assert api.background_update() and not calls
    api._restore["running"] = False
    api.background_update()
    api.background_update()
    assert calls == [INFO["latest"]]
    assert api.update_progress()["phase"] == "ready"


@pytest.mark.parametrize("flag", ["upd_auto", "upd_download", "upd_beta"])
def test_opt_out_clears_queued_automatic_download(tmp_path, monkeypatch, flag):
    from deskmemory import changelog
    from test_forget import api_of

    api = api_of(tmp_path)
    u = api._updater()
    monkeypatch.setattr(u, "can_self_update", lambda: True)
    monkeypatch.setattr(changelog, "check", lambda *a, **kw: dict(INFO, newer=True))
    monkeypatch.setattr(u, "start", lambda *a: pytest.fail("unwanted download"))
    api._cloud = {"running": True, "kind": "sync"}
    api.update_check()
    assert api.update_progress()["phase"] == "deferred"
    api.set_flag({"name": flag, "value": "0"})
    assert api.update_progress()["phase"] == "idle"


def test_update_reasons_and_no_automatic_download_of_unverified_asset(tmp_path, monkeypatch):
    from deskmemory import changelog
    from test_forget import api_of

    api = api_of(tmp_path)
    u = api._updater()
    monkeypatch.setattr(u, "start", lambda *a: pytest.fail("automatic update not allowed"))
    monkeypatch.setattr(changelog, "check", lambda *a, **kw: dict(INFO, newer=True, sums_url=""))
    monkeypatch.setattr(u, "block_reason", lambda: "permission")
    assert api.changelog()["update_block"] == "permission"
    assert api.update_check()["update_block"] == "permission"
    monkeypatch.setattr(u, "block_reason", lambda: "")
    assert api.update_check()["update_block"] == "asset"
    assert api.update_start()["phase"] == "error"


def test_standalone_window_drains_queue_without_periodic_checks(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from deskmemory.web import WebUI
    from test_forget import api_of

    api = api_of(tmp_path)
    assert not api.recorder
    u = api._updater()
    monkeypatch.setattr(u, "can_self_update", lambda: True)
    calls = []
    monkeypatch.setattr(u, "start", lambda info: calls.append(info) or u.snapshot())
    monkeypatch.setattr(api, "update_check", lambda: pytest.fail("unexpected periodic check"))
    api._restore = {"running": True}
    api._last_update = dict(INFO, self_update=True, newer=True)
    assert api.update_start()["phase"] == "deferred"
    api._restore["running"] = False
    ticks = iter([False, False, True])
    server = SimpleNamespace(api=api, sessions_stop=SimpleNamespace(wait=lambda _: next(ticks)))
    WebUI._updates(server)
    assert calls == [api._last_update] and api._queued_update is None


def test_stable_build_does_not_keep_a_hidden_beta_opt_in(tmp_path, monkeypatch):
    import deskmemory
    from test_forget import api_of

    api = api_of(tmp_path)
    monkeypatch.setattr(deskmemory, "__version__", "1.0.2")
    api.set_flag({"name": "upd_beta", "value": "1"})
    assert not api.beta_channel()
    monkeypatch.setattr(deskmemory, "__version__", "1.0.3-beta.1")
    assert api.beta_channel()
    api.set_flag({"name": "upd_beta", "value": "0"})
    assert not api.beta_channel()
