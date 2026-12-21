"""Run the shipped receipt and payment poller against a local account and fake DOM."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.fixture(scope="module")
def receipts():
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    html = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    start = html.index("async function openCheckout(")
    return (html[html.index("function packReviewText()"):html.index("function wirePacks()")]
            + html[html.index("const paidPlan ="):html.index("const PRO = `<i class=")]
            + html[html.index("const balanceLabel ="):html.index("const nextName =")]
            + html[html.index("const payRef ="):html.index("function promoText(")]
            + html[html.index("const hasAccountPromo ="):html.index("\n", html.index("const hasAccountPromo ="))]
            + html[start:html.index('window.addEventListener("focus"', start)] + r"""
const assert = require("node:assert/strict");
const free={user:"tester",signed_in:true,why:"free",plan:"free",credits:0};
const pro={...free,plan:"pro",why:"paid"}, max={...pro,plan:"max"};
let billing={checkout:"test",credits:[{url:"test"}]}; const billingOwner=()=>me.user, billingPending=()=>false;
let me=free, account, locked=false, reduce=false, receipt, observer, creates=0;
let billingSeq=0, billingIssue=null, billingAction=null, annualPlans=false;
const page="today", still=()=>reduce, esc=String, t=(...args)=>args.join(" "), localPrice=s=>s, faceBrain=()=>"";
let opened;
const openExternal=url=>{opened=url;}, toast=()=>{}, $=id=>id==="billingFlash"?null:({classList:{remove(){}}});
let liveBilling;
const api=async path=>{if(path==="/api/billing")return liveBilling || billing;assert.equal(path,"/api/me?fresh=1"); return account;};
const changedBilling=(a,b)=>a.plan!==b.plan, updateSubscriber=m=>{me=m;syncPurchase?.();};
const setInterval=()=>1, clearInterval=()=>{}, setTimeout=()=>assert.fail("Receipt must not auto-dismiss");
class MutationObserver {
  constructor(fn){this.fn=fn}
  observe(){observer=this.fn}
  disconnect(){observer=null}
}
const document={hidden:false,body:{matches:()=>locked,appendChild(box){creates++;receipt=box;}},
  createElement(type){ return {type, style:{}, button:{}, bits:[], setAttribute(){},
    querySelector(selector){assert.equal(selector,"button");return this.button;},
    appendChild(bit){this.bits.push(bit);}, showModal(){this.open=true;}, close(){this.open=false;},
    remove(){receipt=null;} }; }
};
""")


def run(js, steps):
    subprocess.run(["node"], text=True, encoding="utf8", check=True, timeout=10,
                   input=js+"\nprocess.exitCode=1;(async()=>{\n"+steps+"\nprocess.exitCode=0;})();")


def test_receipt_survives_late_return_then_waits_for_acknowledgement(receipts):
    run(receipts, """
payWaitStart("pro");
payWait.at-=21*60e3;
account=pro;
document.hidden=true;
await payCheck();
document.hidden=false;
await Promise.all([payCheck(),payCheck()]);
assert.equal(creates,1);
assert.equal(payWait,null);
assert.ok(receipt.open && receipt.bits.length>0);
assert.match(receipt.innerHTML,/payDone Pro/);
receipt.onpointerdown({target:receipt.button});
receipt.onclick({target:receipt});
assert.ok(receipt.open);
locked=true; observer(); assert.ok(!receipt.open);
locked=false; observer(); assert.ok(receipt.open);
receipt.button.onclick();
assert.ok(!receipt && !observer);
await payCheck(); assert.equal(creates,1);
payWaitStart("upgrade");
account=max;
await payCheck();
assert.match(receipt.innerHTML,/payDone Max/);
receipt.onpointerdown({target:receipt});
receipt.onclick({target:receipt});
assert.ok(!receipt && !observer);
""")


def test_paid_annual_upgrade_shows_its_receipt_and_where_to_find_it(receipts):
    run(receipts, """
const last={at:1700000000,cycle:"month",unused_months:11,pro_credit:16489,amount_due:0,remaining_credit:6489};
for (const stale of [false,true]) {
  me={...pro,billing_cycle:"year",last_upgrade:stale ? last : null};
  account={...max,billing_cycle:"month",last_upgrade:last};
  payWaitStart("upgrade");
  await payCheck();
  assert.ok(receipt.open);
  for (const text of ["164.89","0.00","64.89","Billing credit & details"])
    assert.equal(receipt.innerHTML.includes(text),!stale);
  receipt.button.onclick();
}
""")


def test_pack_uses_fresh_balance_and_receipt_is_account_bound(receipts):
    run(receipts, """
me=pro;
account={...pro,credits:13000};
await openCheckout("pack:0");
await payCheck();
assert.equal(creates,0);
reduce=true;
account={...pro,credits:16000};
await payCheck();
assert.ok(receipt.open && receipt.bits.length===0);
assert.match(receipt.innerHTML,/payPoints/);
assert.ok(receipt.innerHTML.includes("+"+(3000).toLocaleString()));
updateSubscriber({...free,user:"second"});
assert.ok(!receipt && !observer);
""")


def test_subscription_promo_does_not_follow_the_buyer_to_credit_packs(receipts):
    run(receipts, """
me=account={...free,user:"tester+alias@example.invalid"};
promo={code:"TEST20",owner:me.user};
await openCheckout("pro");
assert.match(opened,/prefilled_promo_code=TEST20/);
me=account={...pro,user:me.user};
opened=null;
await openCheckout("pack:0");
assert.match(opened,/prefilled_email=tester%2Balias%40example.invalid/);
assert.ok(!opened.includes("prefilled_promo_code"));
""")


def test_unconfirmed_refunded_or_unrelated_changes_never_celebrate(receipts):
    run(receipts, """
for (const change of [{payment_pending:true},{payment_failed:true},{dup_refund_pending:true},
                       {dup_refund:123},{why:"comped"},{user:"elsewhere"},{preview:"max"}]) {
  me=pro;
  payWaitStart("upgrade");
  account={...max,...change};
  await payCheck();
  assert.equal(creates,0);
}
""")


def test_pending_authentication_keeps_polling_until_paid(receipts):
    run(receipts, """
me=pro;
payWaitStart("upgrade");
account={...pro,payment_pending:true,payment_failed:true,pending_to:"max"};
await payCheck();
assert.equal(creates,0);
assert.ok(payWait, "Authentication is still pending");
account=max;
await Promise.all([payCheck(),payCheck()]);
assert.equal(payWait,null);
assert.ok(receipt.open && receipt.bits.length>0);
assert.match(receipt.innerHTML,/payDone Max/);
assert.equal(creates,1);
""")


def test_idle_mascot_respects_gift_and_receipt(receipts):
    app = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    run(receipts, app[app.index("function guideBusy()"):app.index("const learnedTools=")]
        + app[app.index("function rareQuiet("):app.index("\n}", app.index("function rareQuiet("))+2]
        + """
const bootBusy=()=>false, lastTyping=0, lastInteraction=-20000, hoop=false, petHover=false;
const pet={getBoundingClientRect:()=>({width:120})};
let giftClaim=null, claimRunning=false;
document.hasFocus=()=>true;
document.querySelector=s=>receipt && s.includes("#purchaseSuccess") ? receipt : null;
assert.ok(rareQuiet(pet));
giftClaim={};
assert.ok(!rareQuiet(pet));
giftClaim=null;
showPurchase(max,pro);
assert.ok(!rareQuiet(pet));
receipt.button.onclick();
assert.ok(rareQuiet(pet));
""")


def test_fresh_review_blocks_stale_pack_link_only(receipts):
    run(receipts, """
let notice;
globalThis.alertBox = text => {notice=text};
me=pro;
account={...pro,pack_review:true,credits:3000};
await openCheckout("pack:0");
assert.equal(opened,undefined);
assert.equal(payWait,null);
assert.match(notice,/support@mydeskmemory.com/);
assert.doesNotMatch(packsHtml(),/data-pack/);
assert.equal(me.credits,3000);
me=account=pro;
assert.match(packsHtml(),/data-pack/);
await openCheckout("pack:0");
assert.ok(opened);
""")


def test_source_live_billing_requires_explicit_confirmation(receipts):
    run(receipts, """
globalThis.document = document;
document.head = {hasAttribute: name=>name==="data-source-run"};
let mode = "", warnings = 0;
document.documentElement = {matches: selector=>!!mode && selector.includes("["+mode+"]")};
globalThis.confirmBox = async (title, body, label, options)=>{
  warnings++;
  assert.match(body,/tray --beta/);
  assert.equal(options.cancel,"back");
  return false;
};
me=account=pro;
await openCheckout("pack:0");
assert.equal(warnings,1);
assert.equal(opened,undefined);
assert.equal(payWait,null);
for (mode of ["data-beta-window","data-beta-tray"]) {
  await openCheckout("pack:0");
  assert.ok(opened);
  payWaitStop();
  opened=null;
}
assert.equal(warnings,1);
mode="";
document.head.hasAttribute=()=>false;
assert.equal(sourceBillingWarning(),false);
""")


def test_disputed_subscription_cannot_checkout_again_from_stale_free_page(receipts):
    run(receipts, """
let shown=0;
billing.max_checkout="test";
globalThis.openSettings=section=>{assert.equal(section,"sub");shown++};
me=free;
account={...free,why:"dispute",intro_eligible:false};
for (const kind of ["max","pro"]) {
  me=free;
  await openCheckout(kind);
  assert.equal(opened,undefined);
  assert.equal(payWait,null);
}
assert.equal(shown,2);
""")

def test_maintenance_blocks_cached_payment_link(receipts):
    run(receipts, """
let shown;
globalThis.showMaintenance=text=>{shown=text;};
liveBilling={maintenance:{detail:"Expected back in about 5 min."}};
await openCheckout("pro");
assert.equal(shown, liveBilling.maintenance.detail);
assert.equal(opened,undefined);
""")
