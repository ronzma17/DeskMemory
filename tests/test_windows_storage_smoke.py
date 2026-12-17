"""Exercise the installed Windows libraries using only disposable, synthetic data."""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hmac import compare_digest
from threading import Barrier, Event
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="requires Windows DPAPI and file sharing")


@pytest.fixture
def home(tmp_path, monkeypatch):
    from deskmemory.config import Config

    root = tmp_path / "DeskMemory test"
    root.mkdir()
    monkeypatch.setenv("DESKMEMORY_HOME", str(root))
    monkeypatch.setenv("SCREENMEMORY_HOME", str(root))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert Config().data_dir == root
    return root


def test_dpapi_sqlcipher_reopen(home):
    import win32crypt
    from deskmemory.crypto import KEY_FILE, is_plain_sqlite
    from deskmemory.store import Store

    db = home / "screenmemory.db"
    marker = "syntheticzebrasmoke"
    with closing(Store(db)) as store:
        assert store.conn.execute("PRAGMA cipher_version").fetchone()
        blob = (home / KEY_FILE).read_bytes()
        _, key = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        assert len(key) == 32 and compare_digest(key, store.key)
        store.add(ts=1, image_path="", dhash="0", app="demo", window_title="Test",
                  size=(1, 1), text=marker)
    assert not is_plain_sqlite(db) and marker.encode() not in db.read_bytes()
    with closing(Store(db)) as reopened:
        assert reopened.conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert len(reopened.search(marker)) == 1


def test_windows_settings_retry_two_writers(home, monkeypatch):
    import win32con
    import win32file
    from deskmemory import privacy

    privacy.save_settings(home, privacy.Settings())
    # Hold an actual Windows handle without FILE_SHARE_DELETE until both writers retry.
    handle = win32file.CreateFile(str(privacy.settings_path(home)), win32con.GENERIC_READ,
                                  win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE,
                                  None, win32con.OPEN_EXISTING, win32con.FILE_ATTRIBUTE_NORMAL, None)
    released = Event()

    def unlock():
        handle.Close()
        released.set()

    both = Barrier(2, action=unlock, timeout=10)

    def retry(delay):
        if not released.is_set():
            both.wait()
        time.sleep(delay)

    options = [("light", '{"quick":"Ctrl+Shift+7"}'), ("dark", '{"quick":"Ctrl+Shift+8"}')]
    monkeypatch.setattr(privacy, "time", SimpleNamespace(sleep=retry))
    try:
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(privacy.save_settings, home, privacy.Settings(theme=t, shortcuts=s))
                    for t, s in options]
            for job in jobs:
                job.result()
        assert released.is_set()
    finally:
        if not released.is_set():
            handle.Close()
    saved = privacy.load_settings(home)
    assert (saved.theme, saved.shortcuts) in options
    assert not list(home.glob("*.tmp"))
