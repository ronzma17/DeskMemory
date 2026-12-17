from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from deskmemory import crypto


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
