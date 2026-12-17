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
