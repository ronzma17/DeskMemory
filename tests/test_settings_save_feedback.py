"""Exercise the actual settings handlers with synthetic desktop API responses."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_storage_write_confirm_retry_and_ignore_late_response():
    ui = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text("utf8")

    def block(start, end):
        i = ui.index(start)
        return ui[i:ui.index(end, i)]

    code = "\n".join([
        block("let settingsWrites =", "function showSettings(msg)"),
        block("let storageVersion =", "function showStorage()"),
        'function controls() {',
        block('  const msg = $("setMsg");\n  const saved =', "  // automatic clean-up:"),
        "return saved;}",
        """
const assert=require("node:assert/strict");
const spaceCache={every:7,tidy:true,keep_shots:7},settings={font:'m'};
const msg={isConnected:true,textContent:'saved'}, $=()=>msg, t=k=>k;
let api, selected=7;
const toast=()=>{},drawStorageCards=()=>selected=spaceCache.every;
(async()=>{
  const save=controls();
  for (const result of [null,{error:'busy'},{every:7},{}]) {
    selected=3;
    api=async()=>{if(!result)throw new Error('500');return result;};
    await save('every',3);
    assert.equal(msg.textContent,'saveChoiceError');
    assert.equal(selected,7);
  }
  api=async()=>({every:3});
  await save('every',3);
  assert.equal(selected,3);
  assert.equal(msg.textContent,'saved');
  await save('tidy',false);
  assert.equal(spaceCache.tidy,true);
  assert.equal(msg.textContent,'saveChoiceError');
  await assert.rejects(saveStorage('keep_shots',14));
  assert.equal(spaceCache.keep_shots,7);
  await assert.rejects(saveChoice('/api/settings',{font:'s'}));
  assert.equal(settings.font,'m');
  api=async(_,patch)=>patch;
  await Promise.all([save('every',1),save('every',14)]);
  assert.equal(selected,14);
  const pending=save('every',7);
  msg.isConnected=false;
  msg.textContent='new page';
  await pending;
  assert.equal(msg.textContent,'new page');
})().catch(e=>{console.error(e);process.exitCode=1});
"""])
    subprocess.run(["node"], input=code, text=True, encoding="utf8", check=True, timeout=10)


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_record_private_persists_independently_of_privacy_navigation():
    ui = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text("utf8")
    assert ui.count('id="sPriv"') == 1
    start = ui.index("async function loadSystem(sys)")
    handler = ui[start:ui.index("// ---- account and security", start)]
    code = r"""
const assert = require("node:assert/strict");
const nav = {disabled:false}, controls = {sPriv:nav}, $ = id => controls[id];
const t = key => key, highlightRecommended = t, showSafe = ()=>{}, petSafe = ()=>{};
const errors = [], toast = key => errors.push(key);
let IS_MAC, sysCache, macPerm, api;
controls.sysRec = {set innerHTML(html){
  for (const [,id] of html.matchAll(/<input [^>]*id="([^"]+)"/g))
    controls[id] = {isConnected:true,disabled:false,checked:false};
}};
""" + handler + r"""
(async()=>{
  for (IS_MAC of [true,false]) {
    await loadSystem({record_private:false,safe_mode:false});
    const priv = $("sRecordPrivate"), safe = $("sSafe");
    priv.checked = true;
    api = async()=>{throw new Error("offline")};
    await priv.onchange();
    assert.equal(errors.pop(),"saveChoiceError");
    assert.equal(priv.checked,false);
    priv.checked = true;
    let finish;
    api = (_,body) => new Promise(resolve => finish = () => resolve({...sysCache,...body}));
    const pending = priv.onchange();
    assert.equal(safe.disabled,true);
    finish();
    await pending;
    assert.equal(sysCache.record_private,true);
    api = async(_,body)=>({...sysCache,...body});
    safe.checked = true;
    await safe.onchange();
    assert.equal(priv.disabled,true);
    assert.equal(priv.checked,false);
    assert.deepEqual(nav,{disabled:false});
    safe.checked = false;
    await safe.onchange();
    assert.equal(priv.disabled,false);
    assert.equal(priv.checked,true);
  }
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(["node"], input=code, text=True, encoding="utf8", check=True, timeout=10)
