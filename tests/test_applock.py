import json
import urllib.error

import pytest

from deskmemory.applock import AppLock, FIRST_WAIT, FREE_TRIES
from deskmemory.config import Config
from deskmemory.web import WebUI

from test_web import data, get, post  # noqa: F401  (fixture + helpers)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_pin_is_hashed_and_unlocks(tmp_path):
    lk = AppLock(tmp_path)
    assert not lk.on and lk.valid("")                     # off: everything open
    r = lk.setup("4821", "pin")
    assert lk.on and r["key"] and lk.valid(r["key"])
    assert "4821" not in (tmp_path / "applock.json").read_text()
    assert not lk.valid("") and not lk.valid("guess")
    assert lk.unlock("0000")["error"] == "wrong"
    k = lk.unlock("4821")["key"]
    assert lk.valid(k)
    lk.lock_now()
    assert not lk.valid(k)


def test_weak_pins_are_refused(tmp_path):
    lk = AppLock(tmp_path)
    for bad in ("12", "abcd", "1111", "1234567890123"):
        with pytest.raises(ValueError):
            lk.setup(bad, "pin")
    with pytest.raises(ValueError):
        lk.setup("12345", "password")
    assert not lk.on


def test_guessing_waits_longer_each_time_even_after_a_restart(tmp_path):
    c = Clock()
    lk = AppLock(tmp_path, now=c)
    lk.setup("4821", "pin")
    for i in range(FREE_TRIES - 1):
        assert lk.unlock("9999")["wait"] == 0
    assert lk.unlock("9999")["wait"] == FIRST_WAIT
    lk2 = AppLock(tmp_path, now=c)                        # quit and start again: still waiting
    r = lk2.unlock("4821")
    assert r["error"] == "wait" and r["wait"] == FIRST_WAIT
    c.t += FIRST_WAIT
    assert lk2.unlock("9999")["wait"] == FIRST_WAIT * 2   # doubles
    c.t += FIRST_WAIT * 2
    assert "key" in lk2.unlock("4821")                    # right one: counter reset
    assert lk2.unlock("9999")["wait"] == 0


def test_idle_key_expires_unless_the_page_is_used(tmp_path):
    c = Clock()
    lk = AppLock(tmp_path, now=c)
    k = lk.setup("4821", "pin", idle=5)["key"]
    c.t += 4 * 60
    assert lk.alive(k)
    c.t += 5 * 60                                         # used 5 min ago: within grace
    assert lk.valid(k)
    c.t += 2 * 60
    assert not lk.valid(k)
    k2 = lk.unlock("4821")["key"]
    lk.set_idle(k2, 0)                                    # only when the window closes
    c.t += 10 * 3600
    assert lk.valid(k2)


def test_change_and_turn_off_need_the_current_one(tmp_path):
    lk = AppLock(tmp_path)
    lk.setup("4821", "pin")
    assert lk.setup("5555", "pin", current="0000")["error"] == "wrong"
    lk.setup("hunter22", "password", current="4821")
    assert lk.status()["kind"] == "password"
    assert lk.turn_off("4821")["error"] == "wrong"
    assert lk.turn_off("hunter22")["on"] is False


def test_forgot_needs_windows_to_say_its_you(tmp_path):
    lk = AppLock(tmp_path)
    lk.setup("4821", "pin")
    assert lk.forgot(lambda: "cancelled")["error"] == "cancelled" and lk.on
    r = lk.forgot(lambda: "ok")
    assert not lk.on and r["key"]


def test_server_gives_nothing_while_locked(data):
    ui = WebUI(Config(), port=18790).start()
    base = f"http://127.0.0.1:{ui.port}"
    tok = {"X-Token": ui.token}
    try:
        code, r = post(base + "/api/lock/setup", {"secret": "4821", "kind": "pin"}, tok)
        assert r["on"]
        for path in ("/api/search?q=CMAU1234567", "/api/today", "/api/settings", "/api/chats"):
            with pytest.raises(urllib.error.HTTPError) as e:
                get(base + path, tok)
            assert e.value.code == 423
        with pytest.raises(urllib.error.HTTPError) as e:       # pictures too
            get(base + f"/api/image/{data[1][0]}?t={ui.token}")
        assert e.value.code == 423
        code, body = get(base + "/api/lock", tok)                # the lock screen itself is free
        assert json.loads(body)["on"] and "hash" not in json.loads(body)
        code, body = get(base + "/", tok)                        # the empty page too
        assert code == 200
        code, r = post(base + "/api/lock/unlock", {"secret": "4821"}, tok)
        key = r["key"]
        code, body = get(base + "/api/search?q=CMAU1234567", {**tok, "X-Unlock": key})
        assert json.loads(body)["hits"]
        code, body = get(base + f"/api/image/{data[1][0]}?t={ui.token}&u={key}")
        assert code == 200
        post(base + "/api/lock/now", {}, tok)
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + "/api/search?q=x", {**tok, "X-Unlock": key})
        assert e.value.code == 423
    finally:
        ui.stop()
