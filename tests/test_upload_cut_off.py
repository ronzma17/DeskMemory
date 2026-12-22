"""12-10: a cloud backup that is cut off half-way (the app closed or killed, the PC asleep,
the network gone) carries on next time, leaves nothing behind, and never breaks Drive."""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from deskmemory import backup, busy, cloud, drive
from deskmemory.crypto import load_key
from deskmemory.privacy import Settings
from deskmemory.store import Store


class _Resp:
    def __init__(self, code, body=b"{}", headers=None):
        self.code, self._body, self.headers = code, body, headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeGoogle:
    """Drive's resumable upload: a session per upload, pieces must follow on, and the file
    only exists once every byte is there."""

    def __init__(self):
        self.sessions, self.files, self.n = {}, {}, 0
        self.cut_at = None            # go offline on this piece PUT until the test reconnects
        self.on_cut = None
        self.puts, self.starts = 0, []
        self.probes, self.delays = [], []

    def call(self, method, url, token, data=None, headers=None, timeout=120):
        if method == "PUT" and headers["Content-Range"].startswith("bytes */"):
            self.probes.append(url)
        # The failed piece triggered on_cut once. Further requests, including
        # status probes, cannot reach Google while the connection is down.
        if self.cut_at is not None and self.puts >= self.cut_at:
            raise drive.DriveError("can't reach Google Drive: offline")
        if method == "POST":
            self.n += 1
            meta = json.loads(data)
            url = f"https://upload/session/{self.n}"
            self.sessions[url] = {"meta": meta, "size": int(headers["X-Upload-Content-Length"]), "got": bytearray()}
            return _Resp(200, headers={"Location": url})
        s = self.sessions.get(url)
        if s is None:
            raise drive.DriveError("Google Drive 404: no such upload", 404)
        rng = headers["Content-Range"]
        if rng.startswith("bytes */"):                     # "how far did you get?"
            return self._answer(url, s)
        start = int(rng.split()[1].split("-")[0])
        assert start == len(s["got"]), "pieces must follow on"
        self.puts += 1
        self.starts.append(start)
        if self.cut_at is not None and self.puts == self.cut_at:
            if self.on_cut:
                self.on_cut()
            raise drive.DriveError("can't reach Google Drive: connection reset")
        if hasattr(data, "read"):
            while True:
                b = data.read(65536)
                if not b:
                    break
                s["got"] += b
        else:
            s["got"] += data
        return self._answer(url, s)

    def _answer(self, url, s):
        if len(s["got"]) >= s["size"]:
            name = s["meta"]["name"]
            self.files[name] = {"id": name, "name": name, "appProperties": s["meta"].get("appProperties", {}),
                                "data": bytes(s["got"])}
            return _Resp(200, json.dumps({"id": name}).encode())
        return _Resp(308, headers={"Range": f"bytes=0-{len(s['got']) - 1}"} if s["got"] else {})


@pytest.fixture
def google(monkeypatch):
    g = FakeGoogle()
    # Skip retry sleeps only in Drive. Other tests use real timers and threads.
    clock = SimpleNamespace(monotonic=time.monotonic, time=time.time, sleep=g.delays.append)
    monkeypatch.setattr(drive, "time", clock)
    monkeypatch.setattr(drive, "free_bytes", lambda token: 15_000_000_000)
    monkeypatch.setattr(drive, "_call", g.call)
    monkeypatch.setattr(drive, "CHUNK", 256 * 1024)
    monkeypatch.setattr(drive, "PROBE", 256 * 1024)
    monkeypatch.setattr(drive, "MIN_RATE", 50 * 1024 * 1024)        # pacing on, but quick in tests
    monkeypatch.setattr(cloud, "drive_token", lambda d, s: "TOKEN")
    monkeypatch.setattr(drive, "list_backups", lambda t: [
        {k: v for k, v in f.items() if k != "data"} for f in list(g.files.values())[::-1] if f["name"].endswith(".smbak")])
    monkeypatch.setattr(drive, "list_packs", lambda t: [
        {k: v for k, v in f.items() if k != "data"} for f in g.files.values() if f["name"].endswith(".smpack")])
    monkeypatch.setattr(drive, "delete", lambda t, fid: g.files.pop(fid))
    monkeypatch.setattr(busy, "busy", lambda: "")
    return g


@pytest.fixture
def memory(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    load_key(d)
    s = Store(d / "screenmemory.db")
    for i in range(3):
        s.add(ts=1.0 + i, image_path="", dhash=str(i), app="a", window_title="t", size=(8, 6), text=f"line {i}")
    # 12-16: screenshots go up separately as packs now; ~1.2 MB in the database itself makes the
    # snapshot several pieces, which is what these tests cut off and carry on
    s.set_meta("filler", os.urandom(600_000).hex())
    yield d, s
    s.close()


def _packs(d: Path):
    return sorted(p.name for p in d.glob("cloud-upload-*.tmp*"))


def test_transient_cut_recovers_in_the_same_backup(google, memory):
    d, s = memory
    packed = []

    def reconnect():
        pending = json.loads(s.get_meta(cloud.PENDING))
        packed.append((pending["session"], (d / pending["file"]).read_bytes()))
        google.cut_at = None  # only this piece failed, so the first probe can succeed

    google.cut_at, google.on_cut = 3, reconnect
    result = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    (session, data), = packed
    assert google.n == 1 and google.probes == [session] and google.delays == [1]
    assert google.starts[:4] == [0, drive.CHUNK, 2 * drive.CHUNK, 2 * drive.CHUNK]
    assert list(google.files) == [result["name"]]
    assert google.files[result["name"]]["data"] == data
    assert s.get_meta(cloud.PENDING) == "" and _packs(d) == []


def test_cut_off_mid_upload_carries_on_from_where_google_stopped(google, memory, monkeypatch):
    d, s = memory
    google.cut_at = 3
    with pytest.raises(drive.DriveError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    assert google.files == {}                            # nothing half-sent shows up in Drive
    pend = json.loads(s.get_meta(cloud.PENDING))
    assert pend["session"] and (d / pend["file"]).is_file()
    assert google.probes == [pend["session"]] * 2 and sum(google.delays) == 3
    packed = (d / pend["file"]).read_bytes()

    packs = []
    real = backup.export_all
    monkeypatch.setattr(backup, "export_all", lambda *a, **k: packs.append(1) or real(*a, **k))
    google.cut_at, google.starts = None, []
    r = cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 1800)
    assert packs == []                                   # not packed again
    assert google.starts[0] == 2 * 256 * 1024            # carried on after the 2 pieces Google had
    (f,) = google.files.values()
    assert f["data"] == packed and r["name"] == f["name"]
    assert s.get_meta(cloud.PENDING) == "" and _packs(d) == []
    assert float(s.get_meta(cloud.LAST_CLOUD)) == 1e9    # as of when it was packed: newer changes go next time


def test_killed_mid_upload_carries_on_after_the_app_starts_again(google, memory):
    """A kill runs no clean-up at all: what's on disk and in the database at that moment is all
    the next start has."""
    d, s = memory
    frozen = {}

    def kill():
        assert not frozen, "status retries must not trigger the original cut again"
        frozen["meta"] = s.get_meta(cloud.PENDING)
        p = json.loads(frozen["meta"])
        frozen["file"] = (p["file"], (d / p["file"]).read_bytes())
    google.cut_at, google.on_cut = 4, kill
    with pytest.raises(drive.DriveError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    s.set_meta(cloud.PENDING, frozen["meta"])            # as the kill left it
    (d / frozen["file"][0]).write_bytes(frozen["file"][1])
    old = time.time() - 2 * 3600
    os.utime(d / frozen["file"][0], (old, old))
    assert cloud.sweep(d) == []                          # start-up clean-up keeps the copy to carry on
    google.cut_at = None
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 600)
    (f,) = google.files.values()
    assert f["data"] == frozen["file"][1] and _packs(d) == []


def test_killed_just_after_google_got_it_all_makes_no_second_copy(google, memory, monkeypatch):
    d, s = memory
    frozen = {}
    real = cloud._drop_pending

    def kill(store, data_dir):
        if google.files and "meta" not in frozen:
            frozen["meta"] = store.get_meta(cloud.PENDING)
            raise KeyboardInterrupt                      # dies before it notes "done"
        return real(store, data_dir)
    monkeypatch.setattr(cloud, "_drop_pending", kill)
    with pytest.raises(KeyboardInterrupt):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    monkeypatch.setattr(cloud, "_drop_pending", real)
    s.set_meta(cloud.PENDING, frozen["meta"])
    puts = google.puts
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 600)
    assert len(google.files) == 1 and google.puts == puts and _packs(d) == []


def test_an_expired_upload_starts_a_new_one(google, memory):
    d, s = memory
    google.cut_at = 2
    with pytest.raises(drive.DriveError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    google.sessions.clear()                              # Google forgot it (about a week later)
    google.cut_at, google.starts = None, []
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 600)
    assert google.starts[0] == 0 and len(google.files) == 1 and _packs(d) == []


def test_upload_now_packs_what_is_new_instead_of_carrying_on(google, memory):
    d, s = memory
    google.cut_at = 2
    with pytest.raises(drive.DriveError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    google.cut_at = None
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 600, gentle=False)
    assert len(google.files) == 1 and _packs(d) == [] and s.get_meta(cloud.PENDING) == ""
    assert float(s.get_meta(cloud.LAST_CLOUD)) == 1e9 + 600


def test_a_stopped_or_failed_pack_leaves_nothing(google, memory, monkeypatch):
    d, s = memory

    def broken(*a, **k):
        Path(a[3]).with_name(Path(a[3]).name + ".tmp").write_bytes(b"half")
        Path(a[3]).write_bytes(b"x")
        raise OSError("disk full")
    monkeypatch.setattr(backup, "export_all", broken)
    with pytest.raises(OSError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9)
    assert s.get_meta(cloud.PENDING) in ("", None)
    assert [p for p in _packs(d) if not p.endswith(".tmp.tmp")] == []   # the half zip goes at the next sweep


def test_start_up_sweeps_what_a_kill_left_behind(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    old, ancient = time.time() - 2 * 3600, time.time() - 6 * 86400
    leftovers = [d / "cloud-upload-aa.smbak.tmp.tmp", d / "export-snapshot-x.db.tmp",
                 Path(str(d) + ".download.smbak"), tmp_path / "deskmemory-restore-1.smbak",
                 d / "cloud-upload-old.smbak.tmp"]
    kept = [d / "cloud-upload-young.smbak.tmp", d / "cloud-upload-bb.smbak.tmp.tmp", d / "screenmemory.db"]
    for f in leftovers + kept:
        f.write_bytes(b"x")
    for f in leftovers[:-1] + kept[:1]:
        os.utime(f, (old, old))
    os.utime(leftovers[-1], (ancient, ancient))          # a copy too old to carry on
    half = Path(str(d) + ".restore")
    (half / "shots").mkdir(parents=True)
    os.utime(half, (ancient, ancient))
    gone = cloud.sweep(d)
    assert all(not f.exists() for f in leftovers) and not half.exists()
    assert all(f.exists() for f in kept)                 # carry-on copy; something being written right now
    assert len(gone) == len(leftovers) + 1
    ready = Path(str(d) + ".restore")                    # a prepared restore is never touched
    ready.mkdir()
    (ready / "RESTORE_READY").write_text("{}")
    os.utime(ready, (ancient, ancient))
    cloud.sweep(d)
    assert (ready / "RESTORE_READY").exists()


def test_two_programs_never_back_up_at_once(tmp_path):
    a = open(tmp_path / "l", "a+b")
    b = open(tmp_path / "l", "a+b")
    try:
        assert cloud._try_lock(a)
        assert not cloud._try_lock(b)                    # the other program waits
        cloud._unlock(a)
        assert cloud._try_lock(b)
    finally:
        a.close()
        b.close()


def test_waiting_for_a_game_or_call_gives_up_after_the_deadline(monkeypatch):
    monkeypatch.setattr(busy, "busy", lambda: "call")    # e.g. Windows still says "mic in use" after a crash
    t0 = time.monotonic()
    busy.wait_until_free(poll=0.01, deadline=time.monotonic() + 0.1)
    assert time.monotonic() - t0 < 1


@pytest.fixture
def quick_polls(monkeypatch):
    real = busy.wait_until_free
    monkeypatch.setattr(busy, "wait_until_free", lambda **kw: real(**{**kw, "poll": 0.01}))


def test_it_goes_up_as_soon_as_the_game_ends_and_sends_nothing_during_it(google, memory, monkeypatch, quick_polls):
    d, s = memory
    state = {"left": 30}

    def game():
        state["left"] -= 1
        return "game" if state["left"] > 0 else ""
    monkeypatch.setattr(busy, "busy", game)
    real_call = google.call

    def call(method, url, *a, **k):
        assert state["left"] <= 0, "nothing goes out while the game is on"
        return real_call(method, url, *a, **k)
    monkeypatch.setattr(drive, "_call", call)
    said = []
    t0 = time.monotonic()
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9, progress=lambda ph, *a: said.append(ph))
    assert len(google.files) == 1 and time.monotonic() - t0 < 5
    assert said[0] == "busy_game" and "upload" in said


def test_a_game_starting_while_it_packs_pauses_the_packing(google, memory, monkeypatch, quick_polls):
    d, s = memory
    phase = {"now": "", "busy_while_packing": 0, "games": 0}

    def game():
        if phase["now"] == "pack" and phase["games"] < 20:
            phase["games"] += 1
            return "game"
        return ""
    monkeypatch.setattr(busy, "busy", game)

    def progress(ph, done=0, total=0):
        if ph.startswith("busy_") and phase["now"] == "pack":
            phase["busy_while_packing"] += 1
        if not ph.startswith("busy_"):
            phase["now"] = ph
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9, progress=progress)
    assert phase["busy_while_packing"] >= 1 and phase["games"] == 20 and len(google.files) == 1


def test_a_long_game_is_waited_out_but_a_stuck_microphone_is_not(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(busy, "busy", lambda: "call")
    busy.wait_until_free(poll=0.01, deadline={"game": now + 3600, "call": now})   # call: past its limit
    polls = {"n": 0}

    def game():
        polls["n"] += 1
        return "game" if polls["n"] < 50 else ""
    monkeypatch.setattr(busy, "busy", game)
    busy.wait_until_free(poll=0.001, deadline={"game": now + 3600, "call": now})
    assert polls["n"] == 50                      # still waited for the game the whole time
    assert cloud.MAX_BUSY_WAIT["game"] > cloud.MAX_BUSY_WAIT["call"]


def test_upload_now_does_not_queue_behind_one_waiting_for_a_call(google, memory, monkeypatch, quick_polls):
    import threading
    d, s = memory
    monkeypatch.setattr(busy, "busy", lambda: "call")      # a call that goes on and on
    auto = {}

    def automatic():
        st = Store(d / "screenmemory.db")
        try:
            auto["r"] = cloud.cloud_backup(st, d, d / "screenmemory.db", Settings(), now=1e9)
        finally:
            st.close()
    th = threading.Thread(target=automatic)
    th.start()
    time.sleep(0.3)                                        # it is waiting for the call now
    t0 = time.monotonic()
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=1e9 + 60, gentle=False)
    th.join(10)
    assert not th.is_alive() and auto.get("r") and time.monotonic() - t0 < 10
    assert not cloud.HURRY.is_set()


def test_upload_settings_full_speed_and_no_waiting(google, memory, monkeypatch, quick_polls):
    d, s = memory
    monkeypatch.setattr(busy, "busy", lambda: "game")                  # would wait for ever
    paced = []
    real = drive._Paced
    monkeypatch.setattr(drive, "_Paced", lambda data, rate: paced.append(1) or real(data, rate))
    prefs = Settings()
    prefs.wait_games, prefs.upload_half = False, False
    cloud.cloud_backup(s, d, d / "screenmemory.db", prefs, now=1e9)
    assert len(google.files) == 1 and paced == []


def test_a_cut_off_picture_pack_leaves_nothing_behind_and_goes_next_time(google, memory):
    """12-16: packs don't carry on (each is at most a few hundred MB): the next backup sends it whole."""
    from deskmemory.crypto import write_encrypted
    d, s = memory
    (d / "shots" / "d").mkdir(parents=True)
    write_encrypted(s.key, d / "shots/d/k.thumb.jpg.enc", os.urandom(700_000))
    s.add(ts=9.0, image_path="shots/d/k.thumb.jpg.enc", dhash="9", app="a", window_title="t", size=(8, 6), text="x")
    google.cut_at = 2
    with pytest.raises(drive.DriveError):
        cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=time.time())
    assert not list(d.glob("cloud-screenmemory-pack-*")) and s.conn.execute("SELECT COUNT(*) FROM cloud_files").fetchone()[0] == 0
    google.cut_at = None
    cloud.cloud_backup(s, d, d / "screenmemory.db", Settings(), now=time.time() + 7200)
    packs_up = [n for n in google.files if n.endswith(".smpack")]
    assert len(packs_up) == 1 and s.conn.execute("SELECT pack FROM cloud_files").fetchone()[0] == packs_up[0]
