"""12-11: a Drive download that stalls or breaks half-way picks up where it stopped."""
import io

import pytest

from deskmemory import drive

DATA = bytes(range(256)) * 40_000          # ~10 MB


class Resp(io.BytesIO):
    def __init__(self, body, status=200, length=None, die_at=None):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Length": str(len(body) if length is None else length)}
        self.die_at = die_at

    def read(self, n=-1):
        if self.die_at is not None and self.tell() >= self.die_at:
            raise TimeoutError("The read operation timed out")
        return super().read(n)


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(drive.time, "sleep", lambda s: None)


def test_a_stall_half_way_picks_up_where_it_stopped(tmp_path, monkeypatch, no_sleep):
    asked = []

    def call(method, url, token, data=None, headers=None, timeout=0):
        start = int((headers or {}).get("Range", "bytes=0-")[6:-1])
        asked.append((start, timeout))
        if len(asked) == 1:
            return Resp(DATA, die_at=4 * 2 ** 20)                  # stalls after 4 MB
        if len(asked) == 2:
            raise drive.DriveError("can't reach Google Drive: [Errno 11001] getaddrinfo failed")
        return Resp(DATA[start:], status=206)
    monkeypatch.setattr(drive, "_call", call)
    seen = []
    out = tmp_path / "b.smbak"
    assert drive.download("t", "id", out, progress=lambda n, of: seen.append((n, of)), total=len(DATA)) == len(DATA)
    assert out.read_bytes() == DATA
    assert [a[0] for a in asked] == [0, 4 * 2 ** 20, 4 * 2 ** 20]          # resumed, not from the top
    assert all(t == drive.STALL for _, t in asked)                           # 30 s, not 5 minutes
    assert seen[-1] == (len(DATA), len(DATA)) and all(b >= a for (a, _), (b, _) in zip(seen, seen[1:]))


def test_a_server_that_ignores_range_starts_over_cleanly(tmp_path, monkeypatch, no_sleep):
    n = []

    def call(method, url, token, data=None, headers=None, timeout=0):
        n.append(headers)
        return Resp(DATA, die_at=3 * 2 ** 20) if len(n) == 1 else Resp(DATA, status=200)
    monkeypatch.setattr(drive, "_call", call)
    out = tmp_path / "b.smbak"
    assert drive.download("t", "id", out, total=len(DATA)) == len(DATA)
    assert out.read_bytes() == DATA


def test_it_gives_up_with_a_clear_error_and_a_stop_gets_through(tmp_path, monkeypatch, no_sleep):
    def dead(method, url, token, data=None, headers=None, timeout=0):
        raise drive.DriveError("can't reach Google Drive: timed out")
    monkeypatch.setattr(drive, "_call", dead)
    with pytest.raises(drive.DriveError, match="can't reach Google Drive"):
        drive.download("t", "id", tmp_path / "x", total=100)

    class Stop(Exception):
        pass

    def stop(n, of):
        raise Stop
    with pytest.raises(Stop):                                                # "Keep separate" while it waits
        drive.download("t", "id", tmp_path / "y", progress=stop, total=100)


def test_not_found_is_not_retried(tmp_path, monkeypatch, no_sleep):
    calls = []

    def gone(method, url, token, data=None, headers=None, timeout=0):
        calls.append(1)
        raise drive.DriveError("Google Drive 404: not found", 404)
    monkeypatch.setattr(drive, "_call", gone)
    with pytest.raises(drive.DriveError, match="404"):
        drive.download("t", "id", tmp_path / "x", total=100)
    assert len(calls) == 1


def test_all_bytes_in_means_done_even_if_the_server_never_hangs_up(tmp_path, monkeypatch, no_sleep):
    calls = []

    def call(method, url, token, data=None, headers=None, timeout=0):
        calls.append(headers)
        return Resp(DATA, die_at=len(DATA))                      # every byte, then silence
    monkeypatch.setattr(drive, "_call", call)
    out = tmp_path / "b.smbak"
    assert drive.download("t", "id", out, total=len(DATA)) == len(DATA)
    assert out.read_bytes() == DATA and len(calls) == 1
