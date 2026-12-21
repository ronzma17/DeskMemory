"""Test the shipped email form and its local relay bridge without sending any email."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import urllib.error
import urllib.request

import pytest

from deskmemory import crash


def test_sign_in_enter_focus_ime_and_one_request_at_a_time():
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    source = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    script = source[source.index("function busy(...ids)"):source.index("// ---- 12-10: when something goes wrong")]
    script += source[source.index("function drawLogin("):source.index("// subscription (12-08)")]
    script += r"""
const assert = require("node:assert/strict");
const document = {querySelector: () => ({innerHTML:""})}, SPARKS = [];
const setPage = () => {}, pref = () => false, giftGuest = () => false, esc = String, t = String;
const inviteCopy = () => {}, fields = {}, calls = [];
let focus, request, reload, transition, pending;
const $ = id => fields[id] ??= {style:{}, dataset:{}, value:"", isConnected:true,
  querySelectorAll:()=>[], focus(){focus=id;}, click(){if(!this.disabled) pending=this.onclick();}};
const authCall = (action,data) => {
  calls.push([action,data]);
  return new Promise(resolve => request=resolve);
};
const loadMe = () => new Promise(resolve => reload=resolve);
const leaveAuth = () => new Promise(resolve => transition=resolve);
function enter(id, extra={}) {
  $(id).onkeydown({key:"Enter", preventDefault(){}, ...extra});
}
async function run(){
  drawLogin("signin","");
  assert.match($("main").innerHTML, /id="lgGoogle"[\s\S]*id="lgNew"[\s\S]*id="lgErr"[\s\S]*id="lgSkip"/);
  assert.equal(typeof $("lgSkip").onclick, "function");
  $("lgTotpBox").style.display = "none";
  enter("lgPw"); assert.equal(focus,"lgEmail");
  $("lgEmail").value = "sample@example.invalid";
  enter("lgEmail"); assert.equal(focus,"lgPw");
  $("lgPw").value = " demo ";
  for (const event of [{isComposing:true},{keyCode:229},{repeat:true},{ctrlKey:true},{shiftKey:true},
                       {altKey:true},{metaKey:true},{defaultPrevented:true},{key:"Tab"}]) enter("lgPw",event);
  assert.equal(calls.length,0);
  enter("lgEmail");
  enter("lgPw");
  assert.deepEqual(calls,[["login",{email:"sample@example.invalid",password:" demo ",totp:""}]]);
  request({need:"totp"}); await pending;
  assert.equal($("lgTotpBox").style.display,"");
  assert.equal(focus,"lgTotp");
  enter("lgPw"); assert.equal(calls.length,1);
  $("lgTotp").value="demo";
  enter("lgTotp",{code:"NumpadEnter"});
  assert.equal(calls[1][1].totp,"demo");
  request({}); await Promise.resolve();
  enter("lgPw"); assert.equal(calls.length,2);
  reload(); await Promise.resolve();
  enter("lgEmail"); assert.equal(calls.length,2);
  transition(); await pending;
  assert.equal($("lgGo").disabled,false);
  enter("lgPw"); assert.equal(calls.length,3);
  request({}); await Promise.resolve(); reload(); await Promise.resolve(); transition(); await pending;
}
process.exitCode=1;
run().then(()=>{process.exitCode=0;}).catch(console.error);
"""
    subprocess.run(["node"], input=script, text=True, encoding="utf8", check=True, timeout=10)


def test_code_retry_delay_reaches_form(tmp_path, monkeypatch):
    def limited(req, **kwargs):
        data = {"detail": "Wait", "need": "cooldown", "retry_after": 17, "unused": "private"}
        raise urllib.error.HTTPError(req.full_url, 429, "Wait", {}, io.BytesIO(json.dumps(data).encode()))

    monkeypatch.setattr(urllib.request, "urlopen", limited)
    assert crash.relay_post(tmp_path, "/v1/auth/email-code", {}) == {
        "status": 429, "error": "Wait", "need": "cooldown", "retry_after": 17,
    }


@pytest.mark.parametrize("mode", ["signup", "forgot"])
def test_login_code_button(mode):
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    source = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")

    def snippet(start, end):
        offset = source.index(start)
        return source[offset:source.index(end, offset)]

    script = snippet("const I18N =", "// a change that didn't go through")
    script += snippet("const CODE_WAIT_S =", "function showLogin(")
    script += r"""
const assert = require("node:assert/strict");
const pad = n => String(n).padStart(2, '0');
const esc = String, dmIcon = () => "";
let now = 100, id = 0, response, error, calls = 0;
Date.now = () => now;
const timers = new Map();
const setTimeout = f => { timers.set(++id, f); return id; };
const clearTimeout = key => timers.delete(key);
function advance(ms) {
  now += ms;
  const run = [...timers.values()]; timers.clear();
  run.forEach(f => f());
}
const fields = {};
const $ = name => fields[name] ??= {isConnected:true,style:{},dataset:{},value:"",focus(){},
  classList:{toggle(key,on){this[key]=on;}}};
const send = $("lgSend"), email = $("lgEmail"), step = $("lgStep2"), code = $("lgCode");
const authCall = (action, body) => {
  assert.equal(action, "email-code");
  assert.equal(body.purpose, mode === "signup" ? "signup" : "reset");
  calls++;
  return new Promise(resolve => response = resolve);
};
async function run() {
  const intro = /<strong>.*<\/strong>/;
  for (LANG of ["en","zh-Hans","zh-Hant"]) {
    const hint = codeInboxHint("lgInbox");
    assert.match(hint, intro);
    for (const folder of ["Junk", "Spam", "Other"]) assert.ok(hint.includes(folder));
    assert.ok(hint.includes("DeskMemory"));
    const repeat = codeInboxHint("lgInbox", true);
    assert.match(repeat,/code-inbox repeat/);
    for (const folder of ["Junk","Spam","Other","DeskMemory"]) assert.ok(repeat.includes(folder));
    assert.match(repeat,/<b>.*<\/b>/);
  }
  LANG = "en";
  email.value = " USER@Example.invalid ";
  wireLoginCode(mode, () => false, m => error = m, () => {});
  const pending = send.onclick();
  await send.onclick();
  assert.equal(calls, 1);
  assert.equal(email.readOnly, true);
  response({sent:true}); await pending;
  assert.equal(send.disabled, true);
  assert.match(send.textContent,/1:00/);
  assert.equal(step.hidden, false);
  assert.equal($("lgInbox").classList.repeat, false);
  code.value = "123";
  email.value = "other@example.invalid"; email.oninput();
  assert.equal(code.value,"");
  assert.equal(step.hidden, true);
  assert.equal(send.disabled, false);
  email.value = "user@example.invalid"; email.oninput();
  advance(59999);
  assert.equal(send.disabled,true);
  await send.onclick();
  assert.equal(calls,1);
  advance(1);
  assert.equal(send.disabled,false);
  code.value = "123";
  const second = send.onclick();
  assert.equal($("lgInbox").classList.repeat, true);
  response({sent:true}); await second;
  assert.match($("lgInbox").innerHTML, /Not junk/);
  assert.equal(code.value,"");
  advance(60000);
  code.value = "123";
  const retry = send.onclick();
  response({status:429,need:"cooldown",error:"Wait",retry_after:23}); await retry;
  assert.match(send.textContent,/0:23/);
  assert.equal($("lgInbox").classList.repeat, true);
  assert.equal(repeatCodeRequest("mail:other@example.invalid"), false);
  assert.match($("lgSent").textContent,/No new email/);
  assert.equal(code.value,"123");
  advance(23000);
  const hourly = send.onclick();
  response({status:429,need:"rate_limit",error:"Wait",retry_after:3359}); await hourly;
  assert.match(send.textContent,/55:59/);
  assert.match($("lgSent").textContent,/5 emails/);
  advance(3359000);
  const failed = send.onclick();
  response({status:503,error:"Mail failed"}); await failed;
  assert.equal(error,"Mail failed");
  assert.equal(send.disabled,false);
  assert.equal(code.value,"123");
  const next = send.onclick();
  response({sent:true}); await next;
  assert.equal(code.value,"");
  assert.equal(send.disabled,true);
  assert.equal($("lgInbox").classList.repeat, true);
  send.isConnected = false;
  advance(1000);
  assert.equal(timers.size,0);
}
run().catch(e => { console.error(e); process.exitCode = 1; });
"""
    subprocess.run(["node"], input=f"const mode = {json.dumps(mode)};\n" + script,
                   text=True, encoding="utf8", check=True, timeout=10)


@pytest.mark.parametrize("mode", ["signup", "forgot"])
def test_enter_follows_the_visible_password_step(mode):
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    source = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")

    def part(start, end):
        index = source.index(start)
        return source[index:source.index(end, index)]

    script = part("function busy(...ids)", "// ---- 12-10: when something goes wrong")
    script += part("const PW_RULES =", "const authCall =")
    script += part("const CODE_WAIT_S =", "// subscription (12-08)")
    script += r"""
const assert = require("node:assert/strict");
const document={querySelector:()=>({innerHTML:""})}, SPARKS=[], fields={}, calls=[];
const t=String, esc=String, pad=String, giftArt=()=>"", dmIcon=()=>"", setPage=()=>{},
      pref=()=>false, giftGuest=()=>false, inviteCopy=()=>{}, setTimeout=()=>0;
let focus, pending, respond, leave;
const $=id=>fields[id]??={value:"",style:{},dataset:{},classList:{toggle(){}},isConnected:true,
 reportValidity:()=>true, querySelectorAll:()=>[],focus(){focus=id},
 click(){if(!this.disabled)pending=this.onclick()}};
const authCall=(name,data)=>{calls.push(name);return new Promise(resolve=>respond=resolve)};
const loadMe=async()=>{}, leaveAuth=()=>new Promise(resolve=>leave=resolve);
const enter=(id,extra={})=>$(id).onkeydown({key:"Enter",preventDefault(){},...extra});
async function run(){
 drawLogin(mode,"");
 $("lgStep2").hidden=true;
 $("lgTotpBox").style.display="none";
 $("lgEmail").value="test@example.invalid";
 for(const e of [{repeat:true},{isComposing:true},{keyCode:229},{shiftKey:true}]) enter("lgEmail",e);
 assert.equal(calls.length,0);
 enter("lgEmail");enter("lgEmail");
 assert.deepEqual(calls,["email-code"]);
 respond({sent:true});await pending;
 $("lgSend").disabled=false; // Even after cooldown, Enter must not resend.
 $("lgCode").value="123";enter("lgEmail");assert.equal(focus,"lgCode");
 $("lgCode").value="123456";enter("lgCode");assert.equal(focus,"lgNewPw");
 $("lgNewPw").value="bad";enter("lgNewPw");assert.equal(calls.length,1);
 $("lgNewPw").value="Example!2";enter("lgNewPw");enter("lgNewPw");
 assert.deepEqual(calls,["email-code","set-password"]);
 respond({need:"totp"});await pending;
 enter("lgNewPw");assert.equal(focus,"lgTotp");assert.equal(calls.length,2);
 $("lgTotp").value="123456";enter("lgTotp",{code:"NumpadEnter"});
 respond({});await Promise.resolve();await Promise.resolve();enter("lgTotp");
 assert.equal(calls.length,3);leave();await pending;
}
process.exitCode=1;
run().then(()=>{process.exitCode=0}).catch(console.error);
"""
    subprocess.run(["node"], input=f"const mode = {json.dumps(mode)};\n" + script,
                   text=True, encoding="utf8", check=True, timeout=10)
