import io
import json
from pathlib import Path

import pytest
from PIL import Image

from deskmemory import cloud, drive
from deskmemory.crypto import load_key, write_encrypted
from deskmemory.privacy import Settings
from deskmemory.store import Store


def jpeg():
    b = io.BytesIO()
    Image.new("RGB", (8, 6), "green").save(b, "JPEG")
    return b.getvalue()


@pytest.fixture
def fake_cloud(monkeypatch):
    files, vault = {}, {}
    # Simulated Drive transfers must not wait for a real call or full-screen window.
    monkeypatch.setattr(cloud.busy, "busy", lambda: "")
    monkeypatch.setattr(drive, "free_bytes", lambda token: 15_000_000_000)
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "TOKEN")
    props_of = {}
    monkeypatch.setattr(drive, "upload", lambda t, p, name, props=None, **kw: files.update({name: Path(p).read_bytes()})
                        or props_of.update({name: props or {}}) or {"id": name})
    monkeypatch.setattr(drive, "list_backups", lambda t: [{"id": n, "name": n} for n in list(files)[::-1]
                                                          if n.endswith(".smbak")])   # newest first, like Drive
    monkeypatch.setattr(drive, "list_packs", lambda t: [{"id": n, "name": n, "size": len(files[n]), "appProperties": props_of.get(n, {})}
                                                        for n in list(files) if n.endswith(".smpack")])
    monkeypatch.setattr(drive, "delete", lambda t, fid: files.pop(fid))
    monkeypatch.setattr(drive, "download", lambda t, fid, dest, **kw: dest.write_bytes(files[fid]) and len(files[fid]))
    monkeypatch.setattr(cloud, "put_key", lambda url, tok, key, replace=False, **kw: vault.update(k=key))
    monkeypatch.setattr(cloud, "get_key", lambda url, tok, device=None: vault["k"])
    return files, vault


def test_old_pc_backs_up_new_pc_restores(tmp_path, fake_cloud):
    files, vault = fake_cloud
    old = tmp_path / "old"
    old.mkdir()
    key = load_key(old)
    s = Store(old / "screenmemory.db")
    (old / "shots" / "d").mkdir(parents=True)
    write_encrypted(key, old / "shots/d/full.jpg.enc", jpeg())
    write_encrypted(key, old / "shots/d/k.thumb.jpg.enc", jpeg())
    s.add(ts=1.0, image_path="shots/d/full.jpg.enc", dhash="0", app="a", window_title="t",
          size=(8, 6), text="Container CMAU1234567")
    s.add(ts=2.0, image_path="shots/d/k.thumb.jpg.enc", dhash="1", app="a", window_title="t",
          size=(8, 6), text="Booking ABC987654")
    cloud.put_key("url", "tok", s.key)
    for day in range(3):                                   # three daily backups, keep 2
        r = cloud.cloud_backup(s, old, old / "screenmemory.db", Settings(), now=1e9 + day * 86400)
    snaps = [n for n in files if n.endswith(".smbak")]
    packed = [n for n in files if n.endswith(".smpack")]
    assert len(snaps) == cloud.KEEP_IN_DRIVE and len(packed) == 1        # 12-16: the key screenshot went up once
    assert r["screenshots"] == 0                                          # nothing new the third day
    for blob in files.values():
        assert b"CMAU1234567" not in blob and b"key.recovery" not in blob and b"ABC987654" not in blob   # encrypted, no key inside
    s.close()

    new = tmp_path / "new"
    new.mkdir()
    out = cloud.restore(new, "tok", "url", Settings())
    assert out["text_only"] == 1                           # the full screenshot stayed behind
    assert load_key(new) == key
    s2 = Store(new / "screenmemory.db")
    assert s2.search("CMAU1234567") and s2.search("ABC987654")
    assert dict(s2.conn.execute("SELECT id, image_path FROM captures"))[1] == ""
    s2.close()


def test_backup_and_restore_say_how_far_they_got(tmp_path, fake_cloud):
    """12-10: the progress bar: pack -> upload -> tidy, then download -> unpack, each up to its total."""
    d = tmp_path / "old"
    d.mkdir()
    key = load_key(d)
    s = Store(d / "screenmemory.db")
    (d / "shots" / "d").mkdir(parents=True)
    write_encrypted(key, d / "shots/d/k.thumb.jpg.enc", jpeg())
    s.add(ts=1.0, image_path="shots/d/k.thumb.jpg.enc", dhash="0", app="a", window_title="t", size=(8, 6), text="x")
    cloud.put_key("url", "tok", s.key)
    seen = []
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), progress=lambda *a: seen.append(a))
    s.close()
    phases = [p for p, *_ in seen]
    assert phases[0] == "pack" and phases[-1] == "tidy" and "upload" not in phases   # the fake Drive reports nothing
    pack = [(n, of) for p, n, of in seen if p == "pack" and of]
    assert pack[-1][0] == pack[-1][1] > 0                  # packed all of it
    seen.clear()
    cloud.restore(tmp_path / "new", "tok", "url", Settings(), progress=lambda *a: seen.append(a))
    unpack = [(n, of) for p, n, of in seen if p == "unpack"]
    assert unpack and all(n <= of for n, of in unpack) and unpack[-1][1] > 0


def test_restore_refuses_a_wrong_key(tmp_path, fake_cloud):
    files, vault = fake_cloud
    d = tmp_path / "old"
    d.mkdir()
    load_key(d)
    s = Store(d / "screenmemory.db")
    s.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text="x")
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings())
    s.close()
    vault["k"] = bytes(32)                                 # not this backup's key
    with pytest.raises(ValueError):
        cloud.restore(tmp_path / "new", "tok", "url", Settings())
    assert not (tmp_path / "new" / "screenmemory.db").exists()   # nothing half-written


def test_drive_resumable_upload_in_pieces(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request
    got = bytearray()

    class R(io.BytesIO):
        def __init__(self, b=b"", headers=None, code=200):
            super().__init__(b)
            self.headers, self.code = headers or {}, code
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout=0):
        if req.get_method() == "POST":
            assert json.loads(req.data)["parents"] == ["appDataFolder"]
            return R(headers={"Location": "https://upload/session1"})
        got.extend(req.data)
        end = int(req.headers["Content-range"].split("-")[1].split("/")[0])
        total = int(req.headers["Content-range"].split("/")[1])
        if end + 1 < total:
            raise urllib.error.HTTPError(req.full_url, 308, "resume", {}, io.BytesIO())
        return R(json.dumps({"id": "F1"}).encode(), code=200)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(drive, "CHUNK", 256 * 1024)
    f = tmp_path / "b.smbak"
    f.write_bytes(bytes(range(256)) * 3000)                # ~750 KB -> 3 pieces
    seen = []
    commits = []
    assert drive.upload("T", f, "screenmemory-backup-x.smbak", progress=lambda n, of: seen.append((n, of)),
                        before_commit=lambda: commits.append(len(got)))["id"] == "F1"
    assert commits == [512 * 1024]
    assert bytes(got) == f.read_bytes()
    size = f.stat().st_size
    assert seen == [(0, size), (256 * 1024, size), (512 * 1024, size), (size, size)]   # a step per piece


def test_restore_command_on_a_brand_new_pc(tmp_path, fake_cloud, monkeypatch, capsys):
    """The whole `restore URL` command, into a folder that doesn't exist yet."""
    from deskmemory import __main__ as cli, ask, login
    from deskmemory.config import Config
    from deskmemory.privacy import load_settings, save_settings
    files, vault = fake_cloud
    old = tmp_path / "old"
    old.mkdir()
    key = load_key(old)
    s = Store(old / "screenmemory.db")
    s.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1),
          text="Booking ABC987654")
    st = Settings()
    st.keep_text_days = 999                                # a setting that must come back
    save_settings(old, st)
    cloud.put_key("url", "tok", key)
    cloud.cloud_backup(s, old, old / "screenmemory.db", st)
    s.close()

    asked = []
    monkeypatch.setattr(login, "login_to_relay", lambda url, **kw: asked.append(kw.get("scopes")) or {
        "token": "RELAYTOKEN", "user": "a@b.c", "refresh_token": "R1",
        "client_id": "CID", "client_secret": "CS", "no_drive": False})
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: {
        "used_today": 0, "daily_limit": 200, "models": ["m1"]})
    new = tmp_path / "does" / "not" / "exist"
    cfg = Config(data_dir=new)
    assert cli.restore_cmd(cfg, "https://relay") == 0
    assert "Welcome back" in capsys.readouterr().out
    assert login.DRIVE_APPDATA in asked[0]                 # restoring asks for the backup folder
    assert load_key(new) == key
    got = load_settings(new)
    assert got.keep_text_days == 999 and got.cloud_mode == "convenient"
    assert got.ai_relay_url == "https://relay" and got.google_client_id == "CID"
    assert ask.load_ai_key(new, ask.RELAY_TOKEN_FILE) == "RELAYTOKEN"
    assert cloud.load_google(new) == "R1"
    s2 = Store(new / "screenmemory.db")
    assert s2.search("ABC987654")
    s2.close()


def test_desktop_login_with_drive_unchecked(tmp_path, monkeypatch):
    from deskmemory import __main__ as cli, ask, cloud, login
    from deskmemory.config import Config
    def consent(url, scopes, progress):
        assert login.DRIVE_APPDATA in scopes
        return dict(token="session", user="test@example.org", refresh_token="email-only",
                    no_drive=True, client_id="test", client_secret="")
    monkeypatch.setattr(login, "login_to_relay", consent)
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: {"plan": "free"})
    assert cli.google_login(Config(data_dir=tmp_path), "https://relay", drive=True)
    assert ask.load_ai_key(tmp_path, ask.RELAY_TOKEN_FILE) == "session"
    assert cloud.load_google(tmp_path) is None


def test_drive_consent_requires_backup_scope(monkeypatch):
    """12-08: Email-only login is separate from consent for Drive backups."""
    from deskmemory import login
    assert login.DRIVE_APPDATA not in login.SCOPES and login.DRIVE_APPDATA in login.DRIVE_SCOPES
    seen = []
    monkeypatch.setattr(login, "google_tokens", lambda cid, cs, scopes, ob=None: seen.append(scopes) or
                        {"id_token": "x", "refresh_token": "R9"})
    assert login.drive_consent("CID", "CS") == "R9" and login.DRIVE_APPDATA in seen[0]
    monkeypatch.setattr(login, "google_tokens", lambda *a, **k: {"id_token": "x", "no_drive": True})
    import pytest
    with pytest.raises(login.LoginError):
        login.drive_consent("CID", "CS")


def test_one_account_memory_and_no_upload_over_a_newer_one(tmp_path, fake_cloud):
    """12-09: one memory per account. Backups from any computer are the same stream (keep 2),
    and a computer doesn't upload over a backup another computer made after its last sync."""
    files, vault = fake_cloud
    stores = {}
    for who in ("work", "home"):
        d = tmp_path / who
        d.mkdir()
        load_key(d)
        stores[who] = (Store(d / "screenmemory.db"), d)
    (w, wd), (h, hd) = stores["work"], stores["home"]
    for day in range(3):
        cloud.cloud_backup(w, wd, wd / "screenmemory.db", Settings(), now=1e9 + day * 86400)
    assert len(files) == cloud.KEEP_IN_DRIVE and all(drive.device_of({"name": n}) == "main" for n in files)
    assert cloud.safe_to_upload(w, "TOKEN")                       # work made the newest one
    cloud.cloud_backup(h, hd, hd / "screenmemory.db", Settings(), now=1e9 + 9 * 86400)
    assert not cloud.safe_to_upload(w, "TOKEN")                   # home uploaded after: work must merge first
    assert cloud.safe_to_upload(h, "TOKEN")
    for st, d in stores.values():
        st.close()


def test_a_sign_in_only_google_permission_asks_again_for_drive(tmp_path, monkeypatch):
    """12-10: signing in with Google kept an email-only permission; turning on backup used
    it and Drive said 403 insufficient scopes. Now that one counts as "no Drive yet"."""
    from types import SimpleNamespace as NS
    from deskmemory import cloud, login
    monkeypatch.setattr(cloud, "load_google", lambda d: "refresh")
    s = NS(google_client_id="cid", google_client_secret="sec")
    monkeypatch.setattr(login, "refresh_access", lambda *a: {"access_token": "A", "scope": "openid https://www.googleapis.com/auth/userinfo.email"})
    assert cloud.has_drive(tmp_path, s) is False
    import pytest
    with pytest.raises(cloud.NoDrive):
        cloud.drive_token(tmp_path, s)
    monkeypatch.setattr(login, "refresh_access", lambda *a: {"access_token": "A", "scope": "openid " + login.DRIVE_APPDATA})
    assert cloud.has_drive(tmp_path, s) is True and cloud.drive_token(tmp_path, s) == "A"


@pytest.mark.parametrize("claim,profile,error,lookups", [
    ({"ok": True}, {"user": "SAME@example.org"}, None, 1),
    ({"ok": True, "user": "same@example.org"}, {}, None, 0),
    ({"ok": True, "user": "other@example.org"}, {"user": "same@example.org"}, "account_mismatch", 0),
    ({"ok": True}, {"user": "other@example.org"}, "account_mismatch", 1),
    ({"ok": True}, {}, "identity_unavailable", 1),
    ({"ok": False}, {}, "other_pc", 0),
])
def test_backup_owner_with_older_relay(monkeypatch, tmp_path, claim, profile, error, lookups):
    import threading
    from types import SimpleNamespace
    from deskmemory import ask
    from deskmemory.web import Api

    calls = []
    def relay(url, token, method, body=None, path=None):
        assert token == "session"
        calls.append((method, path))
        if path == "/v1/device/claim":
            return claim
        assert method == "GET" and path == "/v1/auth/status"
        return profile

    monkeypatch.setattr(ask, "load_ai_key", lambda *args: "session")
    monkeypatch.setattr(cloud, "device", lambda store: ("device", "Mac"))
    monkeypatch.setattr(cloud, "relay_call", relay)
    checked = []
    monkeypatch.setattr(cloud._Writer, "check_base", lambda self: checked.append(True))
    store = SimpleNamespace(lock=threading.Lock(), get_meta=lambda k: "same@example.org")
    settings = SimpleNamespace(ai_relay_url="https://relay.invalid")
    if error:
        with pytest.raises(cloud.CloudError) as exc:
            cloud._Writer(store, tmp_path, settings, "drive")
        assert Api._cloud_why(None, exc.value) == error
        assert not checked
    else:
        cloud._Writer(store, tmp_path, settings, "drive")
        assert checked == [True]
    assert len(calls) == 1 + lookups


def test_missing_publish_endpoint_blocks_upload(monkeypatch):
    import urllib.error
    from deskmemory.web import Api

    def missing(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b'{"detail":"Not Found"}'))

    monkeypatch.setattr(cloud.urllib.request, "urlopen", missing)
    writer = object.__new__(cloud._Writer)
    writer.ticket, writer.url, writer.auth, writer.device = None, "https://relay.invalid", "session", "dev"
    with pytest.raises(cloud.PublishUnavailable) as exc:
        writer.begin()
    assert not writer.ticket
    assert Api._cloud_why(None, exc.value) == "publish_unavailable"
    with pytest.raises(cloud.CloudError) as other:
        cloud.get_key(writer.url, writer.auth)
    assert not isinstance(other.value, cloud.PublishUnavailable)
