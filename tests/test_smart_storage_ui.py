"""Exercise the localized storage card and clean-up confirmation using the shipped handlers."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_smart_storage_controls_and_plan():
    ui = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text("utf8")

    def block(start, end):
        i = ui.index(start)
        return ui[i:ui.index(end, i)]

    code = "\n".join([
        block("const I18N =", "// a change that didn't go through"),
        block("let settingsWrites =", "function showSettings(msg)"),
        block("const fmtBytes =", '// "Storage":'),
        block("let storageVersion =", "function showStorage()"),
        block("function drawSmartStorage(", "// ---- the end of AI organization:"),
        block("async function cleanUp(", "async function showAbout"),
        r"""
const assert = require("node:assert/strict");
let nodes, api, cleaning = false, estimating = false;
const $ = id => nodes[id], noop = () => {}, toast = noop, cleanControls = noop, followClean = noop;
const settings = {capture_every:5}, captureEveryBox = noop, drawSpace = drawStorageCards;
const esc = v => v, sysCache = {data_dir:"/tmp"}, locationNote = noop, dmIcon = noop;
const suitOf = noop, suitTag = () => "", suitLine = () => "";
const document = {querySelectorAll:()=>[], querySelector:()=>({value:"3"})};
class MutationObserver { observe(){} disconnect(){} }
function element() {
  return {isConnected:true, classList:{toggle:noop, contains:()=>false, add:noop, remove:noop},
    focus:noop,
    set innerHTML(html) {
      this.html = html;
      for (const [,id] of html.matchAll(/ id="([^"]+)"/g)) nodes[id] = element();
    },
    insertAdjacentHTML(_, html) { this.innerHTML = html; }
  };
}
async function choose(id, value) {
  $(id)[typeof value === "boolean" ? "checked" : "value"] = value;
  await $(id).onchange();
}
(async()=>{
  const keys = words => Object.keys(words).filter(k=>k.startsWith("spSmart")).sort();
  for (LANG of ["en", "zh-Hans", "zh-Hant"]) {
    assert.deepEqual(keys(I18N[LANG]), keys(I18N.en));
    for (const key of keys(I18N.en)) {
      assert(t(key).trim());
      if (LANG !== "en") assert.notEqual(t(key), I18N.en[key]);
    }
    nodes = {};
    for (const id of ["spaceCard","smartCard","autoCard","ceCard","spKeepNote","daysCard","whereCard",
                      "setMsg","modal","modalBody"]) nodes[id] = element();
    spaceCache = {tidy:true,every:7,keep_shots:7,keep_keys:1825,keep_text:0};
    drawStorageCards();
    assert($("smartCard").hidden); // older desktop service
    Object.assign(spaceCache,{smart_storage:true, recent_budget_mb:650, key_budget_mb:40,
      storage_limit_gb:25, today_shot_bytes:0, effective_key_budget_mb:40, projected_year_bytes:23.64e9});
    drawStorageCards();
    assert(!$("smartCard").hidden);
    for (const id of ["On", "Recent", "Keys", "Target", "Effective", "DailyCap", "Cap"])
      assert(!$("spSmart"+id));
    assert($("ceCard").html.includes(t("spSmartAbout")));
    assert($("ceCard").html.includes(t("spSmartSeconds",5)));
    assert.equal($("spKeepNote").textContent,t("spSmartPick"));
    assert($("autoCard").html.includes(t("kpForever")));
    for (const d of [1,3,7,14,31]) assert($("autoCard").html.includes('data-every="'+d+'"'));
    // Missing disk data must not trigger the daily recommendation. A full disk must.
    Object.assign(spaceCache,{every_auto:true,recommended_every:null,free:0,low_disk:15e9});
    drawStorageCards();
    assert($("autoCard").html.includes(t("spSmartNoDisk")));
    assert(!$("autoCard").html.includes("0 B"));
    Object.assign(spaceCache,{every:1,recommended_every:1});
    drawStorageCards();
    assert($("autoCard").html.includes(t("spSmartAdaptive","0 B")));
    assert(!$("autoCard").html.includes(t("spSmartRecover")));
    spaceCache.free = 20e9;
    drawStorageCards();
    assert($("autoCard").html.includes(t("spSmartRecover")));
    assert.equal($("spSmartYear").textContent,"23.6 GB");
    assert.equal($("spSmartToday").textContent,"0 B");
    assert($("spSmartHistory").hidden);  // backend without counters
    Object.assign(spaceCache, {smart_days:[],disk_pressure:true,effective_recent_budget_mb:350,
                              today_shot_bytes:349999900});
    drawStorageCards();
    assert.equal($("spSmartPressure").textContent,t("spSmartPressure"));
    assert.equal($("spSmartPaused").textContent,t("spSmartPaused"));
    assert(!$("spSmartHistory").hidden && $("spSmartBreakdown").hidden);
    assert($("spSmartCounts").html.includes(t("spSmartEmpty")));
    Object.assign(spaceCache, {smart_days:[
      {day:"2026-12-01",webp:2,dmr:3,ocr_only:5,image_bytes:108400},
      {day:"2026-12-02",jpeg:1,avif:1,duplicate:2,delta:2,preview:3,ocr_only:1,image_bytes:0},
      {day:"<invalid>",preview:100}
    ],disk_pressure:false,today_shot_bytes:0});
    delete spaceCache.effective_recent_budget_mb;
    drawStorageCards();
    assert.equal($("spSmartCoverage").textContent,t("spSmartCoverage",70));
    assert.equal($("spSmartPressure").textContent,"");
    assert(!$("spSmartBreakdown").hidden);
    const table = $("spSmartDays").html;
    assert(!table.includes("invalid") && !table.includes("NaN"));
    assert(table.indexOf("12-02") < table.indexOf("12-01"));
    assert(table.includes("108 KB") && table.includes("0 B"));
    assert.equal(spaceCache.smart_days[0].day,"2026-12-01");
    assert($("spSmartCounts").html.includes("<strong>11</strong>"));
    assert($("spSmartCounts").html.includes("<strong>3</strong>"));
    assert($("spSmartCounts").html.includes("<strong>6</strong>"));
    Object.assign(spaceCache,{effective_recent_budget_mb:500,today_shot_bytes:499.5e6});
    drawStorageCards();
    assert.equal($("spSmartPaused").textContent,t("spSmartNear"));
    const edits = [];
    api = async(path, patch) => {
      assert.equal(path,"/api/storage/settings");
      edits.push(patch);
      return {...patch,projected_year_bytes:20e9};
    };
    // A custom period from an older client must survive unrelated changes.
    spaceCache.keep_shots = 9;
    $("kpOpen").onclick();
    assert($("modalBody").html.includes('value="9" selected disabled'));
    $("kpShots").value = "9"; $("kpKeys").value = "1825"; $("kpText").value = "0";
    await $("kpSave").onclick();
    assert.deepEqual(edits,[]);
    $("kpShots").value = "14";
    await $("kpSave").onclick();
    assert.deepEqual(edits,[{keep_shots:14}]);
    assert.equal($("spSmartYear").textContent,"20.0 GB");
    api = async()=>({error:"failed"});
    await choose("spWarn",true);
    assert.equal($("setMsg").textContent,t("saveChoiceError"));
    Object.assign(spaceCache,{tidy:false,projected_year_bytes:null,storage_limit_gb:25,bytes:26e9});
    drawStorageCards();
    assert.equal($("spSmartYear").textContent,"—");
    assert($("autoCard").html.includes(t("spSmartOff")));
    assert(!$("autoCard").html.includes('data-every='));
    Object.assign(spaceCache,{tidy:true,keep_shots:0});
    drawStorageCards();
    assert.equal($("spKeepNote").textContent,t("spSmartForever"));
    // A different window may have changed the mode. Confirm exactly the previewed policy.
    for (const smart of [false,true]) {
      spaceCache.smart_storage = !smart;
      const calls = [];
      api = async(path, body) => {
        if (path === "/api/storage/plan") return {smart_storage:smart,choices:[{shots:3,keep:3,free:1e6,
          ...(smart ? {preview:"selection",preview_at:123} : {})}]};
        calls.push([path,body]);
      };
      const done = cleanUp();
      await new Promise(setImmediate);
      assert($("modalBody").html.includes(t(smart ? "spSmartManual" : "spWhat")));
      $("spYes").onclick();
      await done;
      assert.deepEqual(calls,[["/api/storage/clean",{keep:3,smart_storage:smart,
        ...(smart ? {preview:"selection",preview_at:123} : {})}]]);
    }
  }
})().catch(e=>{console.error(e);process.exitCode=1});
"""])
    subprocess.run(["node"], input=code, text=True, encoding="utf8", check=True, timeout=10)
