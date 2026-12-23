"""12-11: heavy jobs one at a time (with "X is still running" instead of a clash), enough free
disk before writing, and settings that suit the computer."""
import threading
import time

import pytest

from deskmemory import advice, backup, busy, cloud, jobs, retention
from deskmemory.privacy import Settings
from test_forget import api_of
from test_upload_cut_off import _packs, google, memory, quick_polls  # noqa: F401  (fixtures)


def test_a_heavy_job_you_start_is_told_what_runs_instead_of_clashing(tmp_path):
    api = api_of(tmp_path)
    choice = {**api.storage_plan()["choices"][0], "smart_storage": True}
    started, release = threading.Event(), threading.Event()

    def upkeep():
        with jobs.heavy("upkeep"):
            started.set()
            release.wait(5)
    threading.Thread(target=upkeep).start()
    started.wait(2)
    try:
        assert api.storage_clean(choice) == {"error": "busy", "busy_with": "upkeep"}
        assert api.forget({"all": True}) == {"error": "busy", "busy_with": "upkeep"}
        assert api.backup_now()["busy_with"] == "upkeep"
        assert api.settings()["lang"]                       # the rest of the app goes on as usual
    finally:
        release.set()
    time.sleep(0.1)
    assert "error" not in api.storage_clean(choice)
    assert api.forget({"all": True})["deleted"] == 0       # the ticket wasn't used up by "busy"


def test_the_automatic_ones_wait_their_turn():
    order = []

    def upkeep():
        with jobs.heavy("upkeep"):
            order.append("upkeep")
    with jobs.heavy("clean"):
        t = threading.Thread(target=upkeep)
        t.start()
        time.sleep(0.2)
        order.append("clean done")
    t.join(2)
    assert order == ["clean done", "upkeep"] and jobs.running() == ""


def test_the_same_job_can_go_on_inside_itself():
    with jobs.heavy("upkeep"):
        with jobs.heavy("backup", wait=False):            # the weekly upkeep: clean-up, then backup
            assert jobs.running() == "upkeep"
    assert jobs.running() == ""


def test_not_enough_disk_stops_before_writing_and_leaves_nothing(memory, monkeypatch, tmp_path):
    d, s = memory
    monkeypatch.setattr(jobs, "free_bytes", lambda p: 100 * 1024 * 1024)
    out = tmp_path / "out" / "b.smbak"
    with pytest.raises(jobs.DiskFull):
        backup.export_all(d, d / "screenmemory.db", s.key, out, with_recovery=False)
    assert not list(d.glob("export-snapshot*")) and not out.parent.exists() or not list(out.parent.iterdir())


def test_a_pack_failing_half_way_leaves_nothing(memory, monkeypatch, tmp_path):
    d, s = memory
    out = tmp_path / "b.smbak"

    def boom(done, total):
        if done:
            raise OSError(28, "No space left on device")
    with pytest.raises(OSError):
        backup.export_all(d, d / "screenmemory.db", s.key, out, with_recovery=False, progress=boom)
    assert not out.exists() and not (tmp_path / "b.smbak.tmp").exists() and not list(d.glob("export-snapshot*"))
    assert jobs.running() == ""


def test_cloud_off_stops_an_automatic_upload_waiting_for_a_game(google, memory, monkeypatch, quick_polls):
    d, s = memory
    monkeypatch.setattr(busy, "busy", lambda: "game")                 # it would wait for hours
    err = []

    def auto():                                    # its own connection, like the recorder's
        from deskmemory.store import Store
        st = Store(d / "screenmemory.db")
        try:
            cloud.cloud_backup(st, d, d / "screenmemory.db", Settings(), now=1e9)
        except Exception as e:
            err.append(e)
        finally:
            st.close()
    t = threading.Thread(target=auto)
    t.start()
    time.sleep(0.3)
    assert cloud._ONE_AT_A_TIME.locked(), err
    assert cloud.stop_running(timeout=5)
    t.join(5)
    assert isinstance(err[0], cloud.Stopped) and not google.files and _packs(d) == []
    assert not cloud.STOP.is_set()


class Meta:
    def __init__(self, **kw):
        self.m = dict(kw)

    def get_meta(self, k):
        return self.m.get(k)

    def set_meta(self, k, v):
        self.m[k] = v


GB = retention.GB


def test_a_nearly_full_disk_cleans_up_daily_and_goes_back_with_room(tmp_path):
    st = Meta(**{retention.CONFIRMED: "1"})
    assert retention.fit_to_disk(st, tmp_path, now=1e9, free=200 * GB) == ""
    assert retention.fit_to_disk(st, tmp_path, now=1e9, free=12 * GB) == "auto"
    assert retention.auto_every(st) == 1
    assert '"tidyday"' in st.m["notices"] and '"auto"' in st.m["notices"]
    assert retention.fit_to_disk(st, tmp_path, now=1e9 + 3600, free=11 * GB) == ""      # said once
    assert retention.fit_to_disk(st, tmp_path, now=1e9 + 7200, free=20 * GB) == ""      # not yet roomy
    assert retention.fit_to_disk(st, tmp_path, now=1e9 + 9000, free=40 * GB) == "back"
    assert retention.auto_every(st) == 3
    retention.fit_to_disk(st, tmp_path, free=50 * GB)
    assert retention.auto_every(st) == 7


def test_legacy_fixed_interval_and_disabled_cleanup_are_preserved(tmp_path):
    old = Meta(**{retention.CONFIRMED: "1", retention.EVERY: "31"})
    assert retention.fit_to_disk(old, tmp_path, free=10 * GB) == "ask"
    assert retention.auto_every(old) == 31
    off = Meta(**{retention.CONFIRMED: "0"})
    retention.fit_to_disk(off, tmp_path, free=0)
    assert off.get_meta(retention.CONFIRMED) == "0" and not retention.auto_due(off)


def test_a_choice_the_user_made_is_only_questioned_rarely(tmp_path):
    st = Meta(**{retention.CONFIRMED: "1", retention.EVERY: "14", retention.EVERY_BY: "user"})
    assert retention.fit_to_disk(st, tmp_path, now=1e9, free=8 * GB) == "ask"
    assert retention.auto_every(st) == 14                          # theirs: unchanged
    import json
    items = json.loads(st.m["notices"])
    items[0]["read"] = True
    st.m["notices"] = json.dumps(items)
    assert retention.fit_to_disk(st, tmp_path, now=1e9 + 86400, free=8 * GB) == ""
    assert retention.fit_to_disk(st, tmp_path, now=1e9 + 15 * 86400, free=8 * GB) == "ask"
    off = Meta()
    assert retention.fit_to_disk(off, tmp_path, now=1e9, free=8 * GB) == "off"


def test_picking_how_often_in_settings_makes_it_the_users(tmp_path):
    api = api_of(tmp_path)
    api.storage_settings({"every": 3})
    with api.store.lock:
        assert api.store.get_meta(retention.EVERY_BY) == "user"


def test_what_suits_this_pc():
    assert advice.suggest({"ram": 16 * GB, "cores": 8, "free": 300 * GB, "up_rate": 5_000_000}) == {}
    s = advice.suggest({"ram": 4 * 2 ** 30, "cores": 2, "free": 9 * GB, "up_rate": 300_000})
    assert s["capture_every"]["value"] == 10 and s["capture_every"]["why"][0] == "ram"
    assert s["every"] == {"value": 1, "why": ["free", "9 GB"]}
    assert s["cloud_every_min"]["value"] == 180
    assert advice.suggest({"free": 40 * GB, "up_rate": 1_000_000}) == {
        "every": {"value": 3, "why": ["free", "40 GB"]}, "cloud_every_min": {"value": 60, "why": ["up", "8 Mbit/s"]}}
    assert advice.suggest({}) == {}                                # can't tell: no advice


def test_settings_carry_the_advice(tmp_path):
    api = api_of(tmp_path)
    s = api.settings()["suits"]
    assert "_pc" in s and s["_pc"]["cores"] >= 1


def test_an_update_waits_for_a_backup_to_finish(tmp_path, monkeypatch):
    api = api_of(tmp_path)
    api.UPDATE_POLL = 0.05
    u = api._updater()
    u._set(phase="ready")
    quits = []
    monkeypatch.setattr(u, "install", lambda q: quits.append(1) or u.snapshot())
    with jobs.heavy("backup"):
        r = api.update_install()
        assert r["waiting"] == "backup" and quits == []
        time.sleep(0.2)
        assert quits == []
    for _ in range(40):
        if quits:
            break
        time.sleep(0.05)
    assert quits == [1] and not u.snapshot()["waiting"]


def test_a_new_user_hears_about_the_pc_from_day_three(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "free_bytes", lambda _: 10 * GB)
    api = api_of(tmp_path)
    st = api.store
    with st.lock:
        st.set_meta(retention.CONFIRMED, "1")
        after = jobs.settled_at(st)                                   # no screenshots yet: 3 days from now
        assert after > time.time() + 2.9 * 86400
        assert retention.fit_to_disk(st, tmp_path, after=after) == "auto"
        assert retention.auto_every(st) == 1                           # adjusted at once, quietly
    assert api.notices()["unread"] == 0 and api.notices()["items"] == []
    api.notice_op({"op": "read", "all": True})                         # reading all doesn't touch it
    with st.lock:
        import json
        items = json.loads(st.get_meta("notices"))
        assert items[0]["kind"] == "tidyday" and not items[0]["read"]
        items[0]["after"] = time.time() - 1                            # day 3
        st.set_meta("notices", json.dumps(items))
    n = api.notices()
    assert n["unread"] == 1 and n["items"][0]["kind"] == "tidyday" and n["items"][0]["args"][1] == "auto"


def test_suggestions_for_a_light_pc_once_per_setting(tmp_path, monkeypatch):
    api = api_of(tmp_path)
    monkeypatch.setattr(advice, "facts", lambda d, s=None: {"ram": 4 * 2 ** 30, "cores": 4, "free": 300 * GB, "up_rate": 300_000})
    s = Settings()
    s.cloud_mode = "convenient"
    with api.store.lock:
        assert advice.tell(api.store, tmp_path, s) == ["capture_every"]
        assert advice.tell(api.store, tmp_path, s) == []                # the cloud one waits until that's read
    api.notice_op({"op": "read", "all": True})
    with api.store.lock:
        assert advice.tell(api.store, tmp_path, s) == ["cloud_every_min"]
    api.notice_op({"op": "read", "all": True})
    with api.store.lock:
        assert advice.tell(api.store, tmp_path, s) == []                # each once, ever
    items = api.notices()["items"]
    assert [x["args"][:2] for x in items] == [["cloud_every_min", "180"], ["capture_every", "10"]]
    s2 = Settings()
    s2.capture_every = 3                                                 # they picked one: no advice
    api2 = api_of(tmp_path / "b")
    with api2.store.lock:
        assert advice.tell(api2.store, tmp_path, s2) == []


def test_progress_answers_while_a_merge_holds_the_database(tmp_path):
    api = api_of(tmp_path)
    first = api.cloud_status()                                   # read once while free
    api._cloud.update(running=True, kind="sync", step="merge", phase="merge", n=400, of=13463)
    held, done = threading.Event(), threading.Event()

    def merge():
        with api.store.lock:
            held.set()
            done.wait(10)
    th = threading.Thread(target=merge)
    th.start()
    held.wait(5)
    t0 = time.time()
    st = api.cloud_status()
    took = time.time() - t0
    done.set()
    th.join()
    assert took < 2, took                                        # used to wait for the whole merge
    assert st["busy"] and st["step"] == "merge" and st["n"] == 400 and st["of"] == 13463
    assert st["device"] == first["device"]                        # the database part: last one read


def test_the_upload_after_a_merge_is_a_job_the_page_shows(tmp_path, monkeypatch):
    api = api_of(tmp_path)
    seen = []

    def once(s, full=False, progress=None, gentle=False):
        progress("upload", 5, 10)
        seen.append((dict(api._cloud), api._busy_with(), gentle))
        return {"bytes": 10}
    monkeypatch.setattr(api, "_cloud_backup_once", once)
    with api.store.lock:
        api.store.set_meta(cloud.UPLOAD_PENDING, "1")
    monkeypatch.setattr(api, "_settings", lambda: Settings(cloud_mode="off"))
    api._upload_merged(delay=0)
    assert not seen and api.store.get_meta(cloud.UPLOAD_PENDING) == "1"
    monkeypatch.setattr(api, "_settings", lambda: Settings(cloud_mode="convenient"))
    api._upload_merged(delay=0)
    st, busy, gentle = seen[0]
    assert st["kind"] == "merged_up" and st["running"] and st["n"] == 5 and busy == "merged_up" and gentle
    assert api._cloud["done"] and not api._cloud["running"]
    with api.store.lock:
        assert api.store.get_meta(cloud.UPLOAD_PENDING) == ""


def test_a_waiting_job_says_what_it_waits_for(tmp_path):
    api = api_of(tmp_path)
    api._cloud.update(running=True, kind="sync", step="backup", phase="wait")
    assert api.cloud_status()["wait_for"] is None
    with jobs.heavy("upkeep"):
        assert api.cloud_status()["wait_for"] == "upkeep"
    api._cloud.update(phase="upload")
    with jobs.heavy("upkeep"):
        assert api.cloud_status()["wait_for"] is None


def test_first_run_snapshot_retries_when_db_is_locked(tmp_path, monkeypatch):
    from deskmemory.files import FileEvent, FileWatcher
    from deskmemory.store import Store

    db = tmp_path / "screenmemory.db"
    st = Store(db)
    st.close()
    monkeypatch.setattr("deskmemory.files.snapshot", lambda roots, exc=(): [
        FileEvent(time.time(), "snapshot", str(tmp_path / f"f{i}.txt"), size=1) for i in range(3)
    ])
    calls = {"n": 0}
    real = Store.add_file_events

    def flaky(self, events, batch=500):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("database is locked")
        return real(self, events, batch=batch)
    monkeypatch.setattr(Store, "add_file_events", flaky)
    w = FileWatcher(db, [tmp_path], take_snapshot=True)
    monkeypatch.setattr(w._stop, "wait", lambda s=None: False)
    th = threading.Thread(target=w._run_writer, daemon=True)
    th.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        s2 = Store(db)
        done = s2.get_meta("snapshot_done")
        s2.close()
        if done:
            break
        time.sleep(0.05)
    w._stop.set()
    th.join(timeout=5)
    assert calls["n"] >= 3
    s3 = Store(db)
    assert s3.get_meta("snapshot_done") is not None
    assert s3.conn.execute("SELECT COUNT(*) FROM file_events").fetchone()[0] == 3
    s3.close()


def test_big_browser_import_does_not_lock_out_file_events(tmp_path):
    from types import SimpleNamespace as NS
    from deskmemory.files import FileEvent
    from deskmemory.store import Store

    db = tmp_path / "screenmemory.db"
    s0 = Store(db)
    s0.close()
    visits = [NS(ts=1_795_000_000.0 + i, browser="chrome", url=f"https://ex.com/{i}",
                 title=f"Page {i}", domain="ex.com", duration=5) for i in range(1200)]
    events = [FileEvent(1_795_000_000.0 + i, "snapshot", str(tmp_path / f"doc{i}.pdf"), size=10) for i in range(300)]
    errs = []

    def do_browser():
        s = Store(db)
        try:
            s.add_web_visits(visits, batch=100)
        except Exception as e:
            errs.append(("browser", e))
        finally:
            s.close()

    def do_files():
        s = Store(db)
        try:
            s.add_file_events(events, batch=100)
        except Exception as e:
            errs.append(("files", e))
        finally:
            s.close()

    t1, t2 = threading.Thread(target=do_browser), threading.Thread(target=do_files)
    t1.start(); t2.start(); t1.join(timeout=30); t2.join(timeout=30)
    assert errs == [], errs
    st = Store(db)
    assert st.conn.execute("SELECT COUNT(*) FROM web_visits").fetchone()[0] == 1200
    assert st.conn.execute("SELECT COUNT(*) FROM file_events").fetchone()[0] == 300
    st.close()
