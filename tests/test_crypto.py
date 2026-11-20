import io
import os

import pytest
from PIL import Image

from screenmemory.crypto import (decrypt_bytes, encrypt_bytes, is_plain_sqlite, load_key,
                                 open_image, subkey, write_encrypted)
from screenmemory.store import Store

KEY = bytes(range(32))


def add(s, ts, text, path="a.jpg"):
    return s.add(ts=ts, image_path=path, dhash="0", app="x.exe", window_title="T",
                 size=(10, 10), text=text)


def test_key_is_made_once_and_reused(tmp_path):
    k1 = load_key(tmp_path)
    assert len(k1) == 32 and load_key(tmp_path) == k1


def test_subkeys_differ_per_purpose():
    assert subkey(KEY, "db") != subkey(KEY, "images") != KEY


def test_file_round_trip_and_tamper_check():
    blob = encrypt_bytes(KEY, b"hello screenshot")
    assert b"hello" not in blob
    assert decrypt_bytes(KEY, blob) == b"hello screenshot"
    assert encrypt_bytes(KEY, b"x") != encrypt_bytes(KEY, b"x")  # fresh nonce every time
    with pytest.raises(Exception):
        decrypt_bytes(KEY, blob[:-1] + bytes([blob[-1] ^ 1]))       # one bit changed
    with pytest.raises(Exception):
        decrypt_bytes(bytes(32), blob)                              # wrong key


def test_open_encrypted_image(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(buf, "JPEG")
    write_encrypted(KEY, tmp_path / "a.jpg.enc", buf.getvalue())
    assert open_image(KEY, tmp_path / "a.jpg.enc").size == (4, 3)


def test_database_file_is_unreadable_without_key(tmp_path):
    db = tmp_path / "t.db"
    s = Store(db, KEY)
    add(s, 1, "Container CMAU1234567")
    s.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    s.close()
    raw = db.read_bytes()
    assert not is_plain_sqlite(db) and b"CMAU1234567" not in raw
    s = Store(db, KEY)                                   # right key: search works
    assert s.search("U12345")
    s.close()
    with pytest.raises(Exception):
        Store(db, bytes(32)).search("U12345")            # wrong key: not a database


def test_plain_database_is_refused_with_a_hint(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    sqlite3.connect(db).execute("CREATE TABLE x(a)").connection.close()
    with pytest.raises(RuntimeError, match="encrypt_existing"):
        Store(db, KEY)


def test_migration_keeps_everything(tmp_path):
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from tools.encrypt_existing import encrypt_images, migrate_db
    # Build an OLD-style plain database + plain JPEG.
    db = tmp_path / "screenmemory.db"
    s = Store(db, KEY, allow_plain=True)
    s.conn.close()
    db.unlink()
    import sqlite3
    from screenmemory import store as store_mod
    conn = sqlite3.connect(db)
    conn.executescript(store_mod.SCHEMA)
    conn.close()
    old = Store(db, KEY, allow_plain=True)
    assert is_plain_sqlite(db)
    (tmp_path / "shots").mkdir()
    Image.new("RGB", (4, 3), "blue").save(tmp_path / "shots" / "a.jpg", "JPEG")
    add(old, 1, "Container CMAU1234567 海运提单", path="shots/a.jpg")
    old.close()

    counts = migrate_db(db, KEY)
    assert counts["captures"] == 1 and not is_plain_sqlite(db)
    assert not (tmp_path / "screenmemory.db.plain-old").exists()
    s = Store(db, KEY)
    assert s.search("CMAU1234567") and s.search("提单")
    done, missing, _ = encrypt_images(s, tmp_path)
    assert (done, missing) == (1, 0)
    assert not (tmp_path / "shots" / "a.jpg").exists()
    rel = s.get(1)[1]
    assert rel.endswith(".enc") and open_image(KEY, tmp_path / rel).size == (4, 3)
    assert encrypt_images(s, tmp_path)[0] == 0           # running again: nothing to do
    s.close()
