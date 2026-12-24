"""Exercise the shipped mascot gesture handlers without a native desktop."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_mascot_mouse_and_interrupted_drag():
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    js = (html[html.index("function petInit()"):html.index("function petLabel()")]
          + html[html.index("const petBusy ="):html.index("const BODY =")]
          + html[html.index("function hoopInit("):html.index("// place the brain:")]
          + html[html.index("function finishThrow("):html.index("// The championship scene")])
    subprocess.run(["node"], check=True, timeout=10, encoding="utf8", input=js + r"""
const assert = require("node:assert/strict");
const noop = () => {}, $ = () => null, petSvg = () => "", petLabel = noop, scheduleAct = noop;
const welcoming = false, petMode = "idle", hoopMove = noop;
let taps = 0, captured = null, hoop = null;
const petIt = () => taps++;
function target() {
  const handlers = {};
  return {addEventListener(k,f){handlers[k]=f}, emit(k,e){handlers[k]?.(e)}};
}
const window = target(), pet = {...target(), style:{}, classList:{add:noop,remove:noop},
  setAttribute:noop, contains:n=>n===pet, setPointerCapture:id=>captured=id,
  hasPointerCapture:id=>id===captured, releasePointerCapture:()=>captured=null};
const document = {...target(), createElement:()=>pet, body:{appendChild:noop}, elementFromPoint:()=>pet};
function gameStart(pet,e,release) {
  hoop = {pet,release,court:{style:{},classList:{remove:noop},remove:noop}};
}
petInit();
assert.notEqual(pet.tabIndex,0);
assert.equal(pet.onkeydown,undefined);
assert.equal(pet.onclick,undefined);
const pointer = (event,props={}) => pet.emit(event,{isTrusted:true,pointerType:"mouse",
  button:0,buttons:1,pointerId:1,clientX:10,clientY:10,...props});
for (const props of [{button:2},{pointerType:"touch"},{pointerType:"pen"},{isTrusted:false}]) {
  pointer("pointerdown",props); pointer("pointerup",props);
}
assert.equal(taps,0);
pointer("pointerdown"); assert.equal(captured,1);
pointer("pointerup"); assert.equal(taps,1);
for (const stop of [
  ()=>pointer("pointercancel"), ()=>pointer("lostpointercapture"),
  ()=>pointer("pointermove",{buttons:0}), ()=>window.emit("blur"),
  ()=>window.emit("keydown",{key:"Escape",preventDefault:noop,stopImmediatePropagation:noop}),
  ()=>{document.hidden=true;document.emit("visibilitychange");document.hidden=false}
]) {
  pointer("pointerdown"); pointer("pointermove",{clientX:34});
  pointer("pointercancel",{pointerId:2}); assert.ok(hoop);
  finishThrow(hoop,false,1);
  stop(); assert.equal(hoop,null); assert.equal(captured,null);
  pointer("pointerup"); assert.equal(taps,1);
}
pointer("pointerdown"); pointer("pointermove",{clientX:34});
const latest=hoop;
setTimeout(()=>{assert.ok(latest);assert.equal(hoop,latest);pointer("pointerup");assert.equal(hoop,null)},10);
""")
