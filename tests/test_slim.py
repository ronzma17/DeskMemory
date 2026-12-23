"""Histories from before 12-22 are converted while everything goes on (slim.py). Not a character may
be lost, whatever happens meanwhile, and until the last moment the old tables are the ones that count."""
import random
from contextlib import closing, contextmanager

import pytest
from older_history import older

from deskmemory import jobs, links, retention, slim
from deskmemory.store import Store

KEY = bytes(range(32))
NOON = 1_770_897_600.0


@pytest.fixture(autouse=True)
def tiny(monkeypatch):
    """Packs of 8 and 10 lines a step, so that a few dozen screenshots take many steps."""
    monkeypatch.setattr(links, "SIZE", 8)
    monkeypatch.setattr(links, "GROUP", 2)
    monkeypatch.setattr(slim, "_LINES", 10)
    monkeypatch.setattr(slim.time, "sleep", lambda _: None)


@pytest.fixture
def history(tmp_path):
    with closing(older(tmp_path / "screenmemory.db", KEY)) as store:
        for i in range(60):
            shot(store, i)
        yield store


def shot(store, i, *more):
    return store.add(ts=NOON + i * 5, app="Mail", window_title="Inbox", image_path="", dhash="0", size=(9, 9),
                     text="\n".join(("菜单 menu", f"page {i // 3}", f"发票 {i}", *more)))


def everything(store):
    """What was on every screenshot, and what searches say."""
    ids = [i for (i,) in store.conn.execute("SELECT id FROM captures")]
    found = {q: [(h.id, h.frames, h.snippet) for h in store.search(q, 99)] for q in ("menu", "page 1", "发票", "发票 7", "e", "nowhere")}
    return {i: store.capture_text(i) for i in ids}, found


def finished(store):
    assert store.links.state() and not slim.due(store)
    names = {name for (name,) in store.conn.execute("SELECT name FROM sqlite_master")}
    assert not [name for name in names if name.startswith("slim") or "fts2" in name or name in ("links_gone", "idx_capture_lines_capture")]
    assert not store.conn.execute("SELECT key FROM meta WHERE key LIKE 'slim%'").fetchall()
    with store.conn:
        store.conn.execute("INSERT INTO lines_fts(lines_fts, rank) VALUES('integrity-check', 1)")
    assert store.conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    return True


def test_nothing_changes_for_anybody(history, tmp_path):
    before = everything(history)
    with closing(Store(history.db_path, key=KEY)) as window:            # stays open all the time, like the app's own
        assert everything(window) == before
        assert slim.run(history, tmp_path) is True
        assert finished(history) and everything(history) == before
        assert everything(window) == before
        assert history.get_meta(retention.COMPACT_OWED) == ""
        latest = shot(window, 60)
        assert latest == 61 and history.search("menu", 99)[0].frames == 61 and history.capture_text(latest).startswith("Inbox\n菜单menu")


def test_it_is_much_smaller(tmp_path, monkeypatch):
    monkeypatch.setattr(links, "SIZE", 256)
    monkeypatch.setattr(slim, "_LINES", 5000)
    page = [f"row {i} of a sheet with {i * 7919 % 1000} boxes" for i in range(100)]
    with closing(older(tmp_path / "screenmemory.db", KEY)) as store:
        for i in range(300):
            page[i % 100] = f"changed {i}"
            shot(store, i, *page)
        store.compact()
        before, size = everything(store), store.db_path.stat().st_size
        assert slim.run(store, tmp_path) is True and everything(store) == before
        assert store.db_path.stat().st_size < size / 2


def test_it_goes_on_from_where_it_was_stopped(history, tmp_path):
    before, steps = everything(history), 0
    while True:
        with closing(Store(history.db_path, key=KEY)) as again:         # the app was closed and opened
            assert everything(again) == before and again.links.state() is None
            calls = []
            done = slim.run(again, tmp_path, stop=lambda: len(calls) > 1 or calls.append(1))
        steps += 1
        if done:
            break
    assert steps > 6 and finished(history) and everything(history) == before


@pytest.mark.parametrize("seed", range(6))
def test_saving_and_deleting_meanwhile(history, tmp_path, seed):
    """Next to a history that isn't converted and gets the same changes."""
    r = random.Random(seed)
    with closing(older(tmp_path / "control.db", KEY)) as control:
        for i in range(60):
            shot(control, i)
        n, more = 60, True
        while more:
            for _ in range(r.randint(0, 4)):
                more = more and slim.step(history)
            kind = r.random()
            if kind < .4:
                for n in range(n, n + r.randint(1, 5)):
                    extra = [f"note {r.randrange(9)}"] * r.randint(0, 1)
                    assert shot(history, n, *extra) == shot(control, n, *extra)
                n += 1
            elif kind < .9:
                ids = [i for (i,) in control.conn.execute("SELECT id FROM captures")]
                # Often the newest: their lines have the highest numbers, which are then given out again.
                gone = ids[-r.randint(1, 6):] if r.random() < .5 else r.sample(ids, min(len(ids), r.randint(1, 9)))
                for store in (history, control):
                    store.delete_captures(gone)
            elif kind > .97:
                for store in (history, control):
                    store.delete_everything()
            assert everything(history) == everything(control)
        while slim.step(history):
            pass
        slim.swap(history)
        assert finished(history) and everything(history) == everything(control)
        assert {t for t, in history.conn.execute("SELECT text FROM lines")} == {t for t, in control.conn.execute("SELECT text FROM lines")}


@pytest.mark.parametrize("damage", [
    "DELETE FROM link_packs WHERE pack = 2",
    "UPDATE link_packs SET data = (SELECT data FROM link_packs WHERE pack = 4) WHERE pack = 2",     # as many links, other lines
    "INSERT INTO lines_fts2(lines_fts2, rowid, text) SELECT 'delete', id, text FROM lines WHERE id = 5",
    "INSERT INTO lines_fts2(lines_fts2) VALUES('delete-all')",
])
def test_if_the_two_dont_agree_the_old_tables_stay(history, tmp_path, monkeypatch, damage):
    before = everything(history)
    real = slim.swap

    def damaged(store):
        with store.conn:
            store.conn.execute(damage)
        real(store)
    monkeypatch.setattr(slim, "swap", damaged)
    for tries in (1, 2):
        assert slim.due(history)
        with pytest.raises(slim.Mismatch):
            slim.run(history, tmp_path)
        assert not history.conn.in_transaction and history.links.state() is None and everything(history) == before
        assert history.get_meta(slim.FAILED) == str(tries) and history.get_meta(slim.PACKED) is None
    assert not slim.due(history)
    monkeypatch.undo()
    assert shot(history, 60) and everything(history)[1]["menu"][0][1] == 61


def test_a_history_that_an_older_version_read_again_starts_over(history, tmp_path):
    """tools/renormalize.py: every line gets a new number, and the packs would point at the wrong ones."""
    history.delete_captures([1, 2, 3])
    while slim.step(history):
        pass
    texts = [(i, history.links.texts([i])[i]) for (i,) in history.conn.execute("SELECT id FROM captures ORDER BY id DESC").fetchall()]
    with history.conn:
        for table in ("capture_lines", "lines"):
            history.conn.execute(f"DELETE FROM {table}")
        history.conn.execute("INSERT INTO lines_fts(lines_fts) VALUES('delete-all')")
        for cid, lines in texts:
            history._link_lines(cid, [text for _, text in lines])
    before = everything(history)
    with pytest.raises(slim.Mismatch):
        slim.swap(history)
    assert history.links.state() is None and everything(history) == before
    assert slim.run(history, tmp_path) is True and finished(history) and everything(history) == before


def test_it_steps_aside(history, tmp_path, monkeypatch):
    before = everything(history)
    with jobs.heavy("clean"):                                           # the same thread may go on inside: ask another one
        assert not run_elsewhere(history, tmp_path)
    monkeypatch.setattr(jobs, "free_bytes", lambda _: jobs.SPARE - 1)
    assert slim.run(history, tmp_path) is False and history.get_meta(slim.PACKED) is None
    monkeypatch.undo()
    assert slim.run(history, tmp_path, seconds=-1) is False
    assert slim.run(history, tmp_path, stop=lambda: True) is False
    assert everything(history) == before and slim.due(history)


def run_elsewhere(store, folder):
    import threading
    out = []

    def work():
        with closing(Store(store.db_path, key=KEY)) as mine:
            out.append(slim.run(mine, folder))
    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    return out[0]


def test_the_last_part_is_quiet_and_compacting_waits_for_room(history, tmp_path, monkeypatch):
    order = []

    @contextmanager
    def quiet():
        order.append("quiet")
        yield
        order.append("over")
    monkeypatch.setattr(jobs, "free_bytes", lambda _: jobs.SPARE)       # enough to work, not enough for a copy
    monkeypatch.setattr(retention, "COMPACT_SPARE", 2 * jobs.SPARE)
    monkeypatch.setattr(Store, "compact", lambda self: order.append("compact"))
    assert slim.run(history, tmp_path, quiet=quiet) is False and slim.due(history)
    assert order == ["quiet", "over"] and history.get_meta(retention.COMPACT_OWED) == "1"
    monkeypatch.setattr(retention, "COMPACT_SPARE", 0)
    assert slim.run(history, tmp_path, quiet=quiet) is True and finished(history)
    assert order[2:] == ["quiet", "compact", "over"] and history.get_meta(retention.COMPACT_OWED) == ""


def test_links_of_screenshots_that_are_gone_dont_stand_in_the_way(history, tmp_path):
    """Something an old version could have left behind: no screenshot, but its links are still there."""
    with history.conn:
        history.conn.execute("DELETE FROM captures WHERE id BETWEEN 14 AND 35 OR id IN (3, 41)")
    before = everything(history)
    assert len(before[0]) == 60 - 24 and slim.run(history, tmp_path) is True
    assert finished(history) and everything(history) == before
    assert shot(history, 60) == 61 and history.search("menu", 99)[0].frames == 37


def test_what_doesnt_need_it(tmp_path):
    with closing(Store(tmp_path / "new.db", key=KEY)) as new:
        assert not slim.due(new) and new.links.state() == (0, "new")
    with closing(older(tmp_path / "empty.db", KEY)) as empty:
        assert slim.run(empty, tmp_path) is True and finished(empty)
        assert shot(empty, 1) == 1 and everything(empty)[1]["menu"] == [(1, 1, "菜单[menu]")]
    with closing(older(tmp_path / "first.db", KEY)) as first:                # from before 11-10. tools/migrate_v2.py comes first
        first.conn.execute("CREATE VIRTUAL TABLE captures_fts USING fts5(text, window_title)")
        assert not slim.due(first)
