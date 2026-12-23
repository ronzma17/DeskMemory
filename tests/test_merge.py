"""12-09: two memories become one (several computers, one account)."""
import json
from types import SimpleNamespace as NS

import pytest

from deskmemory import consent, favs, merge, recorder
from deskmemory.crypto import load_key, write_encrypted, decrypt_bytes
from deskmemory.files import FileEvent
from deskmemory.store import Store


def memory(d, who, t0):
    d.mkdir()
    key = load_key(d)
    st = Store(d / "screenmemory.db")
    (d / "shots" / "2026-12-01").mkdir(parents=True)
    write_encrypted(key, d / "shots/2026-12-01/a.jpg.enc", b"\xff\xd8 picture of " + who.encode())
    a = st.add(ts=t0, image_path="shots/2026-12-01/a.jpg.enc", dhash="h" + who, app="EXCEL.EXE",
               window_title=f"{who} sheet", size=(8, 6), text=f"Quote for {who}")
    st.add_file_events([FileEvent(t0, "created", rf"C:\\{who}\\q.xlsx", size=3)])
    st.add_web_visits([NS(ts=t0, browser="chrome", url=f"https://{who}.com/", title=who, domain=f"{who}.com", duration=5)])
    st.add_web_downloads([NS(ts=t0, browser="chrome", target_path=rf"C:\\Downloads\\{who}.pdf", url="u", page_url="p", size=1)])
    with st.conn:
        st.conn.execute("INSERT INTO chats VALUES (?, ?, ?, ?, '[]')", (f"chat-{who}", who, t0, t0))
    st.set_meta("loops:2026-12-01", json.dumps([{"id": who, "text": f"Call {who} back", "by": "you"}]))
    favs.set_fav(st, a, True, note=f"{who} note")
    return st, d, a


def test_two_computers_become_one_memory(tmp_path):
    work, wd, _ = memory(tmp_path / "work", "acme", 1_795_000_000.0)
    home, hd, _ = memory(tmp_path / "home", "zeta", 1_795_100_000.0)
    r = merge.merge(home, hd, work, wd)
    assert r == {"screens": 1, "files": 1, "visits": 1, "downloads": 1, "chats": 1, "todos": 1, "favorites": 1, "uploads": 0}
    assert work.search("Quote for zeta") and work.search("Quote for acme")
    rel = work.conn.execute("SELECT image_path FROM captures WHERE dhash = 'hzeta'").fetchone()[0]
    assert decrypt_bytes(work.key, (wd / rel).read_bytes()).endswith(b"zeta")          # re-encrypted for work's key
    assert rel != "shots/2026-12-01/a.jpg.enc"                                       # didn't overwrite work's picture
    todos = json.loads(work.get_meta("loops:2026-12-01"))
    assert {o["id"] for o in todos} == {"acme", "zeta"}
    assert {v["note"] for v in favs.load(work).values()} == {"acme note", "zeta note"}
    again = merge.merge(home, hd, work, wd)                                          # twice adds nothing
    assert all(v == 0 for v in again.values())
    assert work.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 2
    for s in (work, home):
        s.close()


def test_kept_screenshots_follow_the_new_capture_id(tmp_path):
    from deskmemory import uploads
    work, wd, _ = memory(tmp_path / "work", "acme", 1_795_000_000.0)
    home, hd, original = memory(tmp_path / "home", "zeta", 1_795_100_000.0)
    try:
        uploads.keep_shots(home, [original])
        merge.merge(home, hd, work, wd)
        copied = work.conn.execute("SELECT id FROM captures WHERE dhash='hzeta'").fetchone()[0]
        assert original != copied and uploads.kept_shots(work) == {copied}
    finally:
        work.close()
        home.close()


def test_this_computers_page_choices_and_settings_survive_signing_in(tmp_path):
    """12-11: signing in brings the account's memory here; what you picked on this computer
    (sort, Day / Week, the sidebar order, all settings) used to flip back to the account's."""
    work, wd, _ = memory(tmp_path / "work", "acme", 1_795_000_000.0)
    home, hd, _ = memory(tmp_path / "home", "zeta", 1_795_100_000.0)
    work.set_meta("ui:prefs", '{"todayRank": "week"}')
    work.set_meta("ui:nav_order", "nWeek,nToday")
    home.set_meta("ui:prefs", '{"todayRank": "day"}')
    merge.merge(home, hd, work, wd)                       # home = this computer, work = the account's
    assert work.get_meta("ui:prefs") == '{"todayRank": "day"}'
    assert work.get_meta("ui:nav_order") == "nWeek,nToday"           # nothing picked here: theirs stays
    from deskmemory.privacy import load_settings, save_settings
    from deskmemory.web import Api
    mine, theirs = load_settings(hd), load_settings(wd)
    mine.capture_every, mine.shortcuts, mine.exclude_apps = 10, '{"pause": "Ctrl+Alt+P"}', ["KeePass.exe"]
    theirs.capture_every, theirs.exclude_apps = 3, ["Bank.exe"]
    save_settings(wd, theirs)
    Api(home, hd)._keep_this_pc_settings(wd, mine, cloud_on=True)
    got = load_settings(wd)
    assert got.capture_every == 10 and got.shortcuts == '{"pause": "Ctrl+Alt+P"}' and got.cloud_mode == "convenient"
    assert got.exclude_apps == ["KeePass.exe", "Bank.exe"]           # kept out stays kept out
    for s in (work, home):
        s.close()


def test_merge_into_a_memory_without_that_days_folder(tmp_path):
    """12-10: turning on cloud backup merges into the account's backup, which may have no
    folder for a day this computer has screenshots of. It used to fail: FileNotFoundError."""
    work, wd, _ = memory(tmp_path / "work", "acme", 1_795_000_000.0)
    home, hd, _ = memory(tmp_path / "home", "zeta", 1_795_100_000.0)
    import shutil
    shutil.rmtree(wd / "shots")                                   # the account backup: no pictures for that day
    r = merge.merge(home, hd, work, wd)
    assert r["screens"] == 1
    rel = work.conn.execute("SELECT image_path FROM captures WHERE dhash = 'hzeta'").fetchone()[0]
    assert decrypt_bytes(work.key, (wd / rel).read_bytes()).endswith(b"zeta")
    for s in (work, home):
        s.close()


def recording_gate(folder):
    consent.configure(folder, True)
    gate = consent.RecordingGate(folder, recorder.Control(), lambda: None)
    gate.refresh()
    return gate


@pytest.mark.parametrize("manual", ["no", "before", "during"])
def test_a_failed_account_merge_releases_only_its_own_pause(tmp_path, monkeypatch, manual):
    """Preserve pauses requested before or during a merge and remove the incomplete backup."""
    from deskmemory import ask, backup, cloud, drive, restore
    from deskmemory.web import Api
    st, d, _ = memory(tmp_path / "pc", "acme", 1_795_000_000.0)
    gate = recording_gate(d)
    api = Api(st, d, recorder=gate)
    if manual == "before":
        gate.pause(True)
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "tok")
    monkeypatch.setattr(api, "_settings", lambda: NS(ai_relay_url="https://relay"))
    monkeypatch.setattr(cloud, "drive_token", lambda *a: "dt")
    monkeypatch.setattr(cloud, "get_key", lambda *a: b"k" * 32)             # the account has another memory
    monkeypatch.setattr(cloud, "account_backups", lambda *a: [{"id": "x", "name": "b"}])

    monkeypatch.setattr(drive, "download", lambda *a, **kw: None)
    monkeypatch.setattr(backup, "import_all", lambda tmp, target, **kw: target.mkdir())

    def boom(*a, **kw):
        assert gate.control.paused.is_set()
        if manual == "during":
            gate.pause(True)
        raise FileNotFoundError("shots/2026-11-06/a.thumb.jpg.enc.tmp")
    monkeypatch.setattr(merge, "merge", boom)
    with pytest.raises(FileNotFoundError):
        api._link({})
    assert gate.control.paused.is_set() == (manual != "no")
    assert not restore.pending_dir(d).exists()
    gate.pause(False)
    assert not gate.control.paused.is_set()
    st.close()


def test_recording_carries_on_while_the_account_memory_downloads(tmp_path, monkeypatch):
    """12-10: downloading can take minutes; recording only pauses for the merge itself. "Keep
    separate" while it downloads stops it, removes the half-made folder and turns cloud off."""
    from deskmemory import ask, cloud, drive, restore
    from deskmemory.web import Api, JobStopped, _meter
    st, d, _ = memory(tmp_path / "pc", "acme", 1_795_000_000.0)
    paused = []
    api = Api(st, d, recorder=NS(pause=lambda on, **kw: paused.append(on)))
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "tok")
    monkeypatch.setattr(api, "_settings", lambda: NS(ai_relay_url="https://relay"))
    monkeypatch.setattr(cloud, "drive_token", lambda *a: "dt")
    monkeypatch.setattr(cloud, "get_key", lambda *a: b"k" * 32)
    monkeypatch.setattr(cloud, "account_backups", lambda *a: [{"id": "x", "name": "b", "size": 10}])
    job = {"running": True, "kind": "on"}
    seen = []

    def download(token, fid, dest, progress=None, total=0):
        seen.append(list(paused))                        # nothing paused while it comes down
        progress(5, 10)
        job["stop"] = True                               # Keep separate, half-way
        progress(10, 10)
    monkeypatch.setattr(drive, "download", download)
    with pytest.raises(JobStopped):
        api._link(job)
    assert seen == [[]] and not paused and not restore.pending_dir(d).exists()
    st.close()
    with pytest.raises(JobStopped):
        _meter({"stop": True})("download", 1, 2)


def test_the_account_merge_leaves_the_shared_database_free(tmp_path, monkeypatch):
    """12-11: the merge reads this computer's memory through its own connection: the page (and
    its progress bar) never waits minutes for it."""
    import shutil
    import threading
    from deskmemory import ask, backup, cloud, drive, restore
    from deskmemory.web import Api
    acct, ad, _ = memory(tmp_path / "acct", "zeta", 1_795_100_000.0)
    acct_key = acct.key
    acct.close()
    st, d, _ = memory(tmp_path / "pc", "acme", 1_795_000_000.0)
    gate = recording_gate(d)
    api = Api(st, d, recorder=gate)
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "tok")
    monkeypatch.setattr(api, "_settings", lambda: NS(ai_relay_url="https://relay"))
    monkeypatch.setattr(api, "_my_email", lambda: "me@x.com")
    monkeypatch.setattr(api, "_keep_this_pc_settings", lambda *a, **k: None)
    monkeypatch.setattr(drive, "download", lambda *a, **k: 0)
    monkeypatch.setattr(backup, "import_all", lambda tmp, target, **k: shutil.copytree(ad, target, dirs_exist_ok=True))
    monkeypatch.setattr(cloud, "account_backups", lambda t: [{"id": "x", "name": "b"}])
    monkeypatch.setattr(api, "_relay_post", lambda *a: {"ok": True})
    free = []
    real = merge.merge

    def watched(*a, **k):
        got = []
        th = threading.Thread(target=lambda: got.append(api.store.lock.acquire(timeout=1) and (api.store.lock.release() or True)))
        th.start()
        th.join()
        free.append(got == [True])
        return real(*a, **k)
    monkeypatch.setattr(merge, "merge", watched)
    job = {"running": True, "kind": "sync"}
    api._link_merge(job, NS(), "dt", acct_key, {"id": "x", "name": "b", "size": 10})
    assert free == [True] and job["result"]["merged"]["screens"] == 1
    t = Store(restore.pending_dir(d) / "screenmemory.db", key=acct_key)
    assert t.search("Quote for acme") and t.search("Quote for zeta")                 # both, searchable
    t.close()
    assert gate.control.paused.is_set()
    gate.pause(True)
    assert not api.restore_cancel()["ready"]
    assert gate.control.paused.is_set()
    gate.pause(False)
    assert not gate.control.paused.is_set()
    st.close()


def test_returning_device_preserves_original_and_divergent_chat(tmp_path):
    local, ld, _ = memory(tmp_path / "local", "abc", 10000000)
    remote, rd, _ = memory(tmp_path / "remote", "abc", 10000000)
    rel = "shots/2026-12-01/a.jpg.enc"
    (rd / rel).unlink()
    for db, branch in ((local, "left"), (remote, "right")):
        with db.conn:
            db.conn.execute("UPDATE chats SET turns=?", (json.dumps([{"q": "common"}, {"q": branch}]),))
    for _ in range(2):
        merge.merge(local, ld, remote, rd)
        with local.conn:       # what the AI noted from a chat comes a moment later: still the same chat
            local.conn.execute("UPDATE chats SET turns=?", (json.dumps(
                [{"q": "common"}, {"q": "left", "mem": {"changes": [{"id": "a", "op": "new"}]}}]),))
    assert remote.conn.execute("SELECT count(*) FROM captures").fetchone()[0] == 1
    assert decrypt_bytes(remote.key, (rd / rel).read_bytes()).endswith(b"abc")
    assert sorted(json.loads(r[0])[-1]["q"] for r in remote.conn.execute("SELECT turns FROM chats")) == ["left", "right"]
    local.close()
    remote.close()


def test_restart_after_remote_signout_does_not_restore_old_login(tmp_path):
    from deskmemory import restore
    home = tmp_path / "home"
    home.mkdir()
    target = restore.start_fresh(home)
    target.mkdir()
    for marker in restore.KEEP_HERE[:3:2]:
        (home / marker).write_bytes(b"dummy")
    restore.finish_prepare(home, target, {"account": True})
    for marker in restore.KEEP_HERE[:3:2]:
        (home / marker).unlink()
    assert restore.apply_pending(home) and not target.exists()
    assert not any((home / marker).exists() for marker in restore.KEEP_HERE[:3:2])
