"""The memory can't be opened: its key or its database is damaged, or gone.

Before, the app was an icon in the tray then and nothing else, and a memory without its key file got a new key,
which can never open it.
"""
import http.client
import json
import os
import random
import sqlite3
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from deskmemory import applock, ask, cloud, config, consent, crash, crypto, privacy, rescue, restore, web
from deskmemory.store import Store

KEY, COPY, DB = crypto.KEY_FILE, crypto.KEY_COPY, rescue.DB
PAGE = 4096
NOISE = random.Random(4).randbytes


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    """No server, no waiting, and the same stand-in for DPAPI and the keychain on every system."""
    def unprotect(blob):
        if not blob.startswith(b"for Ann:"):
            raise ValueError("this key belongs to someone else")
        return blob[8:]
    for module in (crypto, rescue, ask, cloud):
        if hasattr(module, "_protect"):
            monkeypatch.setattr(module, "_protect", lambda data: b"for Ann:" + data)
        monkeypatch.setattr(module, "_unprotect", unprotect)
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=OSError("offline")))
    monkeypatch.setattr(rescue, "LOOKS", (0, 0, 0))


@pytest.fixture
def memory(tmp_path):
    """A memory with something in it, as the last run left it (a copy of the key: only since this version)."""
    s = Store(tmp_path / DB)
    for i in range(60):
        s.add(ts=1_760_000_000 + i, image_path="", dhash=str(i), app="Notes", window_title=f"Shopping {i}",
              size=(10, 10), text=f"buy {i} apples " * 40)
    s.close()
    return tmp_path


def screens(folder):
    s = Store(folder / DB)
    try:
        return s.conn.execute("SELECT count(*) FROM captures").fetchone()[0]
    finally:
        s.close()


def signed_in(folder, monkeypatch, key):
    """The account's key: bytes, or the error that asking for it gives."""
    s = privacy.load_settings(folder)
    s.ai_provider, s.ai_relay_url = "relay", config.DEFAULT_RELAY
    privacy.save_settings(folder, s)
    ask.save_relay_token(folder, "made-up")
    asked = []

    def get_key(url, token, device=None, timeout=30):
        asked.append((url, token, timeout))
        if isinstance(key, Exception):
            raise key
        return key
    monkeypatch.setattr(cloud, "get_key", get_key)
    return asked


# ---- the key ---------------------------------------------------------------------------------------
def test_a_memory_that_is_not_encrypted_yet_is_none_of_our_business(tmp_path):
    conn = sqlite3.connect(tmp_path / DB)
    conn.execute("CREATE TABLE captures (id INTEGER PRIMARY KEY)")
    conn.commit(), conn.close()
    before = (tmp_path / DB).read_bytes()
    assert rescue.trouble(tmp_path) is None               # Store says what to run
    assert (tmp_path / DB).read_bytes() == before and [p.name for p in tmp_path.iterdir()] == [DB]


def test_a_memory_that_opens_gets_a_copy_of_its_key(memory):
    assert not (memory / COPY).exists()
    assert rescue.trouble(memory) is None
    assert (memory / COPY).read_bytes() == (memory / KEY).read_bytes() and screens(memory) == 60
    before = {p.name: p.read_bytes() for p in memory.iterdir()}
    assert rescue.trouble(memory) is None
    assert {p.name: p.read_bytes() for p in memory.iterdir()} == before


def test_the_first_start_makes_the_memory_and_the_copy(tmp_path):
    folder = tmp_path / "DeskMemory"
    assert rescue.trouble(folder) is None
    assert screens(folder) == 0 and (folder / COPY).read_bytes() == (folder / KEY).read_bytes()


def test_a_damaged_key_that_nothing_was_written_with_makes_way(tmp_path):
    (tmp_path / KEY).write_bytes(b"\0" * 230)             # the power went out during the very first start
    assert rescue.trouble(tmp_path) is None and screens(tmp_path) == 0


DAMAGED_KEYS = {
    "gone": None,
    "empty": b"",
    "zeros": b"\0" * 230,
    "noise": NOISE(230),
    "too short": b"for Ann:123",
    "a new one": b"for Ann:" + NOISE(32),                 # what older versions made when it was gone
}


def damage_key(folder, raw):
    (folder / KEY).unlink()
    if raw is not None:
        (folder / KEY).write_bytes(raw)


@pytest.mark.parametrize("raw", DAMAGED_KEYS.values(), ids=DAMAGED_KEYS)
def test_the_copy_takes_the_place_of_a_damaged_key(memory, raw, capsys):
    assert rescue.trouble(memory) is None                 # the last good start
    good = (memory / KEY).read_bytes()
    damage_key(memory, raw)
    capsys.readouterr()
    assert rescue.trouble(memory) is None
    assert (memory / KEY).read_bytes() == good == (memory / COPY).read_bytes() and screens(memory) == 60
    kept = [p.read_bytes() for p in memory.glob("key.damaged-*")]
    assert kept == ([raw] if (raw or b"").strip(b"\0") else [])
    assert "[rescue] the key was damaged" in capsys.readouterr().out
    assert not list(memory.glob("*.tmp"))


@pytest.mark.parametrize("raw", DAMAGED_KEYS.values(), ids=DAMAGED_KEYS)
def test_without_a_copy_the_account_has_the_key(memory, raw, monkeypatch):
    asked = signed_in(memory, monkeypatch, crypto.load_key(memory))
    damage_key(memory, raw)
    assert rescue.trouble(memory) is None
    assert screens(memory) == 60 and (memory / COPY).read_bytes() == (memory / KEY).read_bytes()
    assert asked == [(config.DEFAULT_RELAY, "made-up", 8)]


def test_a_damaged_copy_does_no_harm(memory, monkeypatch):
    asked = signed_in(memory, monkeypatch, crypto.load_key(memory))
    good = (memory / KEY).read_bytes()
    (memory / COPY).write_bytes(b"\0" * 230)
    assert rescue.trouble(memory) is None and (memory / COPY).read_bytes() == good and not asked
    (memory / COPY).write_bytes(NOISE(230))
    damage_key(memory, None)
    assert rescue.trouble(memory) is None
    assert (memory / COPY).read_bytes() == (memory / KEY).read_bytes() and screens(memory) == 60


@pytest.mark.parametrize("answer, again, offline", [
    (b"k" * 32, rescue.LATER, False),                                  # the account of another memory
    (cloud.CloudError("server 404: no key"), rescue.LATER, False),     # no cloud backup
    (cloud.CloudError("server 401: signed out"), rescue.LATER, False),
    (cloud.CloudError("can't reach the DeskMemory server: offline"), rescue.LATER, True),
])
def test_no_key_opens_it(memory, monkeypatch, answer, again, offline):
    asked = signed_in(memory, monkeypatch, answer)
    before = (memory / DB).read_bytes()
    damage_key(memory, NOISE(230))
    found = rescue.trouble(memory)
    assert (found["kind"], found["again"], found["offline"]) == ("damaged", again, offline)
    assert (memory / DB).read_bytes() == before and (memory / KEY).exists()      # nothing is touched
    assert len(asked) == (3 if offline else 1)                                   # an answer is not asked for twice


def test_signed_out_and_no_copy(memory):
    damage_key(memory, None)
    found = rescue.trouble(memory)
    assert found["kind"] == "damaged" and not found["again"] and KEY in found["detail"]
    assert not (memory / KEY).exists()


@pytest.fixture
def locked(monkeypatch):
    """The Mac's keychain: it asks for its password every time, and the user says no."""
    class KeyringLocked(Exception):
        __module__ = "keyring.errors"
    asks = Mock(side_effect=KeyringLocked("Can't get password from keychain"))
    monkeypatch.setattr(rescue, "_unprotect", asks)
    return asks


def test_the_mac_keychain_is_locked(memory, locked):
    assert rescue.trouble(memory)["kind"] == "locked" and locked.call_count == 1
    assert not list(memory.glob("key.damaged-*"))


# ---- the sign-in ---------------------------------------------------------------------------------------
def test_a_sign_in_that_cannot_be_read_makes_way(memory, capsys):
    """Every request to the server reads it first, signing in again with it: nobody could."""
    ask.save_relay_token(memory, "made-up")
    (memory / cloud.REFRESH_FILE).write_bytes(NOISE(200))
    assert rescue.trouble(memory) is None
    assert ask.load_ai_key(memory, ask.RELAY_TOKEN_FILE) == "made-up" and not (memory / cloud.REFRESH_FILE).exists()
    (memory / ask.RELAY_TOKEN_FILE).write_bytes(bytes(200))
    with pytest.raises(ValueError):
        ask.load_ai_key(memory, ask.RELAY_TOKEN_FILE)
    assert rescue.trouble(memory) is None
    assert ask.load_ai_key(memory, ask.RELAY_TOKEN_FILE) is None
    assert (memory / f"{ask.RELAY_TOKEN_FILE}.unreadable").read_bytes() == bytes(200)
    ask.save_relay_token(memory, "the next one")
    assert rescue.trouble(memory) is None and ask.load_ai_key(memory, ask.RELAY_TOKEN_FILE) == "the next one"
    assert "made-up" not in capsys.readouterr().out


@pytest.mark.parametrize("winerror, gone", [(None, False), (32, False), (23, True), (1392, True)])
def test_a_sign_in_that_is_only_busy_stays(memory, monkeypatch, winerror, gone):
    ask.save_relay_token(memory, "made-up")
    e, real = PermissionError(13, "Permission denied"), Path.read_bytes
    e.winerror = winerror                                 # 23, 1392: the disk can't read it
    monkeypatch.setattr(Path, "read_bytes", lambda path: (_ for _ in ()).throw(e) if path.name == ask.RELAY_TOKEN_FILE
                        else real(path))
    assert rescue.trouble(memory) is None
    monkeypatch.undo()
    assert (memory / ask.RELAY_TOKEN_FILE).exists() != gone


# ---- the database ------------------------------------------------------------------------------------
def write(at, raw):
    def change(path):
        with path.open("r+b") as f:
            f.seek(at)
            f.write(raw)
    return change


def cut(share):
    return lambda path: os.truncate(path, int(path.stat().st_size * share))


DAMAGED_MEMORIES = {
    "first page zeros": write(0, bytes(PAGE)),
    "first page noise": write(0, NOISE(PAGE)),
    "one byte": write(2000, NOISE(64)),
    "all zeros": lambda path: path.write_bytes(bytes(path.stat().st_size)),
    "cut in half": cut(.5),
    "something else": lambda path: path.write_bytes(NOISE(PAGE * 20)),
}


@pytest.mark.parametrize("damage", DAMAGED_MEMORIES.values(), ids=DAMAGED_MEMORIES)
@pytest.mark.parametrize("copy", [True, False])
def test_a_damaged_memory_is_left_as_it_is(memory, monkeypatch, damage, copy):
    signed_in(memory, monkeypatch, crypto.load_key(memory))
    if copy:
        assert rescue.trouble(memory) is None
    damage(memory / DB)
    before = {p.name: p.read_bytes() for p in memory.iterdir()}
    found = rescue.trouble(memory)
    assert found["kind"] == "damaged" and not found["again"] and found["detail"].startswith("DatabaseError: ")
    after = {p.name: p.read_bytes() for p in memory.iterdir()}
    assert {k: v for k, v in after.items() if not k.endswith(("-wal", "-shm"))} == before


@pytest.mark.parametrize("damage", ["something else", "cut in half"])
def test_a_memory_that_does_not_open_is_let_go(memory, monkeypatch, damage):
    """Windows can't move the folder, or replace the file, while this program still has it open."""
    from sqlcipher3 import dbapi2
    DAMAGED_MEMORIES[damage](memory / DB)
    real, made = dbapi2.connect, []
    monkeypatch.setattr("deskmemory.store.sqlcipher3.connect", lambda *a, **k: made.append(real(*a, **k)) or made[-1])
    with pytest.raises(dbapi2.DatabaseError):
        Store(memory / DB)
    with pytest.raises(dbapi2.ProgrammingError, match="closed"):
        made[0].execute("SELECT 1")


@pytest.mark.parametrize("left", ["the key's copy", "screenshots"])
@pytest.mark.parametrize("empty", [True, False])
def test_the_database_is_gone(memory, left, empty):
    if left == "screenshots":
        (memory / "shots" / "2026-12-24").mkdir(parents=True)
        (memory / "shots" / "2026-12-24" / "1.webp.enc").write_bytes(b"made up")
    else:
        assert rescue.trouble(memory) is None
    (memory / DB).unlink()
    if empty:
        (memory / DB).touch()
    found = rescue.trouble(memory)
    assert found["kind"] == "damaged" and found["detail"] == f"{DB} is {'empty' if empty else 'gone'}"
    assert (memory / DB).exists() == empty


@pytest.mark.parametrize("code, words", [(5, "database is locked"), (10, "disk I/O error"), (13, "database or disk is full"),
                                         (14, "unable to open database file")])
def test_a_busy_file_is_no_damage(memory, monkeypatch, code, words):
    from sqlcipher3.dbapi2 import OperationalError
    e = OperationalError(words)
    e.sqlite_errorcode = code
    opens = Mock(side_effect=[e, e, Store(memory / DB)])
    monkeypatch.setattr("deskmemory.store.Store", opens)
    assert rescue.trouble(memory) is None and opens.call_count == 3        # over in a moment
    opens.side_effect = [e] * 9
    found = rescue.trouble(memory)
    assert (found["kind"], found["again"]) == ("busy", rescue.SOON) and words in found["detail"]


def test_a_key_file_that_another_program_has_is_no_damage(memory, monkeypatch):
    real = type(memory).read_bytes

    def denied(path):
        if path.name == KEY:
            raise PermissionError(13, "Permission denied")
        return real(path)
    monkeypatch.setattr(type(memory), "read_bytes", denied)
    assert rescue.trouble(memory)["kind"] == "busy"
    monkeypatch.undo()
    assert sorted(p.name for p in memory.iterdir() if p.name.startswith("key")) == [KEY]


def test_a_mistake_in_here_keeps_nobody_from_their_memory(memory, monkeypatch):
    monkeypatch.setattr(rescue, "_look", Mock(side_effect=TypeError("a mistake")))
    assert rescue.trouble(memory) is None


# ---- damage further on, which the recorder comes upon ---------------------------------------------------
def damage_captures(folder):
    """A page that opening the memory never looks at."""
    s = Store(folder / DB)
    page = s.conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'captures'").fetchone()[0]
    s.close()
    write((page - 1) * PAGE, NOISE(PAGE))(folder / DB)


def test_the_recorder_leaves_a_note(memory):
    damage_captures(memory)
    assert rescue.trouble(memory) is None                 # it opens
    s = Store(memory / DB)
    with pytest.raises(Exception) as first:
        s.conn.execute("SELECT * FROM captures").fetchall()
    assert rescue.is_damage(first.value)
    with pytest.raises(Exception) as second:              # the connection is of no use any more
        try:
            raise first.value
        finally:
            s.set_meta("a", "b")
    assert "readonly" in str(second.value) and rescue.is_damage(second.value)
    s.conn.close()
    rescue.note(memory, first.value)
    found = rescue.trouble(memory)
    assert found["kind"] == "damaged" and not found["again"] and "malformed" in found["detail"]


@pytest.mark.parametrize("e", [OSError("file locked"), RuntimeError("no such column: x"), sqlite3.OperationalError("locked"), None])
def test_other_problems_are_no_damage(e):
    assert not rescue.is_damage(e)


# ---- a new memory in its place -----------------------------------------------------------------------------
@pytest.fixture
def mine(memory):
    """This computer's own things: settings, consent, app lock, sign-ins."""
    s = privacy.load_settings(memory)
    s.ui_lang, s.exclude_apps, s.cloud_mode = "zh-Hant", ["secret.exe"], "convenient"
    s.ai_provider, s.ai_relay_url = "relay", config.DEFAULT_RELAY
    privacy.save_settings(memory, s)
    consent.configure(memory, True)
    lock = applock.AppLock(memory)
    lock.setup("482915", "pin")
    lock.set_mode("482915", True)
    ask.save_relay_token(memory, "made-up")
    return memory


@pytest.mark.parametrize("way", rescue.WAYS)
@pytest.mark.parametrize("damaged", [DB, KEY])
def test_a_new_memory_takes_the_place_of_a_damaged_one(mine, damaged, way):
    key = crypto.load_key(mine)
    (mine / damaged).write_bytes(NOISE(PAGE * 3))
    (mine / cloud.REFRESH_FILE).write_bytes(NOISE(200))                       # can't be read either
    before = {p.name: p.read_bytes() for p in mine.iterdir()}
    assert rescue.trouble(mine)["kind"] == "damaged"
    rescue.prepare(mine, way)
    assert mine.joinpath(DB).read_bytes() == before[DB] and restore.is_ready(mine)["rescue"] == way
    assert "kept in" in restore.apply_pending(mine)

    done = restore.take_done(mine)
    old = Path(done["old"])
    left = {p.name.removesuffix(".unreadable"): p.read_bytes() for p in old.iterdir()}
    assert done["rescue"] == way and left == before                           # nothing is lost
    assert rescue.trouble(mine) is None and screens(mine) == 0
    assert (crypto.load_key(mine) == key) == (damaged == DB)                  # a good key stays: the account may have it
    s = privacy.load_settings(mine)
    assert (s.ui_lang, s.exclude_apps, s.cloud_mode) == ("zh-Hant", ["secret.exe"], "off")
    assert consent.choice(mine) is True and applock.AppLock(mine).on
    assert ask.load_ai_key(mine, ask.RELAY_TOKEN_FILE) == "made-up" and not (mine / cloud.REFRESH_FILE).exists()
    store = Store(mine / DB)
    assert [store.get_meta("ui:" + k) for k in ("welcomed", "cloud_ask", "rescue")] == ["1", "1", way]
    store.close()


def test_a_new_memory_that_is_not_ready_is_not_used(mine, monkeypatch):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    monkeypatch.setattr(restore, "finish_prepare", Mock(side_effect=OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        rescue.prepare(mine, "new")
    assert restore.apply_pending(mine) is None and rescue.trouble(mine)["kind"] == "damaged"
    monkeypatch.undo()


@pytest.fixture
def app(mine):
    """The app after the restart that swapped the new memory in."""
    made = []

    def start(way, tray=None):
        (mine / DB).write_bytes(NOISE(PAGE * 3))
        rescue.prepare(mine, way)
        restore.apply_pending(mine)
        api = web.Api(Store(mine / DB, threads=True), mine, tray)
        api._relay_post = lambda path, body: {"error": "offline"}
        made.append(api)
        return api

    yield start
    for api in made:
        api.memory.close()
        api.team.close()
        api.store.close()


def test_the_speaker_says_where_the_old_files_are(app, mine):
    api = app("new")
    old, = mine.parent.glob(f"{mine.name}.before-restore-*")
    assert len(str(old)) > 40
    assert [(x["kind"], x["args"], x["read"]) for x in api.notices()["items"]] == [("rescued", [str(old)], False)]
    assert len(api.notices()["items"]) == 1


def test_what_was_picked_is_gone_through_once(app):
    api = app("file")
    assert api.settings()["rescue"] == "file"
    api.set_flag({"name": "rescue", "value": ""})
    assert api.settings()["rescue"] == ""


class Tray:
    def __init__(self):
        self.pauses = []

    def pause(self, on, *, reason="manual"):
        self.pauses.append((on, reason))


@pytest.mark.parametrize("name, age, takes", [("this one", 60, True), ("this one", 3600, False), ("another", 60, False)])
def test_the_account_is_not_in_use_on_another_computer(app, name, age, takes):
    """The old memory was open a minute ago, and to the server the new one is another computer."""
    tray, asked = Tray(), []
    api = app("cloud", tray)
    api.store.set_meta(cloud.DEVICE_NAME, "this one")
    api.store.set_meta("rescued_at", str(time.time() - age))

    def server(path, body):
        asked.append((path, body.get("force")))
        return {"ok": True} if body.get("force") else {"error": "in_use", "status": 409, "active": {"name": name}}
    api._relay_post = server
    r = api.account_beat()
    assert r["active"] is takes and asked == [("/v1/device/claim", None)] + [("/v1/device/claim", True)] * takes
    assert tray.pauses == ([(False, "device")] if takes else [(True, "device")])
    assert takes or r["by"] == name


# ---- what the window's page gets, and may ask for -------------------------------------------------------------
@pytest.fixture
def page(monkeypatch):
    made, done = [], []
    monkeypatch.setattr(restore, "relaunch", lambda: done.append("started again"))
    monkeypatch.setattr(crash, "relay_post", Mock(side_effect=OSError("offline")))

    def start(folder, found=None):
        p = rescue.Page(folder, found or rescue.trouble(folder), lambda: done.append("quit"), port=18765).start()
        made.append(p)
        return p
    start.done = done
    yield start
    for p in made:
        p.stop()


def get(p, path, body=None, token=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", p.port, timeout=20)
    headers = {"X-Token": p.token if token is None else token, "Host": host or f"127.0.0.1:{p.port}"}
    c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, json.loads(raw) if r.getheader("Content-Type") == "application/json" else raw.decode()


def wait_for(done, *want, seconds=8):
    end = time.monotonic() + seconds
    while tuple(done) != want and time.monotonic() < end:
        time.sleep(.02)
    assert tuple(done) == want


def test_the_page_is_all_there_is(mine, page):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    p = page(mine)
    status, html = get(p, "/")
    assert status == 200 and "showRescue" in html
    status, lock = get(p, "/api/lock")
    assert status == 200 and lock["lang"] == "zh-Hant" and lock["on"] is False
    assert {k: lock["rescue"][k] for k in ("kind", "ways", "stuck", "leaving")} == \
        {"kind": "damaged", "ways": True, "stuck": False, "leaving": False}
    assert "not a database" in lock["rescue"]["detail"]
    for path in ("/api/settings", "/api/me", "/api/day?day=2026-12-24", "/api/search?q=apples", "/api/image/1"):
        assert get(p, path) == (503, {"error": "rescue"})
    for path in ("/api/settings", "/api/restore/start", "/api/lock/remove", "/api/crash"):
        assert get(p, path, {"x": 1}) == (503, {"error": "rescue"})
    before = sorted(x.name for x in mine.parent.iterdir())
    for kw in ({"token": "wrong"}, {"token": ""}, {"host": "evil.example"}):
        assert get(p, "/api/rescue", {"do": "new"}, **kw)[0] == 403 and get(p, "/api/rescue/cloud", **kw)[0] == 403
    assert get(p, "/api/rescue", {"do": "delete"}) == (500, {"error": "ValueError: what"})
    assert sorted(x.name for x in mine.parent.iterdir()) == before and not page.done


def test_try_again(mine, page):
    good = (mine / DB).read_bytes()
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    rescue.note(mine, ValueError("what the recorder ran into"))
    p = page(mine)
    assert get(p, "/api/lock")[1]["rescue"]["detail"] == "ValueError: what the recorder ran into"
    status, r = get(p, "/api/rescue", {"do": "retry"})
    assert status == 200 and "not a database" in r["rescue"]["detail"] and not page.done         # looked again
    (mine / DB).write_bytes(good)
    assert get(p, "/api/rescue", {"do": "retry"}) == (200, {"restart": True})
    assert get(p, "/api/lock")[1]["rescue"]["leaving"] is True
    assert get(p, "/api/rescue", {"do": "new"}) == (200, {"restart": True}) and restore.is_ready(mine) is None
    wait_for(page.done, "started again", "quit")
    assert rescue.trouble(mine) is None and screens(mine) == 60


def test_a_locked_keychain_only_asks_when_the_user_tries_again(mine, page, locked, monkeypatch):
    monkeypatch.setattr(rescue, "SOON", .1)
    p = page(mine)
    p.since -= rescue.WAIT_FIRST + 1
    time.sleep(1.5)
    now = get(p, "/api/lock")[1]["rescue"]
    assert (now["kind"], now["ways"]) == ("locked", False) and locked.call_count == 1
    assert get(p, "/api/rescue", {"do": "retry"})[1]["rescue"]["kind"] == "locked" and locked.call_count == 2
    locked.side_effect = lambda raw: raw[len(b"for Ann:"):]                 # the right password
    assert get(p, "/api/rescue", {"do": "retry"}) == (200, {"restart": True})
    wait_for(page.done, "started again", "quit")


@pytest.mark.parametrize("way", rescue.WAYS)
def test_every_way_on_is_a_restart(mine, page, way):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    assert get(page(mine), "/api/rescue", {"do": way}) == (200, {"restart": True})
    wait_for(page.done, "started again", "quit")
    assert restore.is_ready(mine)["rescue"] == way and (mine / DB).stat().st_size == PAGE * 3


def test_a_folder_that_cannot_be_swapped(mine, page, monkeypatch):
    """Some program has a file of it open (Windows won't rename the folder then)."""
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    rescue.prepare(mine, "new")
    real = os.replace
    monkeypatch.setattr(os, "replace", Mock(side_effect=PermissionError(13, "Access is denied")))
    assert "trying again next start" in restore.apply_pending(mine)
    monkeypatch.setattr(os, "replace", real)
    p = page(mine)
    assert get(p, "/api/lock")[1]["rescue"]["stuck"] is True
    assert get(p, "/api/rescue", {"do": "retry"}) == (200, {"restart": True})       # the restart tries again
    wait_for(page.done, "started again", "quit")
    assert "kept in" in restore.apply_pending(mine) and rescue.trouble(mine) is None and screens(mine) == 0


def test_a_busy_memory_goes_on_by_itself(mine, page, monkeypatch):
    from sqlcipher3.dbapi2 import OperationalError
    e = OperationalError("database is locked")
    e.sqlite_errorcode = 5
    opens = Mock(side_effect=e)
    monkeypatch.setattr("deskmemory.store.Store", opens)
    monkeypatch.setattr(rescue, "SOON", .1)
    p = page(mine)
    state = get(p, "/api/lock")[1]["rescue"]
    assert (state["kind"], state["ways"]) == ("busy", False)
    p.since -= rescue.WAIT_FIRST + 1
    assert get(p, "/api/lock")[1]["rescue"]["ways"] is True                # it lasts: leave it to the user
    assert not page.done
    opens.side_effect = None
    wait_for(page.done, "started again", "quit")
    assert get(p, "/api/lock")[1]["rescue"]["leaving"] is True


def test_a_new_memory_that_cannot_be_made(mine, page, monkeypatch):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    p = page(mine)
    monkeypatch.setattr(rescue, "prepare", Mock(side_effect=OSError(28, "No space left on device")))
    status, r = get(p, "/api/rescue", {"do": "new"})
    assert status == 500 and "No space left" in r["error"] and not page.done
    assert get(p, "/api/lock")[1]["rescue"]["leaving"] is False


def test_quit(mine, page):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    assert get(page(mine), "/api/rescue", {"do": "quit"}) == (200, {"ok": True})
    wait_for(page.done, "quit")


@pytest.mark.parametrize("answer, want", [
    ({"memory": {"by": "Study", "at": 1_760_000_000, "key": True}},
     {"signed_in": True, "memory": {"by": "Study", "at": 1_760_000_000, "key": True}}),
    ({"memory": None}, {"signed_in": True, "memory": {}}),
    ({"error": "sign in again", "status": 401}, {"signed_in": False}),
    ({"error": "busy", "status": 503}, {"signed_in": True}),
    (OSError("offline"), {"signed_in": False}),
])
def test_is_there_a_backup_in_the_account(mine, page, monkeypatch, answer, want):
    (mine / DB).write_bytes(NOISE(PAGE * 3))
    p = page(mine)
    monkeypatch.setattr(crash, "relay_post", Mock(side_effect=[answer]))
    assert get(p, "/api/rescue/cloud") == (200, want)
    (mine / ask.RELAY_TOKEN_FILE).unlink()
    assert get(p, "/api/rescue/cloud") == (200, {"signed_in": False})
