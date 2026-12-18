import json
import urllib.error

import pytest

from deskmemory.applock import AppLock, FIRST_WAIT, FREE_TRIES
from deskmemory.config import Config
from deskmemory.web import WebUI, mask_email

from test_web import data, get, post  # noqa: F401  (fixture + helpers)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def test_a_pin_alone_doesnt_lock_the_window(tmp_path):
    lk = AppLock(tmp_path)
    assert lk.status()["has_pin"] is False and lk.valid("")
    lk.setup("4821", "pin")
    assert lk.has_pin and not lk.on and lk.valid("")          # PIN set, lock mode off: open
    # Four digits can appear by chance in the random salt or digest. Check
    # the full stored record and its encoding, not substrings of random hex.
    import re
    saved = json.loads((tmp_path / "applock.json").read_text())
    encoded = saved.pop("hash")
    assert saved == {"kind": "pin", "lock": False}
    assert re.fullmatch(r"scrypt\$[0-9a-f]{32}\$[0-9a-f]{64}", encoded)
    assert lk.set_mode("0000", True)["error"] == "wrong"
    k = lk.set_mode("4821", True)["key"]
    assert lk.on and lk.valid(k) and not lk.valid("")
    assert lk.unlock("0000")["error"] == "wrong"
    k2 = lk.unlock("4821")["key"]
    lk.lock_now()
    assert not lk.valid(k2)
    assert lk.set_mode("4821", False)["on"] is False and lk.valid("")


def test_old_lock_files_stay_locked(tmp_path):
    from deskmemory.applock import hash_secret
    (tmp_path / "applock.json").write_text(json.dumps({"kind": "pin", "hash": hash_secret("4821")}))
    assert AppLock(tmp_path).on


def test_weak_pins_are_refused(tmp_path):
    lk = AppLock(tmp_path)
    for bad in ("12", "abcd", "1111", "1234567890123"):
        with pytest.raises(ValueError):
            lk.setup(bad, "pin")
    with pytest.raises(ValueError):
        lk.setup("12345", "password")
    assert not lk.has_pin


def test_guessing_waits_longer_each_time_even_after_a_restart(tmp_path):
    c = Clock()
    lk = AppLock(tmp_path, now=c)
    lk.setup("4821", "pin")
    for i in range(FREE_TRIES - 1):
        assert lk.unlock("9999")["wait"] == 0
    assert lk.unlock("9999")["wait"] == FIRST_WAIT
    lk2 = AppLock(tmp_path, now=c)
    r = lk2.unlock("4821")
    assert r["error"] == "wait" and r["wait"] == FIRST_WAIT
    c.t += FIRST_WAIT
    assert lk2.unlock("9999")["wait"] == FIRST_WAIT * 2
    c.t += FIRST_WAIT * 2
    assert "key" in lk2.unlock("4821")
    assert lk2.unlock("9999")["wait"] == 0


def test_changing_keeps_lock_mode_and_remove_ends_it(tmp_path):
    lk = AppLock(tmp_path)
    lk.setup("4821", "pin")
    lk.set_mode("4821", True)
    lk.setup("hunter22", "password")                        # (the caller checked who it is)
    assert lk.on and lk.status()["kind"] == "password"
    assert lk.remove() == {**lk.status(), "has_pin": False, "on": False}


def test_mask_email():
    assert mask_email("ronald@gmail.com") == "r***d@gmail.com"
    assert mask_email("") == ""


def _ui(monkeypatch, hello=False, verify="ok", signed=False):
    ui = WebUI(Config(), port=18791).start()
    api = ui.api
    api.hello = lambda: hello
    api.verify = lambda: verify
    if not signed:
        monkeypatch.setattr(type(api), "_who", lambda self: {"hello": hello, "email": False, "to": "",
                                                            "free": not hello})
    return ui, api


def test_changing_the_pin_needs_proof_of_who_you_are(data, monkeypatch):
    ui, api = _ui(monkeypatch, hello=True, verify="cancelled")
    base, tok = f"http://127.0.0.1:{ui.port}", {"X-Token": ui.token}
    try:
        with pytest.raises(urllib.error.HTTPError) as e:              # no proof: refused
            post(base + "/api/lock/setup", {"secret": "4821", "kind": "pin"}, tok)
        assert e.value.code == 403
        assert post(base + "/api/pin/prove", {"method": "free"}, tok)[1]["error"] == "not_free"
        assert post(base + "/api/pin/prove", {"method": "hello"}, tok)[1]["error"] == "cancelled"
        api.verify = lambda: "ok"
        pf = post(base + "/api/pin/prove", {"method": "hello"}, tok)[1]["proof"]
        assert post(base + "/api/lock/setup", {"secret": "4821", "kind": "pin", "proof": pf}, tok)[1]["has_pin"]
        with pytest.raises(urllib.error.HTTPError):                     # a proof works once
            post(base + "/api/lock/setup", {"secret": "5555", "kind": "pin", "proof": pf}, tok)
    finally:
        ui.stop()


def test_server_gives_nothing_while_locked(data, monkeypatch):
    ui, api = _ui(monkeypatch)
    base, tok = f"http://127.0.0.1:{ui.port}", {"X-Token": ui.token}
    try:
        pf = post(base + "/api/pin/prove", {"method": "free"}, tok)[1]["proof"]   # no Hello, not signed in
        post(base + "/api/lock/setup", {"secret": "4821", "kind": "pin", "proof": pf}, tok)
        assert json.loads(get(base + "/api/today", tok)[1])                       # lock mode off: open
        key = post(base + "/api/lock/mode", {"secret": "4821", "on": True}, tok)[1]["key"]
        for path in ("/api/search?q=CMAU1234567", "/api/today", "/api/settings", "/api/chats"):
            with pytest.raises(urllib.error.HTTPError) as e:
                get(base + path, tok)
            assert e.value.code == 423
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + f"/api/image/{data[1][0]}?t={ui.token}")
        assert e.value.code == 423
        body = json.loads(get(base + "/api/lock", tok)[1])
        assert body["on"] and "hash" not in body
        assert get(base + "/", tok)[0] == 200
        assert json.loads(get(base + "/api/search?q=CMAU1234567", {**tok, "X-Unlock": key})[1])["hits"]
        assert get(base + f"/api/image/{data[1][0]}?t={ui.token}&u={key}")[0] == 200
        post(base + "/api/lock/now", {}, tok)
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + "/api/search?q=x", {**tok, "X-Unlock": key})
        assert e.value.code == 423
        pf = post(base + "/api/pin/prove", {"method": "free"}, tok)[1]["proof"]    # forgot: allowed while locked
        assert post(base + "/api/lock/remove", {"proof": pf}, tok)[1]["on"] is False
        assert json.loads(get(base + "/api/today", tok)[1])
    finally:
        ui.stop()
