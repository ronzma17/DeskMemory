"""Run the desktop welcome gift controls with a local clock and a delayed claim response."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.fixture(scope="module")
def gift_js():
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    start = html.index("const giftArt =")
    plans = html[html.index("const freePlan ="):html.index("// 12-09: signed out")]
    return plans + html[start:html.index("// ---- a first-day guide", start)] + r"""
const assert = require("node:assert/strict");
const fresh = user => ({signed_in:true, user, plan:"free", welcome:{pending:true, days:30}});
let me = fresh("demo"), seconds = 599, resolveRequest, finishAnimation;
const settings = {capture_enabled:false}, sysCache = {recorder:{paused:false}};
let calls = [], animations = 0, signs = 0, progressReads = 0;
const elements = Object.fromEntries(["giftPill","gfIn","gfTitle","gfBar","gfProgress","gfWhy"].map(id=>[id,{}]));
const $ = key => elements[key];
elements.gfBar.style = {};
elements.giftPill.classList = {toggle(){}};
elements.giftPill.querySelector = () => ({});
const pad = n => String(n).padStart(2,"0"), t = key => key, esc = String, page = "week";
const renderAccount = () => {syncGiftClock(); paintGift();};
const openSignIn = () => { signs++; }, toast = () => {}, loadMe = async () => {};
function needSignIn() { return !me.signed_in && !me.own_key; }
function api(path, body) {
  if (path === "/api/welcome") { progressReads++; return Promise.resolve({seconds}); }
  assert.equal(path, "/api/welcome/claim");
  calls.push(body);
  return new Promise(resolve => { resolveRequest = resolve; });
}
giftCongrats = () => { animations++; return new Promise(resolve => { finishAnimation = resolve; }); };
"""


def run_gift(js, checks):
    stub = """
const setTimeout = () => 1, clearTimeout = () => {};
const document = {addEventListener(){}, body:{matches:()=>false}};
"""
    # Unresolved promises alone don't keep Node running. Require an explicit finish.
    script = stub + js + "\nprocess.exitCode=1; (async()=>{\n" + checks + "\nprocess.exitCode=0; })();"
    subprocess.run(["node"], input=script, text=True, encoding="utf8", check=True, timeout=10)


def test_claim_requires_click_and_receipt_waits_for_animation(gift_js):
    run_gift(gift_js, """
renderAccount();
await giftTick();
assert.equal($("gfProgress").textContent, "9:59 / 10:00");
assert.ok($("gfIn").disabled && $("giftPill").disabled);
await claimGift();
seconds = 600;
await giftTick();
renderAccount();
assert.ok(!$("gfIn").disabled && !$("giftPill").disabled);
assert.deepEqual(calls, []);
assert.equal(animations, 0);
const pending = claimGift();
giftClick();
assert.ok($("gfIn").disabled && $("giftPill").disabled);
assert.deepEqual(calls, [{manual:true, owner:"demo"}]);
assert.equal(animations, 0);
resolveRequest({claimed:true});
await Promise.resolve(); await Promise.resolve();
assert.equal(animations, 1);
// A background account refresh sees the server grant before the popup closes.
me = {...me, plan:"welcome", welcome:{pending:false, days:30}, diary_until:Date.now()/1000 + 30*86400};
renderAccount();
assert.equal(blockAI(), true);
assert.doesNotMatch(giftPill(), /giftReceipt/);
finishAnimation();
await pending;
assert.match(giftPill(), /giftReceipt/);
assert.equal(calls.length, 1);
""")


def test_ai_controls_wait_for_a_manual_claim_even_with_a_legacy_free_model(gift_js):
    run_gift(gift_js, """
let opened = 0;
showGiftGate = () => { opened++; };
me.ai = true;
renderAccount();
await giftTick();
assert.equal(blockAI(), true);
assert.equal(blockAI({history:true}), true);
seconds = 600;
await giftTick();
assert.ok(giftReady());
assert.equal(blockAI(), true);
assert.equal(blockAI({history:true}), true);
assert.equal(opened, 4);
assert.deepEqual(calls, []);
me = {signed_in:false,gift_fresh:true};
assert.equal(blockAI(), true);
assert.equal(opened, 5);
assert.equal(signs, 0);
""")


def test_gift_gate_respects_existing_access(gift_js):
    run_gift(gift_js, """
for (const x of [{plan:"welcome"},{plan:"pro",why:"comped"},{plan:"max"},
                 {plan:"free",why:"credits",credits:10,welcome:{pending:true}},
                 {signed_in:false,own_key:true,gift_fresh:true}]) {
  me = {signed_in:true,ai:true,...x};
  assert.equal(blockAI(), false);
  assert.equal(blockAI({history:true}), false);
}
assert.deepEqual(calls, []);
""")


def test_guest_login_errors_and_account_switch_never_claim(gift_js):
    run_gift(gift_js, """
me = {signed_in:false, gift_fresh:true};
seconds = 600;
renderAccount();
document.hidden = true;
await giftTick();
assert.equal(progressReads, 0);
document.hidden = false;
await giftTick();
giftClick();
assert.equal(signs, 1);
me = fresh("demo");
renderAccount();
await giftTick();
assert.equal(calls.length, 0);
let pending = claimGift();
resolveRequest({claimed:false, why:"busy"});
await pending;
assert.ok(!$("gfIn").disabled);
pending = claimGift();
me = fresh("other");
renderAccount();
resolveRequest({claimed:true});
await pending;
assert.equal(animations, 0);
assert.equal(giftRemaining(), 0);
await giftTick();
pending = claimGift();
resolveRequest({claimed:false, why:"not_ready"});
await pending;
assert.ok($("gfIn").disabled && $("giftPill").disabled);
assert.equal(animations, 0);
""")


def test_admin_preview_only_animates_after_manual_claim(gift_js):
    run_gift(gift_js, """
me.preview = "gift";
renderAccount();
await giftTick();
assert.equal($("gfProgress").textContent, "9:40 / 10:00");
giftClock.start -= 20000;
await giftTick();
assert.equal(animations, 0);
const pending = claimGift();
assert.equal(animations, 1);
finishAnimation();
await pending;
assert.match(giftPill(), /giftReceipt/);
assert.equal(progressReads, 0);
assert.deepEqual(calls, []);
me = fresh("demo");
renderAccount();
assert.equal(giftRemaining(), 0);
""")


def test_gift_explains_when_window_must_stay_visible(gift_js):
    run_gift(gift_js, """
syncGiftClock();
await giftTick();
assert.equal($("gfTitle").textContent, "gfT");
assert.match($("gfWhy").textContent, /gfVisible/);
settings.capture_enabled = true;
paintGift();
assert.doesNotMatch($("gfWhy").textContent, /gfVisible/);
sysCache.recorder.paused = true;
paintGift();
assert.match($("gfWhy").textContent, /gfVisible/);
seconds = 600;
await giftTick();
assert.equal($("gfTitle").textContent, "gfReadyT");
assert.doesNotMatch($("gfWhy").textContent, /gfVisible/);
""")


def test_first_day_only_counts_recorded_activity_and_keeps_the_gift_clock(gift_js):
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    guide = html[html.index("const NEW_USER_S ="):html.index("// Shared compact search")]
    run_gift(gift_js + guide + "\nconst faceBrain = () => '', noticeIcon = () => '';\n", """
const empty = {screens:0,active_s:0}, recent = {screens:3,active_s:180};
const beta = newcomerCard(empty, "unavailable", true);
assert.match(beta, /ncBetaBody/);
assert.match(beta, /data-section="sub"/);
assert.doesNotMatch(beta, /meter|ncProg|ncSearch|ncWaiting/);
assert.match(giftCard(false), /gfBar/);
assert.doesNotMatch(giftCard(false), /ncSearch/);
assert.doesNotMatch(giftCard(true), /ncSearch|gfExamples/);
for (const [state, title] of [["unavailable","ncViewer"],["paused","ncPaused"],["off","ncOff"]]) {
  const card = newcomerCard(empty, state, false);
  assert.ok(card.includes(title));
  assert.doesNotMatch(card, /meter|ncSearch|ncBeta/);
  assert.match(newcomerCard(recent, state, false), /ncSearch/);
  assert.doesNotMatch(newcomerCard(recent, state, false), /meter/);
}
assert.match(newcomerCard(empty, "off", false), /id="ncRecord"/);
assert.match(newcomerCard(empty, "enabled", false), /ncWaiting/);
assert.doesNotMatch(newcomerCard(empty, "enabled", false), /meter|ncSearch/);
assert.match(newcomerCard(recent, "enabled", false), /width:30%/);
assert.match(newcomerCard({...recent,active_s:599}, "enabled", false), /width:99%/);
""")


def test_gift_examples_prefill_without_sending_or_overwriting(gift_js):
    run_gift(gift_js + """
const localPrice=(en,cn)=>cn;
let mode;
const setMode=m=>{mode=m}, paintQx=()=>{};
""", """
const lesson=giftLesson({topic:"homework",term:"作业"});
assert.equal(lesson.ask,"刚才的作业要做什么？");
assert.equal(giftLesson().search,"");
elements.q={value:"",focus(){}};
tryGiftExample({mode:"ask",text:lesson.ask});
assert.equal(mode,"ask");
assert.equal(elements.q.value,lesson.ask);
tryGiftExample({mode:"search",text:lesson.search});
assert.equal(elements.q.value,lesson.ask);
elements.q.value="";
tryGiftExample({mode:"search",text:lesson.search});
assert.equal(elements.q.value,"作业");
assert.equal(mode,"search");
assert.equal(calls.length,0);
""")


def test_boot_ask_limits(gift_js):
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    js = html[html.index("const BOOT_FIRST ="):html.index('// turning "Start with Windows" off')]
    run_gift(js + """
const assert=require("node:assert/strict");
let now=1700000000000;
Date.now=()=>now;
const guideState={firstAt:now}, muted={}, welcoming=false;
const elements={modal:{classList:{contains:()=>false,add(){},remove(){}}},modalBody:{},bootNo:{},bootYes:{}};
const $=id=>elements[id],t=k=>k,noticeIcon=t,reserveGuide=async()=>true,saveGuides=async()=>{};
let saved="",shows=0,auto=false;
const promptNotice=()=>{shows++};
const api=async(path,body)=>{
  if(path==="/api/system")return {can_autostart:true,autostart:auto};
  if(body) saved=body.value;
  return {value:path.endsWith("mute_boot")?"":saved};
};
""", """
now+=86400000-1;
await bootAsk();
assert.equal(shows,0);
now++;
for(let i=1;i<=10;i++){
  await bootAsk();
  assert.equal(shows,i);
  now+=604800000-1;
  await bootAsk();
  assert.equal(shows,i);
  now++;
}
auto=true;
await bootAsk();
auto=false;
await bootAsk();
assert.equal(shows,10);
saved="off";
await bootAsk();
assert.equal(shows,10);
""")


def test_placeholder_cache_and_expiry(gift_js):
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    js = html[html.index("let phI ="):html.index("window.addEventListener(\"focus\", () => syncHints")]
    run_gift(js + """
const assert = require("node:assert/strict");
const LANG="en", settings={ai_enabled:true}, $=()=>({value:""}), paintPh=()=>{};
const calls=[], t=(key,value)=>value||["generic"];
let now=1700000000000;
Date.now=()=>now;
document.hasFocus=()=>true;
const me={user:"A", signed_in:true, plan:"welcome", welcome:{gift_until:now/1000+1800}};
const api=async (url,body)=>{
  calls.push(body);
  return {pairs:[["math","Which topic?"],["essay","What did I write?"]]};
};
""", """
syncHints();
await Promise.resolve();
assert.equal(calls.length,1);
assert.equal(calls[0].refresh,true);
assert.equal(phText("ask",0),"Which topic?");
assert.equal(phText("search",1),"essay");
now+=1800000;
syncHints();
assert.equal(calls.length,1);
assert.equal(phText("search",0),"math");
assert.equal(phText("ask",2),"generic");
me.user="B";
assert.equal(phText("search",0),"generic");
syncHints();
clearHints();
await Promise.resolve();
assert.equal(calls[1].refresh,false);
assert.equal(phText("search",0),"generic");
""")
