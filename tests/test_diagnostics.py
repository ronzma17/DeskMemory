import io
import json
import sqlite3

import pytest

from deskmemory import __version__, crash, diagnostics as diag


def test_consent_required_and_no_backfill(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(diag, "_post", sent.append)
    assert diag.choice(tmp_path) is None
    assert not diag.record(tmp_path, "capture")
    assert not (tmp_path / diag.FILE).exists()
    for value in ["true", 1, None]:
        with pytest.raises(ValueError):
            diag.configure(tmp_path, value)
    diag.configure(tmp_path, False)
    assert diag.choice(tmp_path) is False
    assert not diag.record(tmp_path, "web")
    diag.configure(tmp_path, True)
    diag.flush(tmp_path)
    assert not sent
    diag.record(tmp_path, "database")
    diag.configure(tmp_path, False)
    diag.configure(tmp_path, True)
    diag.flush(tmp_path)
    assert not sent


def test_only_counters_leave_device(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    secret = "private@example.org /Users/name/Documents/bills ?t=secret"
    assert not diag.record(tmp_path, secret)
    assert not diag.record(tmp_path, "script", code=secret)
    for _ in range(2):
        assert diag.record(tmp_path, "web", ValueError(secret))
    calls = []

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == diag.DEFAULT_RELAY + "/v1/diagnostics"
            assert not request.has_header("Authorization")
            calls.append(json.loads(request.data))
            return io.BytesIO(b'{"ok":true}')

    monkeypatch.setattr(diag.urllib.request, "build_opener", lambda *_: Opener())
    diag.flush(tmp_path)
    diag.flush(tmp_path)
    assert calls == [dict(module="web", site="", code="invalid", version=__version__, count=2,
                          os=calls[0]["os"])]
    assert secret.encode() not in (tmp_path / diag.FILE).read_bytes()


def test_fatal_retry_and_concurrent_count(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    crash.record(tmp_path, RuntimeError("personal"), "tray", fatal=True)
    assert not crash.to_ask(tmp_path)
    seen = []

    def post(event):
        seen.append(event)
        if len(seen) == 1:
            raise TimeoutError
        if len(seen) == 2:
            diag.record(tmp_path, "app", code="fatal")
        return True

    monkeypatch.setattr(diag, "_post", post)
    with pytest.raises(TimeoutError):
        diag.flush(tmp_path)
    for _ in range(3):
        diag.flush(tmp_path)
    assert len(seen) == 3 and all(e["code"] == "fatal" and e["count"] == 1 for e in seen)


def test_expiry_tampering_and_withdrawal(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    for module in ["backup", "app", "ocr", "login"]:
        diag.record(tmp_path, module)
    with sqlite3.connect(tmp_path / diag.FILE) as db:
        db.execute("UPDATE queue SET created=0 WHERE module='backup'")
        db.execute("UPDATE queue SET code='secret' WHERE module='app'")
    sent = []

    def revoke(e):
        sent.append(e)
        diag.configure(tmp_path, False)
        return True

    monkeypatch.setattr(diag, "_post", revoke)
    diag.flush(tmp_path)
    assert [e["module"] for e in sent] == ["ocr"]
    assert not diag.choice(tmp_path)


def test_source_location_without_user_path(tmp_path, monkeypatch):
    diag.configure(tmp_path, True)
    sent = []
    monkeypatch.setattr(diag, "_post", lambda event: sent.append(event) or True)
    from deskmemory import backup
    try:
        backup.normalize_code(None)
    except Exception as exc:
        diag.record(tmp_path, "backup", exc)
    diag.flush(tmp_path)
    assert sent[0]["site"].startswith("backup.py:")
    assert sent[0]["site"].split(":")[1].isdecimal()


def test_prompt_after_three_days_then_seven_from_dismissal(tmp_path, monkeypatch):
    day = 86400
    now = 1700000000
    monkeypatch.setattr(diag.time, "time", lambda: now)
    def reminder(action):
        return diag.prompt(tmp_path, action)

    assert not reminder("open")
    now += 3 * day - 1
    assert not reminder("open")
    now += 1
    assert reminder("open")
    assert reminder("open")  # reading or deferring for another dialog never consumes a prompt
    assert reminder("show")
    assert not reminder("show")
    assert not diag.record(tmp_path, "app", code="fatal")
    now += 3600
    assert not reminder("dismiss")
    now += 7 * day - 1
    assert not reminder("open")
    now += 1
    assert reminder("open") and reminder("show")
    reminder("dismiss")
    now += 365 * day
    assert not reminder("open") and not reminder("show")
    assert diag.choice(tmp_path) is None
    diag.configure(tmp_path, True)
    assert diag.choice(tmp_path) is True


@pytest.mark.parametrize("choice", [True, False])
def test_explicit_choice_stops_all_reminders(tmp_path, monkeypatch, choice):
    now = 1700000000
    monkeypatch.setattr(diag.time, "time", lambda: now)
    assert not diag.prompt(tmp_path, "open")
    now += 3 * 86400
    assert diag.prompt(tmp_path, "open")
    diag.configure(tmp_path, choice)  # privacy settings changed during a pending reminder
    assert not diag.prompt(tmp_path, "show")
    now += 100 * 86400
    assert not diag.prompt(tmp_path, "open")
    assert diag.choice(tmp_path) is choice


def test_existing_install_and_abrupt_exit(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from deskmemory import consent
    now = 1700000000
    monkeypatch.setattr(diag.time, "time", lambda: now)
    consent.configure(tmp_path, True)
    now += 4 * 86400
    assert diag.prompt(tmp_path, "open")
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda _: diag.prompt(tmp_path, "show"), range(2))) == 1
    now += 6 * 86400
    assert not diag.prompt(tmp_path, "open")
    now += 86400
    assert diag.prompt(tmp_path, "show")
    now += 10 * 86400
    assert not diag.prompt(tmp_path, "show")


def test_prompt_ui_waits_for_idle_and_distinguishes_dismissal():
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    code = html[html.index("const diagPrompt ="):html.index("function wireDiagnostics()")]
    subprocess.run(["node"], input=r"""
const assert = require("node:assert/strict");
const params=new URLSearchParams(), page="today", t=String, diagDetails=()=>"";
let busy=true, visible=false, callback, timer, calls=[], stored=[], pagehide;
const elements={modal:{classList:{add(){visible=true},remove(){visible=false},contains(){return visible}}},
 modalBody:{},diagYes:{isConnected:true},diagNo:{},diagErr:{}};
const $=key=>elements[key], guideBusy=()=>busy;
const document={hidden:false,body:{matches:()=>false},addEventListener(){}};
const window={addEventListener(k,f){pagehide=f},removeEventListener(){pagehide=null}};
const setTimeout=(f,ms)=>{timer=f};
class MutationObserver{constructor(fn){callback=fn} observe(){} disconnect(){callback=null}}
const api=async (path,{action})=>{calls.push(action);return {due:true}};
const saveDiagnostics=async value=>{stored.push(value)};
""" + code + r"""
(async()=>{
 await scheduleDiagnostics(); await timer();
 assert.deepEqual(calls,["open"]);
 busy=false; await timer(); assert.ok(visible);
 visible=false; callback();
 assert.deepEqual(calls,["open","show","dismiss"]); assert.equal(pagehide,null);
 assert.deepEqual(stored,[]);
 for(const button of ["diagNo","diagYes"]){
   await scheduleDiagnostics(); await timer(); await elements[button].onclick();
   assert.equal(callback,null); assert.equal(pagehide,null);
 }
 assert.deepEqual(stored,[false,true]);
 assert.equal(calls.filter(a=>a==="dismiss").length,1);
})().catch(e=>{console.error(e);process.exitCode=1});
""", text=True, encoding="utf8", check=True, timeout=10)
