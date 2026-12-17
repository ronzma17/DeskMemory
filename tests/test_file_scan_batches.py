"""Exercise the file writer synchronously, with no OS observer or real user data."""
import weakref

import pytest

from deskmemory import files
from deskmemory.recorder import Control
from deskmemory.store import Store


def test_previous_batch_released_before_next_read_and_live_queue(tmp_path, monkeypatch):
    watcher = files.FileWatcher(tmp_path / "screenmemory.db", [tmp_path], control=Control())
    references = []
    batches = []
    live = str(tmp_path / "live.txt")

    def scan(*args, **kwargs):
        for i in range(1501):
            if i % 500 == 0:
                assert all(ref() is None for ref in references)
                references.clear()
            event = files.FileEvent(1, "snapshot", str(tmp_path / f"{i}.txt"), mtime=1)
            references.append(weakref.ref(event))
            yield event
            del event
            if i == 250:
                watcher.q.put((2, "modified", live, None, False))

    real_add = Store.add_file_events

    def add(store, events):
        if events[0].kind == "snapshot":
            batches.append(len(events))
        else:
            assert all(ref() is None for ref in references)
            assert store.get_meta("snapshot_done")
            assert events[0].path == live
            watcher._stop.set()
        return real_add(store, events)

    monkeypatch.setattr(files, "snapshot", scan)
    monkeypatch.setattr(Store, "add_file_events", add)
    # Fail promptly if the writer tries to wait again after the one live event.
    next_event = watcher.q.get

    def get(timeout):
        assert not watcher.q.empty()
        return next_event(block=False)

    monkeypatch.setattr(watcher.q, "get", get)
    watcher._run_writer()
    assert batches == [500, 500, 500, 1]
    assert watcher.saved == 1


@pytest.mark.parametrize("interrupt", ["stop", "pause", "pause_resume"])
def test_interrupted_batch_discarded_and_snapshot_not_marked_done(tmp_path, monkeypatch, interrupt):
    control = Control()
    watcher = files.FileWatcher(tmp_path / "screenmemory.db", [tmp_path], control=control)

    def scan(*args, active, **kwargs):
        for i in range(520):
            yield files.FileEvent(1, "snapshot", str(tmp_path / f"{i}.txt"))
        if interrupt == "stop":
            watcher._stop.set()
        else:
            control.paused.set()
            if interrupt == "pause_resume":
                control.paused.clear()
        assert not active()

    monkeypatch.setattr(files, "snapshot", scan)
    store = Store(watcher.db_path)
    try:
        watcher._initial_snapshot(store)
        assert store.conn.execute("SELECT COUNT(*) FROM file_events").fetchone()[0] == 500
        assert not store.get_meta("snapshot_done")
    finally:
        store.close()


def test_retry_rechecks_pause_and_filename_exclusion(tmp_path, monkeypatch):
    watcher = files.FileWatcher(tmp_path / "screenmemory.db", [tmp_path], control=Control())
    events = [files.FileEvent(10, "snapshot", str(tmp_path / f"{name}.txt"), mtime=i)
              for i, name in enumerate(("secret", "paused", "visible"))]
    monkeypatch.setattr(files, "snapshot", lambda *a, **kw: iter(events))
    store = Store(watcher.db_path)
    calls = []

    def pause_lookup(ts):
        if not calls:
            calls.append(ts)
            raise RuntimeError("database is locked")
        return ts == 1

    monkeypatch.setattr(store, "in_pause", pause_lookup)
    monkeypatch.setattr(watcher._stop, "wait", lambda _: watcher.exclude_file_words.append("secret"))
    try:
        watcher._initial_snapshot(store)
        assert store.get_meta("snapshot_done")
        rows = store.conn.execute("SELECT path FROM file_events").fetchall()
        assert len(rows) == 1 and rows[0][0].endswith("visible.txt")
    finally:
        store.close()
