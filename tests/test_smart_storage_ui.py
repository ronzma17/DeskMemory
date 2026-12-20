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
    for (const id of ["spaceCard","smartCard","autoCard","keepCard","daysCard","whereCard",
                      "setMsg","modal","modalBody"]) nodes[id] = element();
    spaceCache = {tidy:true,every:7,keep_shots:7,keep_keys:1825,keep_text:0};
    drawStorageCards();
    assert($("smartCard").hidden); // older desktop service
    Object.assign(spaceCache,{smart_storage:false, recent_budget_mb:650, key_budget_mb:40,
      storage_limit_gb:25, today_shot_bytes:0, effective_key_budget_mb:40, projected_year_bytes:null});
    drawStorageCards();
    const card = $("smartCard");
    assert(!card.hidden && !$("spSmartOn").checked && $("spSmartOptions").hidden);
    assert(card.html.includes(t("spSmartSwitch")) && card.html.includes(t("spSmartPick")));
    assert.equal($("spSmartCap").textContent,t("spSmartCap",650));
    for (const v of [0,15,25,50,20,30,35,40,300,350,400,500,600,650,800]) assert(card.html.includes('value="'+v+'"'));
    const edits = [];
    api = async(path, patch) => {
      assert.equal(path,"/api/storage/settings");
      edits.push(patch);
      return {...patch, every:1, every_by:"smart", projected_year_bytes:23.64e9};
    };
    await choose("spSmartOn",true);
    assert($("spSmartOn").checked && !$("spSmartOptions").hidden && $("spSmartSwitch").hidden);
    assert.equal(spaceCache.every,1);
    assert($("autoCard").html.includes(t("spSmartSchedule")));
    assert.equal($("kpKeysNote").textContent,t("spSmartKeyNote"));
    assert.equal($("spSmartYear").textContent,"23.6 GB");
    assert.equal($("spSmartToday").textContent,"0 B");
    assert($("spSmartHistory").hidden);  // backend without counters
    Object.assign(spaceCache, {smart_days:[],disk_pressure:true,effective_recent_budget_mb:350,
                              today_shot_bytes:349999900});
    drawStorageCards();
    assert.equal($("spSmartDailyCap").textContent,"350 MB");
    assert.equal($("spSmartPressure").textContent,t("spSmartPressure"));
    assert.equal($("spSmartCap").textContent,t("spSmartCap",350));
    assert.equal($("spSmartPaused").textContent,t("spSmartPaused"));
    assert.equal($("spSmartRecent").value,650); // never replace the user's menu choice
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
    assert.equal($("spSmartDailyCap").textContent,"650 MB");
    assert(!$("spSmartBreakdown").hidden);
    const table = $("spSmartDays").html;
    assert(!table.includes("invalid") && !table.includes("NaN"));
    assert(table.indexOf("12-02") < table.indexOf("12-01"));
    assert(table.includes("108 KB") && table.includes("0 B"));
    assert.equal(spaceCache.smart_days[0].day,"2026-12-01");
    assert($("spSmartCounts").html.includes("<strong>11</strong>"));
    assert($("spSmartCounts").html.includes("<strong>3</strong>"));
    assert($("spSmartCounts").html.includes("<strong>6</strong>"));
    const menu = $("spSmartRecent");
    await choose("spSmartRecent","500");
    await choose("spSmartKeys","50");
    await choose("spSmartTarget","15");
    assert.equal(menu,$("spSmartRecent"));
    assert.deepEqual(edits,[{smart_storage:true},{recent_budget_mb:500},{key_budget_mb:50},{storage_limit_gb:15}]);
    assert.equal($("spSmartWarning").textContent,t("spSmartConflict"));
    Object.assign(spaceCache,{effective_key_budget_mb:32,projected_year_bytes:14.99e9,
                             storage_over_target:true,today_shot_bytes:499.5e6});
    drawStorageCards();
    assert.equal($("spSmartEffective").textContent,"32 MB");
    assert.equal($("spSmartWarning").textContent,t("spSmartReduced"));
    assert.equal($("spSmartPaused").textContent,t("spSmartNear"));
    spaceCache.today_shot_bytes = 499998720;
    drawStorageCards();
    assert.equal($("spSmartPaused").textContent,t("spSmartPaused"));
    await choose("spSmartTarget","0");
    assert.equal($("spSmartWarning").textContent,"");
    api = async(_,patch)=>({...patch,projected_year_bytes:20e9});
    await choose("kpShots","3");
    assert.equal($("spSmartYear").textContent,"20.0 GB");
    assert.equal($("spKeepNote").textContent,t("spSmartNote",3));
    api = async()=>({error:"failed"});
    await choose("spSmartRecent","800");
    assert.equal(menu.value,500);
    await choose("spSmartOn",false);
    assert($("spSmartOn").checked && !$("spSmartOn").disabled);
    assert.equal($("setMsg").textContent,t("saveChoiceError"));
    Object.assign(spaceCache,{tidy:false,projected_year_bytes:null,storage_limit_gb:25,bytes:26e9});
    drawStorageCards();
    assert.equal($("spSmartYear").textContent,"—");
    assert.equal($("spSmartAnnual").textContent,t("spSmartOff"));
    assert.equal($("spSmartWarning").textContent,t("spSmartExceeded"));
    Object.assign(spaceCache,{tidy:true,keep_shots:0});
    drawStorageCards();
    assert.equal($("spSmartAnnual").textContent,t("spSmartForever"));
    api = async(_,patch)=>({...patch,every:7,every_by:""});
    await choose("spSmartOn",false);
    assert($("spSmartOptions").hidden);
    assert($("spSmartHistory").hidden && !$("spSmartDays").html);
    assert.equal($("kpKeysNote").textContent,t("kpKeysNote"));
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
