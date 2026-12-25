import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from deskmemory import crypto
from deskmemory.store import Store


def test_first_launch_uses_one_key(tmp_path, monkeypatch):
    gate = Barrier(6)

    def protect(key):
        gate.wait(timeout=5)
        return b"wrapped" + key

    monkeypatch.setattr(crypto, "_protect", protect)
    monkeypatch.setattr(crypto, "_unprotect", lambda data: data[7:])
    with ThreadPoolExecutor(6) as pool:
        keys = list(pool.map(crypto.load_key, [tmp_path] * 6))
    assert keys == [crypto.load_key(tmp_path, create=False)] * 6
    assert list(tmp_path.iterdir()) == [tmp_path / crypto.KEY_FILE]


def test_a_memory_whose_key_is_gone_gets_no_new_one(tmp_path):
    """A new key can never open it. It only made a lost key look like a damaged memory."""
    Store(tmp_path / "screenmemory.db").close()
    (tmp_path / crypto.KEY_FILE).unlink()
    with pytest.raises(crypto.KeyMissing):
        Store(tmp_path / "screenmemory.db")
    assert not (tmp_path / crypto.KEY_FILE).exists()


@pytest.mark.parametrize("raw", [None, b""])
def test_a_folder_without_a_memory_gets_a_key(tmp_path, raw):
    if raw is not None:
        (tmp_path / "screenmemory.db").write_bytes(raw)       # the power went out during the very first start
    Store(tmp_path / "screenmemory.db").close()
    assert crypto.load_key(tmp_path, create=False) == crypto.load_key(tmp_path)


def test_a_memory_that_is_not_encrypted_yet_gets_its_key(tmp_path):
    conn = sqlite3.connect(tmp_path / "screenmemory.db")      # for tools/encrypt_existing.py
    conn.execute("CREATE TABLE captures (id INTEGER PRIMARY KEY)")
    conn.commit(), conn.close()
    assert crypto.load_key(tmp_path) == crypto.load_key(tmp_path, create=False)


def test_a_key_from_a_backup_takes_the_place_of_another(tmp_path):
    crypto.load_key(tmp_path)
    crypto.save_key(tmp_path, bytes(range(32)))
    assert crypto.load_key(tmp_path) == bytes(range(32))
    assert [p.name for p in tmp_path.iterdir()] == [crypto.KEY_FILE]
