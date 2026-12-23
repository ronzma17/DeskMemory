"""A history the way versions before 12-22 made it: links as rows, a word index with places."""
import sqlcipher3

from deskmemory import store as store_module
from deskmemory.crypto import db_key_pragma


def older(path, key):
    """This version reads such a history, and writes to it the same way, until slim.py has converted it."""
    conn = sqlcipher3.connect(str(path))
    conn.execute(db_key_pragma(key))
    conn.executescript(store_module.SCHEMA + store_module.OLDER)
    conn.close()
    store = store_module.Store(path, key=key)
    assert store.links.state() is None
    return store
