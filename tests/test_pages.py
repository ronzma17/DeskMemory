"""12-09: the Files page, favorites, and "file names containing" in Never record."""
import time
from datetime import datetime
from types import SimpleNamespace as NS
from pathlib import Path

from deskmemory.files import FileEvent, apply_folder_exclusion
from deskmemory.privacy import name_excluded

from test_forget import api_of
from test_web import T0, data  # noqa: F401  (fixture)

DAY = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")


def _events(api):
    st = api.store
    st.add_file_events([
        FileEvent(T0 + 1, "created", r"C:\Users\me\Desktop\quote.xlsx", size=10),
        FileEvent(T0 + 5, "modified", r"C:\Users\me\Desktop\quote.xlsx", size=12),
        FileEvent(T0 + 9, "moved", r"C:\Users\me\Desktop\quote final.xlsx", src_path=r"C:\Users\me\Desktop\quote.xlsx"),
        FileEvent(T0 + 20, "created", r"C:\Users\me\Desktop\~$quote.xlsx"),             # Office lock file: noise
        FileEvent(T0 + 30, "deleted", r"C:\Users\me\Desktop\old.txt"),
    ])
    st.add_web_downloads([NS(ts=T0 + 40, browser="chrome", target_path=r"C:\Users\me\Downloads\BL-123.pdf",
                             url="https://files.maersk.com/x/BL-123.pdf", page_url="https://www.maersk.com/b", size=999)])
    st.add_file_events([FileEvent(T0 + 41, "created", r"C:\Users\me\Downloads\BL-123.pdf", size=999),
                        FileEvent(T0 + 60, "moved", r"C:\Users\me\Docs\BL-123.pdf", src_path=r"C:\Users\me\Downloads\BL-123.pdf")])


def test_files_day_one_row_per_file(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    r = api.files_day(DAY)
    by = {f["name"]: f for f in r["files"]}
    assert set(by) == {"quote final.xlsx", "old.txt", "BL-123.pdf"}        # rename followed, noise left out
    assert by["quote final.xlsx"]["kinds"] == ["created", "modified", "renamed"]
    assert by["quote final.xlsx"]["was"].endswith("quote.xlsx") and by["quote final.xlsx"]["kind"] == "created"
    assert by["BL-123.pdf"]["kind"] == "downloaded" and by["BL-123.pdf"]["site"] == "files.maersk.com"
    assert by["BL-123.pdf"]["kinds"] == ["downloaded", "moved"]             # its "created" is the download
    assert by["old.txt"]["kind"] == "deleted"
    assert DAY in r["days"]


def test_downloads_follow_moves(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    d = api.downloads_all()["downloads"]
    assert d[0]["path"] == r"C:\Users\me\Docs\BL-123.pdf" and d[0]["saved_as"].endswith(r"Downloads\BL-123.pdf")
    assert api.downloads_all("maersk")["downloads"] and not api.downloads_all("nothing")["downloads"]


def test_open_only_known_files(data):
    import pytest
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    with pytest.raises(ValueError):
        api.file_open({"path": r"C:\Windows\System32\calc.exe"})
    assert api.file_open({"path": r"C:\Users\me\Docs\BL-123.pdf"}) in ({"error": "missing"}, {"ok": True})


def test_favorites_and_cleanup_skips_them(data):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    r = api.favs_set({"id": a, "on": True, "note": "the quote"})
    assert [f["id"] for f in r["favs"]] == [a] and r["favs"][0]["note"] == "the quote"
    from deskmemory import retention
    from deskmemory.privacy import Settings
    plan = retention.make_plan(api.store, tmp_path, Settings(keep_screenshots_days=1, keep_keyframes_days=1,
                                                            keep_text_days=1), now=T0 + 400 * 86400)
    assert a not in [x[0] for x in plan.to_keyframe + plan.to_drop] and a not in plan.old_captures
    assert b in plan.old_captures
    api.forget({"ids": [a]})                     # deleted on purpose: gone from favorites too
    assert api.favs_list()["favs"] == []


def test_file_name_rule(data):
    assert name_excluded(r"C:\x\Salary 2026.xlsx", ["salary"]) and not name_excluded(r"C:\salary\a.txt", ["salary"])
    ev = [FileEvent(T0, "created", r"C:\x\Salary.xlsx"), FileEvent(T0, "created", r"C:\x\a.txt")]
    assert [e.path for e in apply_folder_exclusion(ev, [], ["salary"])] == [r"C:\x\a.txt"]
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    assert api.set_privacy({"op": "count", "kind": "file", "value": "BL-123"})["past"] == 3
    t = api.delete_ticket({"secret": "4821"})["ticket"]
    r = api.set_privacy({"op": "add", "kind": "file", "value": "BL-123", "purge": True, "ticket": t})
    assert r["files"] == ["BL-123"] and r["deleted"] == 3
    assert "BL-123.pdf" not in {f["name"] for f in api.files_day(DAY)["files"]}


def test_cloud_on_from_the_window(data, monkeypatch):
    """12-09: Continue -> Google consent -> key to the server -> first backup, in the background."""
    import time as _t
    from deskmemory import ask, cloud, login
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = load_settings(tmp_path); s.ai_relay_url = "https://relay.test"; s.google_client_id = "cid"; save_settings(tmp_path, s)
    monkeypatch.setattr(ask, "load_ai_key", lambda d, f: "tok")
    monkeypatch.setattr(cloud, "load_google", lambda d: None)
    monkeypatch.setattr(cloud, "save_google", lambda d, r: None)
    monkeypatch.setattr(login, "drive_consent", lambda cid, sec: "refresh")
    monkeypatch.setattr(cloud, "has_drive", lambda d, s: False)
    keys = []
    monkeypatch.setattr(cloud, "put_key", lambda url, tok, key, **kw: keys.append(url))
    monkeypatch.setattr(cloud, "cloud_backup", lambda *a, **k: {"name": "b", "bytes": 123_000_000, "screenshots": 9, "removed": 0})
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "DT")
    monkeypatch.setattr(cloud, "get_key", lambda *a, **k: (_ for _ in ()).throw(cloud.CloudError("server 404: none")))
    monkeypatch.setattr(cloud, "account_backups", lambda t: [])
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {"ok": True})
    api.cloud_on()
    for _ in range(50):
        if not api.cloud_status()["busy"]:
            break
        _t.sleep(0.05)
    st = api.cloud_status()
    assert st["on"] and st["done"] and st["last_bytes"] == 123_000_000 and keys == ["https://relay.test"]
    monkeypatch.setattr(login, "drive_consent", lambda cid, sec: (_ for _ in ()).throw(login.LoginError("Drive access wasn't allowed, so cloud backup stays off")))
    s = load_settings(tmp_path); s.cloud_mode = "off"; save_settings(tmp_path, s)
    api.cloud_on()
    for _ in range(50):
        if not api.cloud_status()["busy"]:
            break
        _t.sleep(0.05)
    assert api.cloud_status()["error"] == "denied" and not api.cloud_status()["on"]
    # 12-10: it fails after Google said yes: it is NOT left on, and the dialog can say why
    monkeypatch.setattr(login, "drive_consent", lambda cid, sec: "refresh")
    monkeypatch.setattr(cloud, "account_backups", lambda t: (_ for _ in ()).throw(RuntimeError("Drive said 500: backendError")))
    api.cloud_on()
    for _ in range(50):
        if not api.cloud_status()["busy"]:
            break
        _t.sleep(0.05)
    st = api.cloud_status()
    assert st["error"] == "failed" and not st["on"] and "backendError" in st["detail"]


def test_back_up_now_in_the_background_says_how_far(data, monkeypatch):
    """12-10: Back up now runs in the background; the page polls the step and the numbers."""
    import threading
    import time as _t
    from deskmemory import cloud
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; save_settings(tmp_path, s)
    go = threading.Event()

    def fake_backup(*a, progress=None, **k):
        progress("pack", 0, 0)
        progress("upload", 40, 100)
        go.wait(5)
        return {"name": "b", "bytes": 100, "screenshots": 1, "removed": 0}
    monkeypatch.setattr(cloud, "cloud_backup", fake_backup)
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "DT")
    monkeypatch.setattr(cloud, "safe_to_upload", lambda st, t: True)
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {"ok": True})
    st = api.cloud_now({"bg": True})
    assert st["busy"] and st["kind"] == "now" and st["step"] == "backup"
    for _ in range(50):
        if api.cloud_status()["phase"] == "upload":
            break
        _t.sleep(0.02)
    st = api.cloud_status()
    assert (st["phase"], st["n"], st["of"]) == ("upload", 40, 100)
    # 12-10: while it runs, nothing else starts, and the page is told what to wait for
    wait = {"error": "busy", "busy_with": "now"}
    assert api.cloud_now({"bg": True}) == wait                 # a second click
    assert api.cloud_now() == wait                             # Drive full > Try again
    assert api.account_sync() == wait and api.cloud_on() == wait
    assert api.restore_start({"file": "x.smbak"}) == wait and api.restore_google() == wait
    assert api.cloud_off() == wait and api.cloud_folder({"folder": "D:\\x"}) == wait
    assert api.restore_cancel() == wait
    go.set()
    for _ in range(100):
        if not api.cloud_status()["busy"]:
            break
        _t.sleep(0.02)
    st = api.cloud_status()
    assert st["done"] and st["result"]["bytes"] == 100 and not st["error"]


def test_a_restore_holds_off_backups_and_restarts(data, monkeypatch):
    """12-10: a restore and an account merge build the same folder; a restart would cut it off."""
    import threading
    import time as _t
    from deskmemory import backup, restore
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; save_settings(tmp_path, s)
    go = threading.Event()
    monkeypatch.setattr(backup, "import_all", lambda *a, **k: go.wait(5) and (_ for _ in ()).throw(ValueError("bad")))
    src = tmp_path / "b.smbak"; src.write_bytes(b"x")
    api.restore_start({"file": str(src), "code": "c"})
    wait = {"error": "busy", "busy_with": "restore"}
    assert api.restore_start({"file": str(src), "code": "c"}) == wait
    assert api.cloud_now({"bg": True}) == wait and api.account_sync() == wait
    monkeypatch.setattr(restore, "is_ready", lambda d: {"from": "x"})
    assert api.restore_apply() == wait
    go.set()
    for _ in range(100):
        if not api.restore_state()["busy"]:
            break
        _t.sleep(0.02)
    assert api._busy_with() is None


def test_cloud_backups_take_turns(data, monkeypatch):
    """12-10: the daily backup and Back up now used to pack into the same file at the same time."""
    import threading
    from deskmemory import cloud
    tmp_path, _ = data
    api = api_of(tmp_path)
    inside, go, said = threading.Event(), threading.Event(), []

    def slow(*a, **k):
        inside.set(); go.wait(5)
        return {"name": "b"}
    monkeypatch.setattr(cloud, "_cloud_backup", slow)
    first = threading.Thread(target=cloud.cloud_backup, args=(api.store, tmp_path, tmp_path / "x.db", None))
    first.start(); inside.wait(5)
    second = threading.Thread(target=cloud.cloud_backup, args=(api.store, tmp_path, tmp_path / "x.db", None),
                              kwargs={"progress": lambda *p: said.append(p)})
    second.start()
    for _ in range(100):
        if said:
            break
        threading.Event().wait(0.01)
    assert said == [("wait", 0, 0)] and second.is_alive()     # waits its turn, and says so
    go.set(); first.join(5); second.join(5)
    assert not second.is_alive()


def test_restart_now_starts_the_app_itself_and_waits_for_the_old_one(monkeypatch):
    """12-10: "Restart now" used to go through a hidden PowerShell that never ran without a console."""
    import os
    import subprocess
    from deskmemory import restore
    calls = []

    def popen(cmd, **kw):
        calls.append((cmd, kw))
        if len(calls) == 1:
            raise OSError("breakaway not allowed")            # then it tries without
        return object()
    monkeypatch.setattr(restore.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "Popen", popen)
    restore.relaunch()
    assert len(calls) == 2
    cmd, kw = calls[1]
    assert cmd == restore.launch_command()[0] and "powershell" not in " ".join(cmd).lower()
    assert kw["env"][restore.WAIT_ENV] == str(os.getpid())
    assert restore.WAIT_ENV not in os.environ                # only the new one is told to wait


def test_drive_full_is_said_once_and_retried_tomorrow(data, monkeypatch):
    from deskmemory import cloud, drive
    from deskmemory.privacy import Settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    err = drive.DriveError('Google Drive 403: {"error": {"errors": [{"reason": "storageQuotaExceeded"}]}}')
    assert drive.is_full(err) and not drive.is_full("Google Drive 500: oops")
    s = Settings(cloud_mode="convenient")
    now = time.time()
    assert cloud.cloud_due(api.store, s, now)
    cloud.note_full(api.store, now)
    cloud.note_full(api.store, now + 60)                                # one note a day, not one an hour
    assert [n["kind"] for n in api.notices()["items"]] == ["drivefull"]
    assert not cloud.cloud_due(api.store, s, now + 3600)               # don't hammer a full Drive
    assert cloud.cloud_due(api.store, s, now + 60 + 86400 + 1)               # a day after the last "full"
    # Back up now -> full: the account page says so
    from deskmemory.privacy import load_settings, save_settings
    st = load_settings(tmp_path); st.cloud_mode = "convenient"; save_settings(tmp_path, st)
    monkeypatch.setattr(cloud, "cloud_backup", lambda *a, **k: (_ for _ in ()).throw(err))
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "DT")
    monkeypatch.setattr(cloud, "account_backups", lambda t: [])
    assert api.cloud_now()["error"] == "drive_full"
    assert api.cloud_status()["full"]


def test_back_up_to_a_folder_instead(data, tmp_path_factory):
    tmp_path, _ = data
    api = api_of(tmp_path)
    out = tmp_path_factory.mktemp("usb")
    r = api.cloud_folder({"folder": str(out)})
    assert r["ok"] and r["bytes"] > 0 and r["path"].startswith(str(out))
    import zipfile
    assert zipfile.is_zipfile(r["path"])


def test_restore_from_settings_swaps_at_next_start(data, tmp_path_factory, monkeypatch):
    """12-09: a backup file is unpacked NEXT TO the live memory; the next start swaps it in
    and keeps the old one; this PC's sign-in comes along."""
    import time as _t
    from deskmemory import backup, restore
    from deskmemory.store import Store
    tmp_path, _ = data
    api = api_of(tmp_path)
    # a backup of ANOTHER memory, with a recovery code
    other = tmp_path_factory.mktemp("other")
    from deskmemory.crypto import load_key
    load_key(other)
    st = Store(other / "screenmemory.db")
    st.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text="Quote from the old laptop")
    code = backup.new_code()
    backup.save_recovery(other, st.key, code)
    out = tmp_path_factory.mktemp("usb") / "b.smbak"
    backup.export_all(other, other / "screenmemory.db", st.key, out)
    st.close()
    from deskmemory import ask
    ask.save_relay_token(tmp_path, "this PC's sign-in")
    load_key_file = ask.load_ai_key
    def unavailable(*args, **kwargs):
        raise AssertionError("Local recovery must not read login credentials")
    monkeypatch.setattr(ask, "load_ai_key", unavailable)
    api.restore_start({"file": str(out), "code": "wrong-code"})
    for _ in range(100):
        if not api.restore_state()["busy"]:
            break
        _t.sleep(0.05)
    assert api.restore_state()["error"] == "bad_code" and not restore.pending_dir(tmp_path).exists()
    api.restore_start({"file": str(out), "code": code})
    for _ in range(100):
        if not api.restore_state()["busy"]:
            break
        _t.sleep(0.05)
    assert api.restore_state()["ready"]["from"] == "b.smbak"
    api.store.close()
    line = restore.apply_pending(tmp_path)                     # what the next start does
    assert line and "restored b.smbak" in line
    new = Store(tmp_path / "screenmemory.db")
    assert new.search("Quote from the old laptop")
    new.close()
    assert load_key_file(tmp_path, ask.RELAY_TOKEN_FILE) == "this PC's sign-in"
    kept = [p for p in tmp_path.parent.iterdir() if p.name.startswith(tmp_path.name + ".before-restore-")]
    assert kept and (kept[0] / "screenmemory.db").exists()       # the old memory is kept, not deleted
    assert restore.take_done(tmp_path)["from"] == "b.smbak" and restore.take_done(tmp_path) is None


def test_todo_ways_back(data):
    """12-09: "not a to-do" can be undone right away, or later from the ignored list."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    r = api.update_loop({"day": DAY, "id": "", "action": "add", "who": "Dana", "text": "Send the revised quote"})
    item = dict(r["open"][0])
    r = api.update_loop({"day": DAY, "id": item["id"], "action": "delete"})
    assert not r["open"] and r["ignored"] == ["Send the revised quote"]
    r = api.update_loop({"day": DAY, "id": item["id"], "action": "undelete", "item": item})
    assert r["open"][0]["text"] == "Send the revised quote" and r["open"][0]["who"] == "Dana" and r["ignored"] == []
    api.update_loop({"day": DAY, "id": item["id"], "action": "delete"})
    r = api.update_loop({"day": DAY, "id": "", "action": "unignore", "text": "Send the revised quote"})
    assert [o["text"] for o in r["open"]] == ["Send the revised quote"] and r["ignored"] == []


def test_save_a_screenshot_as_a_picture(data, monkeypatch, tmp_path_factory):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    home = tmp_path_factory.mktemp("home")
    (home / "Downloads").mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    r = api.save_capture({"id": a})
    assert r["path"].endswith(".jpg") and (home / "Downloads").joinpath(r["path"].split("/")[-1]).read_bytes()[:2] == b"\xff\xd8"
    assert api.save_capture({"id": a})["path"] != r["path"]          # a second copy gets its own name


def test_pinned_chats_come_first(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    with api.store.lock, api.store.conn:
        for i, u in (("a", 1.0), ("b", 2.0), ("c", 3.0)):
            api.store.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, '[]')", (i, i, u, u))
    assert [c["id"] for c in api.chat_list()["chats"]] == ["c", "b", "a"]
    api.chat_pin({"id": "a"})
    r = api.chat_pin({"id": "b"})
    assert [(c["id"], c["pinned"]) for c in r["chats"]] == [("b", True), ("a", True), ("c", False)]
    assert [c["id"] for c in api.chat_pin({"id": "b", "on": False})["chats"]] == ["a", "c", "b"]


def test_delete_memory_signed_in_needs_email_and_code(data, monkeypatch):
    """12-09: signed in, deleting the memory = the account email typed + the emailed code."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "me@x.com")
    assert api.pin_prove({"method": "email_send", "for": "delete"}) == {"sent": True}
    assert "error" in api.pin_prove({"method": "email", "code": "000000"})
    proof = api.pin_prove({"method": "email", "code": api._test_code})["proof"]
    assert api.delete_ticket({"proof": proof, "email": "other@x.com"}) == {"error": "wrong_email"}
    tk = api.delete_ticket({"proof": proof, "email": "ME@x.com"})["ticket"]
    import pytest
    with pytest.raises(PermissionError):
        api.delete_ticket({"proof": proof, "email": "me@x.com"})       # a proof works once
    r = api.forget({"all": True, "ticket": tk})
    assert r["deleted"] > 0 and api.forget({"all": True, "preview": True})["screens"] == 0


def test_second_computer_merges_into_the_account_memory(data, monkeypatch, tmp_path_factory):
    """12-09, "one account, one memory": computer A was used and uploaded; computer B was used
    for a while signed out, then signs in. B gets A's records merged with its own, stays "B",
    and uploads the result after the restart. A then may not upload over it."""
    from pathlib import Path as P
    from deskmemory import cloud, drive, restore
    from deskmemory.crypto import load_key
    from deskmemory.store import Store
    from deskmemory.privacy import load_settings, save_settings
    files, vault = {}, {}
    # Both simulated PCs are idle, including the automatic upload after restart.
    monkeypatch.setattr(cloud.busy, "busy", lambda: "")
    monkeypatch.setattr(cloud, "relay_call", lambda *a, **kw: {"ok": True, "user": "me@x.com", "id": "ticket"})
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "DT")
    monkeypatch.setattr(drive, "list_packs", lambda token: [])  # this fixture has no picture packs
    monkeypatch.setattr(drive, "free_bytes", lambda token: 15_000_000_000)
    monkeypatch.setattr(drive, "upload", lambda t, p, name, props=None, **kw: files.update({name: (P(p).read_bytes(), props or {})}) or {"id": name})
    monkeypatch.setattr(drive, "list_backups", lambda t: [{"id": n, "name": n, "appProperties": files[n][1]} for n in list(files)[::-1]])   # newest first, like Drive
    monkeypatch.setattr(drive, "download", lambda t, fid, dest, **kw: dest.write_bytes(files[fid][0]) and 1)
    monkeypatch.setattr(drive, "delete", lambda t, fid: files.pop(fid))
    monkeypatch.setattr(cloud, "put_key", lambda url, tok, key, replace=False, **kw: vault.update(main=key))
    def get_key(url, tok, device=None):
        if "main" not in vault:
            raise cloud.CloudError("server 404: no key")
        return vault["main"]
    monkeypatch.setattr(cloud, "get_key", get_key)
    from deskmemory import ask
    monkeypatch.setattr(ask, "load_ai_key", lambda d, f: "tok")
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "me@x.com")
    # computer A: the data fixture; it becomes the account memory
    a_dir, _ = data
    a = api_of(a_dir)
    monkeypatch.setattr(a, "_relay_post", lambda path, body: {"ok": True})
    sa = load_settings(a_dir); sa.ai_relay_url = "https://relay.test"; sa.ai_provider = "relay"; sa.cloud_mode = "convenient"; save_settings(a_dir, sa)
    st = {}
    a._link(st)
    assert st["result"]["bytes"] > 0 and "main" in vault and len(files) == 1
    # computer B: its own memory, never signed in before
    b_dir = tmp_path_factory.mktemp("b") / "DeskMemory"
    b_dir.mkdir()
    load_key(b_dir)
    bs = Store(b_dir / "screenmemory.db", threads=True)
    bs.add(ts=1_795_200_000.0, image_path="", dhash="hb", app="WINWORD.EXE", window_title="Home letter", size=(1, 1), text="Letter to the landlord")
    from deskmemory.web import Api
    b = Api(bs, b_dir)
    monkeypatch.setattr(b, "_relay_post", lambda path, body: {"ok": True})
    sb = load_settings(b_dir); sb.ai_relay_url = "https://relay.test"; sb.ai_provider = "relay"; sb.cloud_mode = "convenient"; save_settings(b_dir, sb)
    b_dev = cloud.device(bs)[0]
    st = {}
    b._link(st)
    assert st["result"]["restart"] and st["result"]["merged"]["screens"] == 1       # B's one screen goes into the account memory
    bs.close()
    assert restore.apply_pending(b_dir)                                             # the next start
    nb = Store(b_dir / "screenmemory.db")
    assert nb.search("Letter to the landlord") and nb.search("CMAU1234567")         # both computers' records
    assert cloud.device(nb)[0] == b_dev and nb.get_meta(cloud.UPLOAD_PENDING) == "1"
    assert nb.key == vault["main"]                                                  # the account's key now
    assert load_settings(b_dir).cloud_mode == "convenient"
    cloud.cloud_backup(nb, b_dir, b_dir / "screenmemory.db", load_settings(b_dir))    # what the start-up upload does
    assert not cloud.safe_to_upload(a.store, "DT")                                  # A must merge before uploading
    nb.close()
    # A discovers B's encrypted copy on its regular account heartbeat.
    import time
    import hashlib
    downloads = []
    def listing(token):
        return [{"id": n, "name": n, "appProperties": props, "size": str(len(content)),
                 "md5Checksum": hashlib.md5(content, usedforsecurity=False).hexdigest()}
                for n, (content, props) in reversed(files.items())]
    def fetch(token, fid, dest, **kwargs):
        downloads.append(fid)
        content = files[fid][0]
        kwargs["progress"](len(content), len(content))
        return dest.write_bytes(content)
    monkeypatch.setattr(drive, "list_backups", listing)
    monkeypatch.setattr(drive, "download", fetch)
    def beat():
        assert a.account_beat()["active"]
        for _ in range(300):
            if not a.incoming.running:
                break
            time.sleep(.01)
        assert not a.incoming.running
        return a.incoming.status()
    notice = beat()
    assert notice["phase"] == "ready" and len(downloads) == 1
    assert not restore.is_ready(a_dir) and not a.store.search("Letter to the landlord")
    assert beat() == notice and len(downloads) == 1
    assert "phase" not in a.incoming.status(notice["version"])
    from deskmemory.incoming import Incoming
    a.incoming = Incoming(a)
    assert "phase" not in beat() and len(downloads) == 1
    newest = downloads[0]
    files[newest + ".smbak"] = files[newest]
    update = beat()
    assert update["phase"] == "ready" and update["version"] != notice["version"]
    assert len(downloads) == 2
    assert a.account_sync(notice["version"])["error"] == "behind"
    a.store.add(ts=1_795_300_000.0, image_path="", dhash="hc", app="word", window_title="Later",
                size=(1, 1), text="Recorded after download")
    st = {"incoming": update["version"]}
    a._link(st)
    assert st["result"]["incoming"] == update["version"] and len(downloads) == 2
    a.store.close()
    assert restore.apply_pending(a_dir)
    merged = Store(a_dir / "screenmemory.db")
    assert merged.search("Recorded after download") and merged.search("Letter to the landlord")
    merged.close()


def test_sign_out_and_switching_accounts_never_upload_to_the_wrong_one(data, monkeypatch):
    from deskmemory import cloud
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {"ok": True})
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; s.ai_provider = "relay"; save_settings(tmp_path, s)
    (tmp_path / cloud.REFRESH_FILE).write_bytes(b"google")
    api.store.set_meta(cloud.OWNER, "x@x.com")
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "y@x.com")
    info = api._acct_info()
    assert info["other_owner"] and not info["cloud"] and load_settings(tmp_path).cloud_mode == "off"
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; save_settings(tmp_path, s)
    api.logout()
    assert load_settings(tmp_path).cloud_mode == "off" and not (tmp_path / cloud.REFRESH_FILE).exists()


def test_delete_memory_but_keep_the_cloud_copy_stops_uploads(data):
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; save_settings(tmp_path, s)
    api.forget({"all": True})
    assert load_settings(tmp_path).cloud_mode == "off"          # an empty memory won't replace the Drive copy


def test_left_side_order_is_kept(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    order = "nFiles,nToday,nWeek,nTodos,nFavs,nDay,nGallery,nChats"
    api.set_flag({"name": "nav_order", "value": order})
    assert api.flag("nav_order")["value"] == order


def test_screenshot_near_a_moment(data):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    ts = api.capture(a)["ts"]
    assert api.capture_near(ts + 3)["id"] == a
    assert api.capture_near(ts + 86400 * 30)["id"] is None


def test_star_a_timeline_stretch_and_a_file(data):
    """12-10: Favorites also keep a stretch of the timeline and a file, with a note."""
    from deskmemory import favs
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    ts = api.capture(a)["ts"]
    r = api.favs_item({"kind": "sess", "start": ts - 1, "end": ts + 1, "app": "EXCEL.EXE", "title": "Book1"})
    sess = [x for x in r["items"] if x["kind"] == "sess"][0]
    assert sess["id"] == a and sess["shots"] == 1
    assert a in favs.ids(api.store)                                  # clean-up keeps its screenshots
    r = api.favs_item({"kind": "file", "path": r"C:\\Users\\me\\Docs\\BL-123.pdf", "note": "the final one"})
    f = [x for x in r["items"] if x["kind"] == "file"][0]
    assert f["name"] == "BL-123.pdf" and f["note"] == "the final one"
    r = api.favs_item({"kind": "file", "key": f["key"], "on": False})
    assert [x["kind"] for x in r["items"]] == ["sess"]
    with api.store.lock, api.store.conn:
        api.store.conn.execute("DELETE FROM captures WHERE id = ?", (a,))
    assert api.favs_list()["items"] == []                              # its screenshots are gone: so is it


def test_send_an_error_from_the_window(data, monkeypatch):
    tmp_path, _ = data
    api = api_of(tmp_path)
    sent = []
    monkeypatch.setattr(api, "_relay_post", lambda path, body: (sent.append((path, body)), {"ok": True})[1])
    r = api.report_error({"where": "cloud-failed", "title": "Cloud backup isn't on yet",
                          "detail": "DriveError: Google Drive 403\n  at x\n  at y", "note": "clicked Turn on"})
    path, body = sent[0]
    assert r == {"sent": True} and path == "/v1/report" and body["kind"] == "crash"
    assert body["where"] == "window:cloud-failed" and body["message"] == "DriveError: Google Drive 403"
    assert body["frames"][0] == "note: clicked Turn on" and "at x" in body["frames"]
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {"error": "couldn't reach the server"})
    assert api.report_error({"detail": "x"}) == {"sent": False}


def test_notes_on_anything_are_found_by_search_and_the_ai(data):
    """12-10: a note on a screenshot, a stretch, a file or a site; search and the AI find it."""
    from deskmemory import favs, notes
    from deskmemory.ask import Asker
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    with api.store.lock:
        favs.set_fav(api.store, b, True, "old favorite note")           # from before notes existed
    assert notes.get(api.store, f"shot:{b}") == "old favorite note"     # moved in once
    api.notes_set({"kind": "shot", "id": a, "text": "Dana's final quote"})
    api.notes_set({"kind": "file", "path": r"C:\Users\me\Docs\BL-123.pdf", "name": "BL-123.pdf", "text": "send to customs"})
    api.notes_set({"kind": "site", "domain": "www.Maersk.com", "text": "tracking login is ronz"})
    all_ = api.notes_all()["notes"]
    assert set(all_) == {f"shot:{a}", f"shot:{b}", r"file:c:\users\me\docs\bl-123.pdf", "site:maersk.com"}
    found = api.search("final quote")["notes"]
    assert [n["key"] for n in found] == [f"shot:{a}"] and found[0]["ts"]
    assert [n["kind"] for n in api.search("customs")["notes"]] == ["file"]
    r = Asker(api.store, None)._run_tool("search_notes", {"query": "tracking"})
    assert r["results"][0]["on"] == "site" and r["results"][0]["domain"] == "www.Maersk.com"
    assert api.favs_list()["favs"][0]["note"] == "old favorite note"
    api.notes_set({"kind": "shot", "id": a, "text": ""})                 # emptied: gone
    assert f"shot:{a}" not in api.notes_all()["notes"]


def test_welcome_gift_minutes_and_claim(data, monkeypatch):
    """Recorded and visible use add up locally. Only the threshold and device hash leave the PC."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    assert api.welcome_progress(now=T0 + 120)["seconds"] == 120   # ignore future records
    with api.store.lock:
        api.store.conn.execute("DELETE FROM captures")
    assert api.welcome_progress()["minutes"] == 0
    for ts in (1000, 1005, 1010, 1400):                      # 10s, then a long gap counted as 120s
        api.store.conn.execute("INSERT INTO captures (ts, image_path, dhash) VALUES (?, ?, ?)", (ts, "x.webp", "0"))
    assert api.welcome_progress(now=1430)["seconds"] == 10 + 120 + 30
    assert api.welcome_progress(now=9999)["seconds"] == 10 + 120 + 120   # away: stops growing
    sent = []
    monkeypatch.setattr(api, "_relay_post", lambda path, body: (sent.append((path, body)), {"claimed": True, "days": 30})[1])
    assert api.welcome_claim(manual=True) == {"claimed": False, "why": "not_ready"}
    for second in range(360):
        api.welcome_progress(now=10000 + second, visible=True)
    assert api.welcome_progress()["seconds"] == 609 and not sent
    monkeypatch.setattr(api, "_me_real", lambda: {"user": "active@example.invalid"})
    assert api.welcome_claim(manual=True, owner="other@example.invalid") == {"claimed": False, "why": "account_changed"}
    assert not sent
    assert api.welcome_claim(manual=True, owner="active@example.invalid") == {"claimed": True, "days": 30}
    pc = sent[0][1]["pc"]
    assert len(pc) == 64 and int(pc, 16) >= 0 and api.pc_id() == pc
    assert sent == [("/v1/welcome/claim", {"pc": pc, "manual": True, "used_seconds": 600})]


def test_welcome_http_requires_ten_minutes_and_explicit_claim(data, monkeypatch):
    from deskmemory.config import Config
    from deskmemory.web import WebUI, _preview_me
    from test_web import post

    ui = WebUI(Config(), port=18771).start()
    url, headers = f"http://127.0.0.1:{ui.port}/api/welcome", {"X-Token": ui.token}
    sent = []
    monkeypatch.setattr(ui.api, "_relay_post", lambda path, body: (sent.append(body), {"claimed": True})[1])
    monkeypatch.setattr(ui.api, "pc_id", lambda: "a" * 64)
    monkeypatch.setattr(ui.api, "_me_real", lambda: {"user": "active@example.invalid"})
    click = {"manual": True, "owner": "active@example.invalid"}
    blocked = {"claimed": False, "why": "not_ready"}
    try:
        with ui.store.lock:
            ui.store.conn.execute("DELETE FROM captures")
            ui.store.set_meta("gift:window_seconds", "599.999")
        # Even if minutes round to ten, only 600 whole seconds unlock the button.
        assert post(url, {"seconds": 600}, headers)[1]["seconds"] == 599
        assert post(url + "/claim", {**click, "used_seconds": 600}, headers)[1] == blocked
        with ui.store.lock:
            ui.store.set_meta("gift:window_seconds", "600")
        for body in ({}, {"manual": False}, {"manual": 1}, {"manual": "true"}):
            assert post(url + "/claim", body, headers)[1] == blocked
        preview = _preview_me("gift", {"diary_until": time.time() + 86400})
        assert preview["welcome"]["after_min"] == 10 and preview["diary_until"] is None
        with ui.store.lock:
            ui.store.set_meta("dev:preview", "gift")
        assert post(url + "/claim", click, headers)[1] == blocked
        assert not sent
        with ui.store.lock:
            ui.store.set_meta("dev:preview", "")
        assert post(url + "/claim", click, headers)[1] == {"claimed": True}
        assert sent == [{"pc": "a" * 64, "manual": True, "used_seconds": 600}]
    finally:
        ui.stop()


def test_imported_photo_dates_do_not_count_as_gift_usage(data):
    from deskmemory.uploads import UPLOAD_APP
    api = api_of(data[0])
    api.store.conn.execute("DELETE FROM captures")
    api.store.conn.executemany("INSERT INTO captures (ts, image_path, dhash, app) VALUES (?, ?, ?, ?)",
                               [(i * 300, "photo.webp", "0", UPLOAD_APP) for i in range(1, 7)])
    assert api.gift_fresh(now=30 * 86400)
    assert api.welcome_progress(now=30 * 86400)["seconds"] == 0


def test_gift_window_without_tray(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api.store.conn.execute("DELETE FROM captures")
    for second in range(601):
        assert api.welcome_progress(now=second, visible=True)["seconds"] == second
        assert api.welcome_progress(now=second, visible=True)["seconds"] == second  # second window
    assert api.welcome_progress(now=900)["seconds"] == 600
    assert api.welcome_progress(now=901, visible=True)["seconds"] == 600
    assert api.welcome_progress(now=902, visible=True)["seconds"] == 601
    api.flush_gift_time()
    assert float(api.store.get_meta("gift:window_seconds")) == 601


def test_gift_refresh_alignment(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api.store.conn.execute("DELETE FROM captures")
    api.welcome_progress(now=1000, visible=True)
    almost = api.welcome_progress(now=1000.995, visible=True)
    assert (almost["seconds"], almost["next_ms"]) == (0, 5)
    after = api.welcome_progress(now=1001.04, visible=True)
    assert (after["seconds"], after["next_ms"]) == (1, 960)


def test_gift_unlock_checkpoints_final_partial_batch(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api.store.conn.execute("DELETE FROM captures")
    api.store.set_meta("gift:window_seconds", "599.5")
    api.welcome_progress(now=1000, visible=True)
    assert api.welcome_progress(now=1000.5, visible=True)["seconds"] == 600
    assert float(api.store.get_meta("gift:window_seconds")) == 600


def test_gift_window_does_not_double_count_recording(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    api.store.conn.execute("DELETE FROM captures")
    api.store.conn.execute("INSERT INTO captures (ts, image_path, dhash) VALUES (1000, 'x.webp', '0')")
    for second in range(131):
        assert api.welcome_progress(now=1000 + second, visible=True)["seconds"] == second
    assert float(api.store.get_meta("gift:window_seconds")) == 10


def test_guest_gift_only_on_new_installs(data):
    """12-10: the sign-in gift invitation shows on a new install until someone signs in, then never again."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    with api.store.lock:
        (first,) = api.store.conn.execute("SELECT MIN(ts) FROM captures").fetchone()
    assert api.gift_fresh(now=first + 3600)                     # installed an hour ago
    assert not api.gift_fresh(now=first + 30 * 86400)           # been using it for a month
    with api.store.lock:
        api.store.set_meta("acct:ever", "1")                    # signed in once (then signed out)
    assert not api.gift_fresh(now=first + 3600)
    assert api.me()["gift_fresh"] is False


def test_pinned_chats_can_be_rearranged(data):
    """12-10: drag pinned chats into any order; the others stay newest first."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    with api.store.lock, api.store.conn:
        for i, u in (("a", 1.0), ("b", 2.0), ("c", 3.0), ("d", 4.0)):
            api.store.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, '[]')", (i, i, u, u))
    for i in ("a", "b", "c"):
        api.chat_pin({"id": i})
    r = api.chat_pins_order({"ids": ["a", "c", "b"]})
    assert [(c["id"], c["pinned"]) for c in r["chats"]] == [("a", True), ("c", True), ("b", True), ("d", False)]
    r = api.chat_pins_order({"ids": ["b", "zzz"]})                  # unknown ids ignored, the rest keep their order
    assert [c["id"] for c in r["chats"]] == ["b", "a", "c", "d"]


def test_favorites_order_and_pins(data):
    """12-10: favorites keep the order the user set: a pinned section, then the rest."""
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    for i in (a, b, c):
        api.favs_set({"id": i, "on": True})
    assert api.favs_list()["order"] == {"pinned": [], "rest": []}
    r = api.favs_order({"pinned": [f"shot:{c}"], "rest": [f"shot:{a}", f"shot:{c}", f"shot:{b}", f"shot:{a}", 5]})
    assert r["order"] == {"pinned": [f"shot:{c}"], "rest": [f"shot:{a}", f"shot:{b}"]}   # pinned wins, repeats and junk dropped


def test_day_pins(data):
    """12-10: each day of the Timeline / Gallery / Files has pinned things, in an order you set."""
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    d = "2026-12-10"
    api.daypins_set({"page": "gallery", "day": d, "op": "add", "item": {"key": f"shot:{a}", "kind": "shot", "id": a}})
    r = api.daypins_set({"page": "gallery", "day": d, "op": "add", "item": {"key": f"shot:{b}", "kind": "shot", "id": b, "x": "dropped"}})
    assert [x["key"] for x in r["pins"]] == [f"shot:{b}", f"shot:{a}"] and "x" not in r["pins"][0]
    r = api.daypins_set({"page": "gallery", "day": d, "op": "order", "keys": [f"shot:{a}", f"shot:{b}"]})
    assert [x["key"] for x in r["pins"]] == [f"shot:{a}", f"shot:{b}"]
    assert api.daypins_get("gallery", "2026-12-11")["pins"] == [] and api.daypins_get("day", d)["pins"] == []
    api.forget({"ids": [a]})                                        # deleted: gone from the pins too
    assert [x["key"] for x in api.daypins_get("gallery", d)["pins"]] == [f"shot:{b}"]
    assert api.daypins_set({"page": "gallery", "day": d, "op": "remove", "key": f"shot:{b}"})["pins"] == []
    import pytest
    with pytest.raises(ValueError):
        api.daypins_set({"page": "todos", "day": d, "op": "add", "item": {"key": "k"}})


def test_words_in_a_screenshot_and_saving_an_edited_copy(data, monkeypatch, tmp_path_factory):
    """12-10: select text right in a screenshot (words with positions), save a marked-up copy."""
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    api._stored_image = lambda cid: _jpeg()
    api._words_cache.clear()
    api._ocr = NS(best_words=lambda img: [[("Vessel", (10, 20, 50, 12)), ("delay", (64, 20, 40, 12))], []])
    r = api.capture_words(a)
    assert (r["w"], r["h"]) == (120, 80) and [w["t"] for w in r["lines"][0]] == ["Vessel", "delay"] and len(r["lines"]) == 1
    api._ocr = NS(best_words=lambda img: (_ for _ in ()).throw(OSError("no OCR")))
    api._words_cache.clear()
    assert api.capture_words(a)["error"] == "no_ocr"
    home = tmp_path_factory.mktemp("home")
    (home / "Downloads").mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    import base64, io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (4, 4), "yellow").save(buf, "PNG")
    r = api.save_capture({"id": a, "png": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()})
    assert r["path"].endswith(" edited.png") and Path(r["path"]).read_bytes()[:4] == b"\x89PNG"
    import pytest
    with pytest.raises(ValueError):
        api.save_capture({"id": a, "png": base64.b64encode(b"<script>").decode()})


def _jpeg():
    import io
    from PIL import Image
    buf = io.BytesIO(); Image.new("RGB", (120, 80), "white").save(buf, "JPEG")
    return buf.getvalue()


def test_keep_separate_stops_a_download_but_not_a_merge(data):
    """12-10: after signing in the account's memory comes here by default; "Keep separate"
    stops it while downloading and turns cloud backup off on this computer."""
    from deskmemory.privacy import load_settings, save_settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = load_settings(tmp_path); s.cloud_mode = "convenient"; save_settings(tmp_path, s)
    api._cloud = {"running": True, "kind": "on", "step": "merge"}
    assert api.account_separate() == {"error": "merging"} and "stop" not in api._cloud
    api._cloud["step"] = "download"
    assert api.account_separate() == {"ok": True} and api._cloud["stop"] is True
    assert load_settings(tmp_path).cloud_mode == "off"
    assert "drive" in api.cloud_status()


def test_cloud_uploads_every_half_hour_when_something_new_was_recorded(data):
    """12-10: once a day wasn't enough (a day on one computer, then the cloud had nothing)."""
    from deskmemory import cloud
    from deskmemory.privacy import Settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    s = Settings(cloud_mode="convenient")
    newest = api.store.conn.execute("SELECT MAX(ts) FROM captures").fetchone()[0]
    api.store.set_meta(cloud.LAST_CLOUD, str(newest - 1))
    assert not cloud.cloud_due(api.store, s, newest + 1200)              # too soon
    assert cloud.cloud_due(api.store, s, newest - 1 + 1800)              # half an hour, and new screens
    api.store.set_meta(cloud.LAST_CLOUD, str(newest + 1))                # nothing new since
    assert not cloud.cloud_due(api.store, s, newest + 1 + 5 * 3600)
    assert cloud.cloud_due(api.store, s, newest + 1 + 86400)             # once a day anyway


def test_the_weekly_report_is_announced_once_and_remembered(data):
    """12-10: from Sunday a bubble under the speaker says the week's report is ready; it stays
    in the speaker, and Week keeps a red dot until it's opened."""
    tmp_path, _ = data
    api = api_of(tmp_path)
    r = api.notice_op({"op": "add", "kind": "weekly", "args": ["2026-12-07"]})
    assert r["unread"] == 1 and r["items"][0]["kind"] == "weekly" and r["items"][0]["args"] == ["2026-12-07"]
    assert api.set_flag({"name": "week_told", "value": "2026-12-07"})["value"] == "2026-12-07"
    assert api.set_flag({"name": "week_seen", "value": "2026-12-07"})["value"] == "2026-12-07"


def test_a_change_without_new_screenshots_still_goes_up_within_half_an_hour(data):
    """12-10: favorites, chats, to-dos, notes and uploaded files count as something new, so
    they don't wait a whole day for the cloud when nothing new was recorded."""
    import time
    from deskmemory import cloud, favs, uploads
    from deskmemory.privacy import Settings
    tmp_path, _ = data
    api = api_of(tmp_path)
    st, s = api.store, Settings(cloud_mode="convenient")
    gap = 1800 + 60
    for what, act in [
        ("favorite", lambda: favs.save(st, {1: {"at": 1}})),
        ("chat", lambda: st.conn.execute("INSERT INTO chats (id, title, created, updated, turns) VALUES ('c1', 't', 1, 1, '[]')")),
        ("to-do", lambda: st.set_meta("loops:2026-12-10", "[]")),
        ("note", lambda: st.set_meta("notes", "{}")),
        ("chat deleted", lambda: st.conn.execute("DELETE FROM chats WHERE id = 'c1'")),
        ("file", lambda: uploads.add_file(st, tmp_path, b"hello", "a.txt", None)),
        ("the app's own bookkeeping", lambda: (st.set_meta("ui:seen", "x"), st.set_meta("notices", "[]"))),
    ]:
        time.sleep(0.02)
        last = time.time()
        st.set_meta(cloud.LAST_CLOUD, str(last))
        assert not cloud.cloud_due(st, s, last + gap), what           # no new screenshot, nothing changed
        time.sleep(0.02)
        act(); st.conn.commit()
        assert cloud.cloud_due(st, s, last + gap) == (what != "the app's own bookkeeping"), what
        assert not cloud.cloud_due(st, s, last + 1200), what          # still not before half an hour


def test_automatic_uploads_are_on_or_off(data):
    """12-23: a switch instead of 3 hours, 1 hour or 30 minutes. While on it's every 30 minutes,
    a try that didn't upload waits an hour. Off, nothing goes up by itself."""
    import json
    import time
    from deskmemory import cloud
    from deskmemory.privacy import load_settings, settings_path
    tmp_path, _ = data
    api = api_of(tmp_path)
    assert api.settings()["cloud_auto"] is True                                    # on by default
    st, last = api.store, time.time()
    st.set_meta(cloud.LAST_CLOUD, str(last))
    time.sleep(0.02); st.set_meta("notes", "{}")

    def due(after):
        s = load_settings(tmp_path); s.cloud_mode = "convenient"
        return cloud.cloud_due(st, s, last + after)
    # somebody who had picked 3 hours in an older version
    old = json.loads(settings_path(tmp_path).read_text(encoding="utf-8"))
    del old["cloud_auto"]
    settings_path(tmp_path).write_text(json.dumps({**old, "cloud_every_min": 180}), encoding="utf-8")
    assert api.settings()["cloud_auto"] is True
    assert not due(1800 - 60) and due(1800 + 60)
    assert api.set_settings({"cloud_auto": 0})["cloud_auto"] is True               # only true or false
    assert api.set_settings({"cloud_auto": False})["cloud_auto"] is False
    assert not due(1800 + 60) and not due(2 * 86400)                               # not once a day either
    assert api.set_settings({"cloud_auto": True})["cloud_auto"] is True
    cloud.hold(st, now=last + 1800)                                  # offline at 30 min: next try at 90
    assert not due(1800 + 600)
    assert due(1800 + 3600 + 60)


def test_favorite_cover_uses_local_frame_without_changing_timeline_anchor(data):
    home, (a, b, c) = data
    api = api_of(home)
    api.favs_set({"id": a, "on": True})
    api.favs_set({"id": b, "on": True})
    api.favs_item({"kind": "sess", "start": T0 - 1, "end": T0 + 100})
    assert api.favs_list()["items"][0]["cover"] == a
    (home / "shots/d/a.jpg.enc").rename(home / "shots/d/b.jpg.enc")
    state = api.favs_list()
    assert {f["id"]: f["preview"] for f in state["favs"]} == {a: "missing", b: "text"}
    assert state["items"][0]["preview"] == "missing"
    with api.store.lock, api.store.conn:
        api.store.conn.execute("UPDATE captures SET image_path = ? WHERE id = ?", ("shots/d/b.jpg.enc", b))
    session = api.favs_list()["items"][0]
    assert session["id"] == a and session["cover"] == b and session["shots"] == 2
    assert session["preview"] == "ready"
    api.store.close()


def test_incoming_skips_self_and_rejects_partial_or_corrupt_downloads(data, monkeypatch):
    from deskmemory import cloud, drive
    from deskmemory.privacy import load_settings, save_settings
    d, _ = data
    api = api_of(d)
    settings = load_settings(d)
    settings.cloud_mode = "convenient"
    save_settings(d, settings)
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "owner@example.com")
    api.store.set_meta(cloud.OWNER, "owner@example.com")
    base = drive.PREFIX + "acct-01.smbak"
    api.store.set_meta(cloud.ACCT_SYNCED, base)
    api._claimed = True
    newest = {"name": drive.PREFIX + "acct-02.smbak", "id": "2", "size": "3",
              "appProperties": {"device": cloud.device(api.store)[0]}, "md5Checksum": "0" * 32}
    monkeypatch.setattr(cloud, "drive_token", lambda *a: "token")
    monkeypatch.setattr(cloud, "account_backups", lambda t: [newest, {"name": base}])
    calls = []
    def fetch(token, fid, dest, **kwargs):
        calls.append(fid)
        dest.write_bytes(b"a" if len(calls) == 1 else b"abc")
    monkeypatch.setattr(drive, "download", fetch)
    inc = api.incoming
    inc.check(inc.generation)
    assert not calls
    newest["appProperties"]["device"] = "other"
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "wrong@example.com")
    inc.check(inc.generation)
    assert not calls
    monkeypatch.setenv("DESKMEMORY_TEST_EMAIL", "owner@example.com")
    for _ in range(2):
        inc.check(inc.generation)
        assert inc.status()["phase"] == "error"
        assert not list(inc.folder.iterdir())
        assert api.store.get_meta(cloud.ACCT_SYNCED) == base
    assert len(calls) == 2
    api.store.close()


def test_offline_then_revoked_keeps_local_memory(data, monkeypatch):
    from deskmemory import ask, cloud
    from deskmemory.privacy import load_settings, save_settings
    home, _ = data
    api = api_of(home)
    s = load_settings(home)
    s.cloud_mode, s.ai_provider = "convenient", "relay"
    save_settings(home, s)
    ask.save_relay_token(home, "old")
    (home / cloud.REFRESH_FILE).write_bytes(b"drive")
    reply = {"status": 503}
    monkeypatch.setattr(api, "_relay_post", lambda *a: reply)
    assert api.account_beat(background=True)["active"] is None
    assert ask.load_ai_key(home, ask.RELAY_TOKEN_FILE) == "old"
    reply.update(status=401, error="device_switched")
    assert api.account_beat(background=True)["switched"]
    assert not (home / cloud.REFRESH_FILE).exists()
    assert not (home / ask.RELAY_TOKEN_FILE).exists()
    assert load_settings(home).cloud_mode == "off"
    assert api.store.search("CMAU1234567")


def test_drive_changed_during_upload_blocks_commit(data, monkeypatch):
    import pytest
    from deskmemory import ask, cloud
    from deskmemory.privacy import load_settings
    home, _ = data
    store = api_of(home).store
    store.set_meta(cloud.ACCT_SYNCED, "base")
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "auth")
    monkeypatch.setattr(cloud, "get_key", lambda *a: store.key)
    latest = {"name": "base"}
    monkeypatch.setattr(cloud, "account_backups", lambda t: [latest])
    calls = []
    def relay(*a, path):
        calls.append(path)
        return {"ok": True, "id": "ticket"}
    monkeypatch.setattr(cloud, "relay_call", relay)
    writer = cloud._Writer(store, home, load_settings(home), "drive")
    latest["name"] = "Mac"
    with pytest.raises(cloud.NewerMemory):
        writer.begin()
    writer.finish()
    assert calls[-1] == "/v1/device/finish"
    assert store.get_meta(cloud.ACCT_SYNCED) == "base"
    assert store.get_meta("acct_behind") == "1"


def test_stop_backup_does_not_remove_shared_packs_or_keys(data, monkeypatch):
    import pytest
    from deskmemory import cloud, drive, packs
    from deskmemory.privacy import load_settings, save_settings
    home, _ = data
    api = api_of(home)
    settings = load_settings(home)
    settings.cloud_mode = "convenient"
    save_settings(home, settings)
    def forbidden(*args, **kwargs):
        pytest.fail("Disabling one computer must not delete shared data")
    monkeypatch.setattr(cloud, "delete_key", forbidden)
    monkeypatch.setattr(drive, "delete", forbidden)
    monkeypatch.setattr(packs, "delete_all", forbidden)
    monkeypatch.setattr(cloud, "drive_token", forbidden)
    assert api.cloud_off()["removed"] == 0
    assert load_settings(home).cloud_mode == "off"
    assert api.store.search("CMAU1234567")


def test_luck_first_win_waits_for_confirmation(data, monkeypatch):
    home, _ = data
    api = api_of(home)
    assert not api.lesson("luck")["claimed"]
    win = {"name":"luck", "value": datetime.now().strftime("%Y-%m-%d")}
    assert api.set_flag(win)["pending"]
    monkeypatch.setattr(api, "pc_id", lambda: "a"*64)
    results = iter([{"why":"later"}, {"claimed":True, "points":100}])
    monkeypatch.setattr(api, "_relay_post", lambda *a: next(results))
    assert api.lesson("luck")["why"] == "later" and api.flag("luck")["pending"]
    assert api.lesson("luck")["points"] == 100
    assert not api.set_flag(win)["pending"]
    assert not api.lesson("luck")["claimed"]


def test_gift_example_stays_local(data, monkeypatch):
    from deskmemory import consent, cloud
    from deskmemory.uploads import UPLOAD_APP
    folder, _ = data
    api = api_of(folder)
    now = time.time() + 10000
    monkeypatch.setattr(time, "time", lambda: now)
    consent.configure(folder, True)
    now += 700
    owner = "demo@example.com"

    def add(age, text, app="editor"):
        api.store.add(ts=now-age, image_path="s.webp", dhash="1", app=app,
                      window_title="Private", size=(40, 30), text=text)

    add(610, "作业")
    add(30, "作业", UPLOAD_APP)
    add(22, "作业 Alice")
    assert api._gift_example(owner) is None
    add(20, "数学作业 Bob")
    sent = []
    api._me_real = lambda: {"user": owner}
    api.welcome_progress = lambda: {"seconds": 600}
    api._relay_post = lambda path, body: sent.append(body) or {"claimed": True}
    assert api.welcome_claim(manual=True, owner=owner)["lesson"] == {"topic": "homework", "term": "作业"}
    assert sent == [{"pc": api.pc_id(), "manual": True, "used_seconds": 600}]
    api.store.set_meta(cloud.OWNER, "other")
    assert api._gift_example(owner) is None
    api.store.set_meta(cloud.OWNER, owner)
    add(14, "密码")
    assert api._gift_example(owner) is None
    now += 700
    add(12, "lecture python")
    add(10, "lecture python")
    assert api._gift_example(owner) is None
    add(8, "lecture")
    assert api._gift_example(owner)["topic"] == "study"
    consent.configure(folder, False)
    assert api._gift_example(owner) is None


def test_suggestion_lifetime_and_private_topics(data, monkeypatch):
    from deskmemory import consent
    from deskmemory.privacy import load_settings, save_settings
    folder, _ = data
    api = api_of(folder)
    # Tomorrow at noon. Near midnight, the last step would not find ten minutes of screens from the same day.
    now = datetime.fromtimestamp(time.time() + 86400).replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    consent.configure(folder, True)
    cfg = load_settings(folder)
    cfg.ai_enabled = True
    cfg.ai_provider = "relay"
    save_settings(folder, cfg)
    now += 700
    owner = "user@example.com"
    end = now + 30*86400
    me = dict(signed_in=True, user=owner, plan="welcome", welcome={"gift_until": end})
    api._me_real = lambda: me
    sent = []
    pairs = [["study", "What did I study?"]] * 5
    api._relay_post = lambda path, body: sent.append((path, body)) or {"pairs": pairs}

    def add(text):
        for age in range(1, 705, 100):
            api.store.add(ts=now-age, image_path="capture.webp", dhash="1", app="editor",
                          window_title="Private", size=(40, 30), text=text)

    req = dict(owner=owner, lang="zh-Hans", refresh=True)
    add("Alice 的作业")
    assert api.suggestions(req)["pairs"] == pairs
    assert sent == [("/v1/suggestions", dict(owner=owner, lang="zh-Hans", tags=["homework"], source="gift"))]
    now += 1000
    add("Python Bob")
    assert api.suggestions(req)["pairs"] == pairs
    assert len(sent) == 1
    now += 86400
    add("Alice 的作业")
    api.suggestions(req)
    assert len(sent) == 1
    now += 1500
    add("密码 python")
    api.suggestions(req)
    assert len(sent) == 1
    now = end
    add("Python Bob")
    me.update(plan="free")
    assert api.suggestions(req)["pairs"] == pairs
    me.update(plan="pro", why="paid", plan_until=now+86400, points_limit=9000)
    assert api.suggestions(req)["pairs"] == pairs
    assert len(sent) == 1
    api.set_settings(dict(hint_member=True, owner=owner))
    assert api.suggestions(req)["member"]
    assert len(sent) == 2 and sent[-1][1]["source"] == "member"
    api.set_settings(dict(ai_enabled=False))
    assert not api.suggestions(req)["member"]
    me.update(user="other")
    assert api.suggestions(req) == {}
    assert not api.suggestions(dict(req, owner="other"))["pairs"]
