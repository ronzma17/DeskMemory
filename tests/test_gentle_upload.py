"""12-10: the automatic cloud backup stays out of the way of games and calls."""
import time
from pathlib import Path

from deskmemory import busy, drive


class _Resp:
    def __init__(self, code, body=b"{}", headers=None):
        self.code, self._body, self.headers = code, body, headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_drive(monkeypatch, size):
    """A Drive that stores pieces; each PUT 'sends' its body by reading it like http.client."""
    got = {"pieces": [], "paced": [], "times": []}

    def call(method, url, token, data=None, headers=None, timeout=120):
        if method == "POST":
            return _Resp(200, headers={"Location": "https://upload/session"})
        t0 = time.monotonic()
        if hasattr(data, "read"):
            buf = b""
            while True:
                b = data.read(8192)
                if not b:
                    break
                buf += b
            got["paced"].append(True)
        else:
            buf = data or b""
            got["paced"].append(False)
        got["times"].append(time.monotonic() - t0)
        got["pieces"].append(len(buf))
        done = sum(got["pieces"]) >= size
        return _Resp(200 if done else 308, b'{"id": "f1"}')

    monkeypatch.setattr(drive, "_call", call)
    return got


def test_the_first_piece_measures_the_line_then_the_rest_goes_at_half_speed(monkeypatch, tmp_path):
    monkeypatch.setattr(drive, "CHUNK", 1024 * 1024)
    monkeypatch.setattr(drive, "PROBE", 256 * 1024)
    monkeypatch.setattr(drive, "MIN_RATE", 1)
    f = tmp_path / "x.bin"
    f.write_bytes(b"\0" * (256 * 1024 + 2 * 1024 * 1024))
    got = _fake_drive(monkeypatch, f.stat().st_size)
    waits = []
    r = drive.upload("tok", f, "n", pace=True, wait=lambda: waits.append(1))
    assert r == {"id": "f1"}
    assert got["pieces"] == [256 * 1024, 1024 * 1024, 1024 * 1024]
    assert got["paced"] == [False, True, True]
    assert len(waits) == 3                                      # asked before every piece


def test_paced_bytes_never_go_faster_than_the_rate():
    p = drive._Paced(b"\0" * 400_000, rate=2_000_000)            # 0.2 s worth
    t0 = time.monotonic()
    n = 0
    while True:
        b = p.read(8192)
        if not b:
            break
        n += len(b)
    took = time.monotonic() - t0
    assert n == 400_000 and 0.17 < took < 0.5


def test_without_pace_nothing_is_held_back(monkeypatch, tmp_path):
    f = tmp_path / "x.bin"
    f.write_bytes(b"\0" * 1000)
    got = _fake_drive(monkeypatch, 1000)
    drive.upload("tok", f, "n")
    assert got["paced"] == [False]


def test_it_waits_while_a_game_is_full_screen_or_a_call_is_on(monkeypatch):
    seq = iter(["game", "game", "call", ""])
    monkeypatch.setattr(busy, "busy", lambda: next(seq))
    told = []
    busy.wait_until_free(poll=0.01, on_wait=told.append)
    assert told == ["game"]                                      # said once, waited through all three


def test_off_windows_nothing_is_ever_busy():
    if busy.IS_WIN:
        return
    assert busy.busy() == "" and not busy.fullscreen_in_front() and not busy.mic_in_use()
    with busy.background() as b:
        assert b.on is False


def test_the_automatic_backup_is_gentle_and_upload_now_is_not(monkeypatch, tmp_path):
    from deskmemory import cloud
    seen = {}

    def fake_inner(store, data_dir, db_path, s, now, full, progress, gentle, cancel=None):
        seen["gentle"] = gentle
        return {"ok": True}
    monkeypatch.setattr(cloud, "_cloud_backup", fake_inner)
    cloud.cloud_backup(None, Path(tmp_path), Path(tmp_path) / "db", None)
    assert seen["gentle"] is True
    cloud.cloud_backup(None, Path(tmp_path), Path(tmp_path) / "db", None, gentle=False)
    assert seen["gentle"] is False
