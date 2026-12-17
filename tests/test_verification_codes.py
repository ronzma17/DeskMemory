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
