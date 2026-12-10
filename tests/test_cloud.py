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
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "TOKEN")
    monkeypatch.setattr(drive, "upload", lambda t, p, name, props=None: files.update({name: Path(p).read_bytes()}) or {"id": name})
    monkeypatch.setattr(drive, "list_backups", lambda t: [{"id": n, "name": n} for n in sorted(files, reverse=True)])
    monkeypatch.setattr(drive, "download", lambda t, fid, dest: dest.write_bytes(files[fid]) and len(files[fid]))
    monkeypatch.setattr(drive, "delete", lambda t, fid: files.pop(fid))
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
    assert len(files) == cloud.KEEP_IN_DRIVE and r["screenshots"] == 1   # key screenshot only
    blob = next(iter(files.values()))
    assert b"CMAU1234567" not in blob and b"key.recovery" not in blob   # encrypted, no key inside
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
    assert drive.upload("T", f, "screenmemory-backup-x.smbak")["id"] == "F1"
    assert bytes(got) == f.read_bytes()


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


def test_sign_in_asks_for_email_only_drive_when_backup_is_turned_on(monkeypatch):
    """12-08: the first Google screen only shares the email address; the hidden Drive
    folder is asked for when cloud backup is switched on (or a backup is restored)."""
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


def test_two_computers_keep_their_own_backups(tmp_path, fake_cloud):
    """12-09: a work PC and a home PC on one account: each keeps its own 2 backups, and a
    restore can pick which computer to bring back."""
    files, vault = fake_cloud
    stores = {}
    for who in ("work", "home"):
        d = tmp_path / who
        d.mkdir()
        load_key(d)
        st = Store(d / "screenmemory.db")
        st.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text=f"{who} memory")
        st.set_meta(cloud.DEVICE_NAME, who.title() + " PC")
        stores[who] = (st, d)
    for day in range(3):
        for who, (st, d) in stores.items():
            cloud.cloud_backup(st, d, d / "screenmemory.db", Settings(), now=1e9 + day * 86400 + (who == "home"))
    devs = {cloud.device(st)[0]: who for who, (st, d) in stores.items()}
    by_dev = {}
    for name in files:
        by_dev.setdefault(drive.device_of({"name": name}), []).append(name)
    assert set(by_dev) == set(devs) and all(len(v) == cloud.KEEP_IN_DRIVE for v in by_dev.values())
    work_dev = next(k for k, v in devs.items() if v == "work")
    vault["k"] = stores["work"][0].key
    r = cloud.restore(tmp_path / "new", "tok", "url", Settings(), device=work_dev)
    assert work_dev in r["backup"]
    s2 = Store(tmp_path / "new" / "screenmemory.db")
    assert s2.search("work memory") and not s2.search("home memory")
    assert cloud.device(s2)[0] == work_dev                       # it carries on as that computer
    s2.close()
    for st, d in stores.values():
        st.close()
