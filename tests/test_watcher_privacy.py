"""Automatic desktop collectors use only fake profiles and temporary folders."""
import os
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from deskmemory import browser, files
from deskmemory.privacy import Settings, load_settings, save_settings
from deskmemory.store import Store
from test_browser import T0, fake_chrome, wk


@pytest.fixture
def local(tmp_path, monkeypatch):
    history = fake_chrome(tmp_path)
    monkeypatch.setattr(browser, "find_profiles", lambda *_: [("Chrome", "Default", history)])
    store = Store(tmp_path / "screenmemory.db")
    try:
        yield store, history
    finally:
        store.close()


def control():
    pause = threading.Event()
    pause.generation, pause.resumed_at = 0, 0.
    return SimpleNamespace(paused=pause)


@pytest.mark.parametrize("manual_first", [False, True])
def test_pre_consent_history_requires_explicit_import_with_its_own_cursor(local, manual_first):
    store, _ = local
    kwargs = dict(settings=Settings(), since=T0 + 3600)
    watcher = browser.BrowserWatcher(store.db_path, control=control(), **kwargs)
    if manual_first:
        assert browser.import_past(store, **kwargs) == (2, 1)
        assert not store.get_meta("browser:Chrome:Default:visit")
    assert watcher._poll(store) == (2, 0)
    if not manual_first:
        assert store.conn.execute("SELECT MIN(ts) FROM web_visits").fetchone()[0] == T0 + 3600
        assert not store.conn.execute("SELECT * FROM web_downloads").fetchone()
        assert browser.import_past(store, **kwargs) == (2, 1)
    assert browser.import_past(store, **kwargs) == (0, 0)
    assert watcher._poll(store) == (0, 0)
    assert store.conn.execute("SELECT COUNT(*) FROM web_visits").fetchone()[0] == 4


def test_previously_imported_visits_are_not_duplicated_on_upgrade(local):
    store, _ = local
    assert browser.import_all(store, settings=Settings()) == (4, 1)
    assert browser.import_past(store, since=T0 + 4000, settings=Settings()) == (0, 0)


def test_explicit_import_stops_at_a_revocation_and_resumes_without_duplicates(local, monkeypatch):
    store, history = local
    conn = sqlite3.connect(history)
    with conn:
        conn.executemany("INSERT INTO visits VALUES (?, 2, ?, 0, 0, 0)",
                         [(i, wk(T0 + i)) for i in range(10, 310)])
    conn.close()
    kwargs = dict(since=T0 + 10000, settings=Settings())
    assert browser.import_past(store, active=lambda: False, **kwargs) == (0, 0)
    enabled = threading.Event()
    enabled.set()
    add = store.add_web_visits

    def revoke(batch):
        saved = add(batch)
        enabled.clear()
        return saved

    with monkeypatch.context() as inflight:
        inflight.setattr(store, "add_web_visits", revoke)
        first, downloads = browser.import_past(store, active=enabled.is_set, **kwargs)
    assert 0 < first < 304 and not downloads
    assert browser.import_past(store, **kwargs) == (304 - first, 1)
    assert browser.import_past(store, **kwargs) == (0, 0)


@pytest.mark.parametrize("rule", ["folder", "name", "page", "redirect", "destination", "referrer", "blob"])
def test_all_download_sources_and_targets_honor_exclusions(local, rule):
    store, history = local
    settings = Settings()
    conn = sqlite3.connect(history)
    with conn:
        if rule == "folder":
            settings.exclude_folders = ["d:/users/ron/downloads"]
        elif rule == "name":
            settings.exclude_file_words = ["resume_ron"]
        else:
            settings.exclude_domains = ["private.example"]
            if rule in ("page", "referrer", "blob"):
                field = "referrer" if rule == "referrer" else "tab_url"
                prefix = "blob:" if rule == "blob" else ""
                conn.execute(f"UPDATE downloads SET {field}=?", (prefix + "https://sub.private.example/a",))
            else:
                conn.execute("UPDATE downloads_url_chains SET url=? WHERE chain_index=?",
                             ("https://private.example/path", int(rule == "destination")))
    conn.close()
    assert browser.import_past(store, since=T0 + 3000, settings=settings) == (2, 0)
    assert browser.import_all(store, settings=settings, since=T0 + 3000) == (2, 0)
    assert not store.conn.execute("SELECT * FROM web_downloads").fetchone()


def test_file_visits_and_domains_obey_privacy_rules(local):
    store, history = local
    conn = sqlite3.connect(history)
    with conn:
        conn.execute("UPDATE urls SET url='file:///C:/Hidden%20Dir/ordinary.txt' WHERE id=1")
        conn.execute("UPDATE urls SET url='file:///Users/Test/Secret%20File.pdf' WHERE id=2")
    conn.close()
    settings = Settings(exclude_folders=[r"C:\Hidden Dir"], exclude_file_words=["secret file"],
                        exclude_domains=["cma-cgm.com"])
    assert browser.import_all(store, settings=settings) == (0, 1)


def test_pause_aborts_inflight_read_and_late_events_are_not_reimported(local, monkeypatch):
    store, history = local
    ctl = control()
    watcher = browser.BrowserWatcher(store.db_path, settings=Settings(), control=ctl, since=T0)
    original = browser.read_history
    ctl.paused.set()
    with monkeypatch.context() as paused:
        paused.setattr(browser, "find_profiles", lambda *_: pytest.fail("read during pause"))
        assert watcher._poll(store) == (0, 0)
    ctl.paused.clear()

    def fast_pause(*a, **kwargs):
        result = original(*a, **kwargs)
        ctl.paused.generation += 2
        ctl.paused.resumed_at = T0 + 3601
        return result

    with monkeypatch.context() as inflight:
        inflight.setattr(browser, "read_history", fast_pause)
        assert watcher._poll(store) == (0, 0)
        assert not store.get_meta("browser:Chrome:Default:visit")
    assert watcher._poll(store) == (1, 0)
    store.pause_start(T0)
    store.pause_end(T0 + 3601)
    conn = sqlite3.connect(history)
    with conn:
        conn.execute("INSERT INTO visits VALUES (7, 2, ?, 0, 0, 0)", (wk(T0 + 1000),))
        conn.execute("INSERT INTO downloads SELECT 2, guid, current_path, target_path, start_time, "
                     "received_bytes, total_bytes, state, tab_url, referrer FROM downloads WHERE id=1")
    conn.close()
    restarted = browser.BrowserWatcher(store.db_path, settings=Settings(), control=control(), since=T0)
    assert restarted._poll(store) == (0, 0)
    assert store.conn.execute("SELECT ts FROM web_visits").fetchall() == [(T0 + 7200,)]


def test_filters_changed_during_browser_read_apply_before_first_write(local, tmp_path, monkeypatch):
    store, _ = local
    watcher = browser.BrowserWatcher(store.db_path, settings=Settings(), control=control(), since=T0)
    original = browser.read_history

    def rules_changed(*a, **kwargs):
        result = original(*a, **kwargs)
        save_settings(tmp_path, Settings(exclude_domains=["beamjobs.com"], safe_mode=True))
        return result

    with monkeypatch.context() as inflight:
        inflight.setattr(browser, "read_history", rules_changed)
        assert watcher._poll(store) == (0, 0)
    assert watcher._poll(store) == (2, 0)
    assert store.redact_enabled


def test_first_snapshot_filters_root_files_time_and_persisted_pauses(local, tmp_path):
    store, _ = local
    root = tmp_path / "watched"
    hidden = root / "excluded"
    hidden.mkdir(parents=True)
    for path, ts in ((root / "old.txt", T0 - 1), (root / "allowed.txt", T0),
                     (root / "Private file.txt", T0 + 10), (hidden / "hidden.txt", T0 + 10),
                     (root / "paused.txt", T0 + 25)):
        path.touch()
        os.utime(path, (ts, ts))
    store.pause_start(T0 + 20)
    store.pause_end(T0 + 30)
    settings = Settings(exclude_file_words=["private"], exclude_folders=[str(hidden)], safe_mode=True)
    save_settings(tmp_path, settings)
    watcher = files.FileWatcher(store.db_path, [root, hidden], control=control(), since=T0, settings=settings)
    watcher._initial_snapshot(store)
    assert store.redact_enabled
    assert store.get_meta("snapshot_done")
    rows = store.conn.execute("SELECT path FROM file_events").fetchall()
    assert len(rows) == 1 and rows[0][0].endswith("allowed.txt")


def test_file_observer_drops_paused_events_and_writer_rechecks_rules(local, tmp_path, monkeypatch):
    store, _ = local
    ctl = control()
    watcher = files.FileWatcher(store.db_path, [tmp_path], take_snapshot=False, control=ctl,
                                settings=Settings(), since=T0 - 5)
    handlers = []
    observer = SimpleNamespace(schedule=lambda h, *a, **kw: handlers.append(h), start=lambda: None)
    monkeypatch.setattr("watchdog.observers.Observer", lambda: observer)
    monkeypatch.setattr(watcher._writer, "start", lambda: None)
    watcher.start()
    ctl.paused.set()
    handlers[0].on_any_event(SimpleNamespace(event_type="created", src_path="paused.txt", is_directory=False))
    assert watcher.q.empty()
    ctl.paused.clear()
    ctl.paused.generation = 2
    ctl.paused.resumed_at = T0
    save_settings(tmp_path, Settings(exclude_file_words=["new-secret"]))
    for ts, name in ((T0 - 1, "late.txt"), (T0 + 1, "new-secret.txt"), (T0 + 2, "allowed.txt")):
        watcher.q.put((ts, "created", str(tmp_path / name), None, False))
    watcher._stop.set()
    watcher._run_writer()
    rows = store.conn.execute("SELECT path FROM file_events").fetchall()
    assert len(rows) == 1 and rows[0][0].endswith("allowed.txt")


@pytest.mark.parametrize("reused", [False, True])
def test_renaming_excluded_folder_keeps_old_names_out_of_activity(local, tmp_path, reused, capsys, monkeypatch):
    store, _ = local
    root = tmp_path / "watched"
    old, new = root / "hidden", root / "renamed"
    settings = Settings(exclude_folders=[str(old)])
    save_settings(tmp_path, settings)
    watcher = files.FileWatcher(store.db_path, [root], take_snapshot=False, control=control(), settings=settings)
    monkeypatch.setattr(files, "time", SimpleNamespace(time=lambda: T0 + .6))

    def event(offset, kind, src, dest=None, directory=False):
        watcher.q.put((T0 + offset, kind, str(src), str(dest) if dest else None, directory))

    # Pending creates and deletes don't flush until the watcher stops.
    event(0, "created", old / "pending.pdf")
    event(.1, "moved", old, new, True)
    event(.2, "moved", old / "secret.pdf", new / "secret.pdf")
    event(.3, "deleted", old / "delayed.pdf")
    event(.4, "modified", new / "other.pdf")
    if reused:
        event(.5, "created", old, directory=True)
        event(.55, "created", old / "public.pdf")
    event(.6, "created", root / "visible.pdf")
    watcher._stop.set()
    watcher._run_writer()  # includes the final coalescer flush

    assert load_settings(tmp_path).exclude_folders == [str(new)]
    assert str(old) not in capsys.readouterr().out
    rows = store.conn.execute("SELECT kind, path, src_path FROM file_events").fetchall()
    assert all(kind == "created" and src is None for kind, _, src in rows)
    expected = {"visible.pdf", "public.pdf"} if reused else {"visible.pdf"}
    assert sorted(os.path.basename(path) for _, path, _ in rows) == sorted(expected)


def test_late_child_move_is_private_but_removing_exclusion_takes_effect(local, tmp_path, monkeypatch):
    store, _ = local
    old, new = tmp_path / "private", tmp_path / "renamed"
    settings = Settings(exclude_folders=[str(old)])
    save_settings(tmp_path, settings)
    watcher = files.FileWatcher(store.db_path, [tmp_path], take_snapshot=False, control=control(), settings=settings)
    watcher.q.put((T0, "moved", str(old), str(new), True))
    # Watchdog recursively emits a child move for each file in the renamed folder.
    watcher.q.put((T0 + 15, "moved", str(old / "late.pdf"), str(new / "late.pdf"), False))
    watcher.q.put((T0 + 16, "modified", str(new / "allowed.pdf"), None, False))
    get = watcher.q.get

    def next_event(timeout):
        event = get(timeout=timeout)
        if event[1] == "modified":
            save_settings(tmp_path, Settings())  # explicitly remove the new exclusion
        return event

    monkeypatch.setattr(watcher.q, "get", next_event)
    watcher._stop.set()
    watcher._run_writer()
    assert load_settings(tmp_path).exclude_folders == []
    rows = store.conn.execute("SELECT kind, path FROM file_events").fetchall()
    assert [(kind, os.path.basename(path)) for kind, path in rows] == [("modified", "allowed.pdf")]
