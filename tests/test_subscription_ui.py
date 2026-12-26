"""Exercise the shipped subscription JS with a fake desktop API. Never contact a billing provider."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def js():
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    root = Path(__file__).parents[1]
    app = (root / "deskmemory/web/index.html").read_text(encoding="utf8")

    def part(a, b):
        start = app.index(a)
        return app[start:app.index(b, start)]

    return "\n".join([
        (root / "site/plans.js").read_text(encoding="utf8"),
        part("const I18N =", "// a change that didn't go through"),
        part("const freePlan =", "// 12-09: signed out"),
        part("const LOCALE =", "let usageHidden"),
        part("function usageDate(", "function usagePacks("),
        part("// ---- automatic reload of Credits", "// 12-11: every Upgrade and points button"),
        part("let payWait =", 'window.addEventListener("focus"'),
        part("const isPrice = ", "function openExternal("),
        part("const diaryEnded =", "function wireSub()"),
        part("let diaryWarned =", "function refreshPaused("),
        r"""
const assert = require('node:assert/strict');
const base = {signed_in:true,user:'demo',ai:true,plan:'pro',why:'paid',credits:3000,
  points_used:0,points_limit:9000,billing_cycle:'month',billing_until:172800,plan_until:259200};
let me={...base}, api, approve=true, openingCheckout=false;
let billing={};
const calls=[], confirmations=[], opened=[], notices=[], purchases=[], TG='<track>';
const fmt = ts => new Date(ts*1000).toISOString().slice(0,10), esc = String;
const planText = m => m.plan, faceBrain = () => '', packsHtml = () => '<packs>';
const giftPending = () => false, giftGuest = () => false, giftText = t, promo = null;
let page = 'today';
const elements = {}, SITE = 'https://example.invalid', $ = id => elements[id] || null;
const setInterval=()=>1, clearInterval=()=>{}, setTimeout=()=>{}, renderAccount=()=>{}, fillModels=()=>{};
const confirmBox=(...args)=>{ confirmations.push(args);return approve; };
const openExternal=url=>opened.push(url), toast=text=>notices.push(text), showPurchase=m=>purchases.push(m.plan);
const same = (a,b) => JSON.stringify(a)===JSON.stringify(b);
const post = (...answers) => { api=async(path,data)=>{calls.push({path,data});return answers.shift();}; };
const run = (to, resume=false) => changeBilling({isConnected:true},mine=>switchPlan(mine,to,resume));
const quote = {preview:true,to:'max_year',amount_due:105967,currency:'usd',confirmation:'test-quote',billing_until:31536000};
""",
    ])


# A server that sells Max in every size, a member of one, and the Max card with a size chosen on it
SIZES = r"""
billing.max_sizes=DeskPlans.sizes.map(s=>({...s,checkout:'https://example.invalid/'+s.id,checkout_year:'https://example.invalid/y'+s.id}));
const at=(size,more)=>({...base,plan:'max',max_size:size,...more});
const card=size=>{ maxPick=size; return planCards().split('<article class="plan max')[1].split('</article>')[0]; };
"""


def check(js, test):
    subprocess.run(["node"], text=True, input=js+"\n(async()=>{\n"+test+"\n})().catch(e=>{console.error(e);process.exitCode=1});",
                   encoding="utf8", check=True, timeout=10)


def test_website_pro_intro_shows_the_regular_monthly_price(js):
    check(js, r"""
for (const [lang, label] of [["en", "Regular price"], ["zhs", "原价"], ["zht", "原價"]]) {
  const monthly = DeskPlans.html(lang, false);
  assert.equal(monthly.match(/class="dp-was"/g)?.length, 1);
  assert.ok(monthly.includes(`<strong>$8.99</strong><s class="dp-was" aria-label="${label} $20">$20</s>`));
  const annual = DeskPlans.html(lang, true);
  assert.doesNotMatch(annual, /dp-was/);
  assert.equal(annual.match(/class="dp-monthly"/g)?.length, 2);
  assert.doesNotMatch(DeskPlans.html(lang, false, {intro:true, actions:{}}), /dp-was/);
}
""")


def test_free_iphone_transfers_match_on_desktop_and_website(js):
    check(js, r"""
me = {signed_in:true, plan:'free', why:'free', ai:false, credits:0};
for (const [webLang, appLang, benefit, included] of [
  ["en", "en", /Clipboard history.*one-click screenshots.*ultra-fast file transfers.*iPhone/i, "Included"],
  ["zhs", "zh-Hans", /剪贴板历史.*一键截图.*超快速文件传输.*iPhone/, "包含"],
  ["zht", "zh-Hant", /剪貼簿記錄.*一鍵截圖.*超快速檔案傳輸.*iPhone/, "包含"],
]) {
  LANG = appLang;
  for (const yearly of [true, false]) {
    annualPlans = yearly;
    const web = DeskPlans.html(webLang, yearly), app = planCards();
    const freeList = html => html.split("</article>")[0].match(/<ul class="dp-list">([\s\S]+?)<\/ul>/)[1];
    assert.equal(freeList(app), freeList(web));
    const items = [...freeList(app).matchAll(/<li>(.*?)<\/li>/g)].map(m => m[1]);
    assert.match(items[1], /^<b>[^<]+<\/b>$/);
    assert.match(items[2], /at a glance|一目了然|一目瞭然/);
    assert.match(items[3], /Try automatic progress checks with AI|体验 AI 自动检查进度|體驗 AI 自動檢查進度/);
    assert.match(items.at(-1), /<b>(encrypted|加密)<\/b>/);
    assert.ok(freeList(app).split("</li>").some(item => benefit.test(item)));
    for (const html of [web, app]) {
      const row = html.match(/<tr><td>[^<]*iPhone[^<]*<\/td>(.*?)<\/tr>/);
      assert.equal(row?.[1], `<td>${included}</td>`.repeat(3), "All three tiers include transfers");
    }
  }
}
""")


def test_gift_ticket_only_on_public_free_card(js):
    check(js, r"""
for (const lang of ["en", "zhs", "zht"]) {
  for (const yearly of [true, false]) {
    const web = DeskPlans.html(lang, yearly);
    assert.equal(web.match(/class="dp-ticket"/g)?.length, 1);
    const free = web.split("</article>")[0];
    assert.match(free, /class="dp-ticket"[\s\S]*1,000[\s\S]*30[\s\S]*class="dp-tstamp"/);
    assert.doesNotMatch(DeskPlans.html(lang, yearly, {actions:{}}), /dp-ticket/);
  }
}
""")


def test_pending_max_card_only_resumes_the_existing_cycle(js):
    check(js, r"""
for (const yearly of [false, true]) {
  me = {...base,payment_pending:true,pending_to:yearly ? "max_year" : "max"};
  annualPlans = yearly;
  assert.match(planCards(), /id="subMaxContinue">Continue payment/);
  assert.doesNotMatch(planCards(), /Explore Max|subMaxPortal/);
  annualPlans = !yearly;
  assert.match(planCards(), yearly ? /View yearly payment/ : /View monthly payment/);
  assert.doesNotMatch(planCards(), /subMaxContinue|subMaxPortal/);
}
me = {...base,payment_pending:true};
assert.match(planCards(), /id="subMaxCheck"/);
me = {...base};
assert.match(planCards(), /id="subMaxPortal"/);
""")


def test_pro_costs_what_the_server_sells_it_for_and_a_member_from_before_keeps_the_price(js):
    check(js, r"""
const row={id:'pro20',month:'$20',year:'$204',each:'$17',intro:true};
const card=year=>{ annualPlans=year; return planCards().split('<article class="plan pro')[1].split('</article>')[0]; };
const price=year=>card(year).match(/<strong>([^<]+)<\/strong>/)[1];
const buyer={...base,plan:'free',why:'free',intro_eligible:false};
const now=['$20','$17','$204'], before=['$16.99','$14.99','$179.88'];
// no answer yet, a server with the price now, two that still sell at the one from before, and a row the page can't show
for (const [server,[month,each,year]] of [[{},now], [{price:'$16.99/month',pro:row},now], [{price:'$16.99/month',pro:null},before],
    [{price:'$16.99/month'},before], [{price:'',pro:{...row,each:'<b>'}},before]]) {
  for (const key in billing) delete billing[key];
  Object.assign(billing,server);
  me=buyer;
  assert.deepEqual([price(false),price(true)],[month,each]);
  assert.ok(planCards().includes(`${each}/month (${year==='$204' ? 15 : 11}% off), billed at ${year} once a year`));
  me={...buyer,intro_eligible:true};
  assert.equal(price(false),'$8.99');
  assert.ok(card(false).includes(`Renews at ${month}/month`) && introNote().includes(`then ${month}/month`));
}
Object.assign(billing,{price:'$16.99/month',pro:row});
for (const [product,[month,each,year]] of [['pro',before],['pro_year',before],['pro20',now],['pro20_year',now],[undefined,now]]) {
  me={...base,product};
  assert.deepEqual([price(false),price(true)],[month,each]);
}
// back from Max it is the price now, also for someone who paid the one from before
me={...base,plan:'max',product:'max'};
assert.match(renewalTerms(planOf('pro20')),/\$20 per month/);
post({scheduled:true,next_plan:{at:172800,plan:'pro',cycle:'year'}});
await run('pro20_year');
assert.deepEqual(calls.at(-1).data,{to:'pro20_year',from_plan:'max'});
assert.match(confirmations.at(-1)[1],/\$204 per year/);
assert.equal(me.next_plan.plan,'pro');
""")


def test_a_yearly_plan_shows_a_month_of_it_what_that_saves_and_what_is_paid_at_once(js):
    check(js, SIZES + r"""
me={...base,plan:'free',why:'free'};
const said={en:[n=>`${n}% off`,'Up to 15% off',y=>`Billed at ${y} once a year.`],
  'zh-Hans':[n=>`省 ${n}%`,'最多省 15%',y=>`每年 ${y} 一次付清，`],'zh-Hant':[n=>`省 ${n}%`,'最多省 15%',y=>`每年 ${y} 一次付清，`]};
const off=html=>[...html.matchAll(/<small class="dp-off">(.*?)<\/small>/g)].map(m=>m[1]);
for (LANG of ['en','zh-Hans','zh-Hant']) for (const s of DeskPlans.sizes) {
  const [less,most,once]=said[LANG];
  for (const app of [true,false]) for (const yearly of [true,false]) {
    annualPlans=yearly; maxPick=s.id;
    const html=app ? planCards() : DeskPlans.html(LANG,yearly,null,s.id);
    assert.deepEqual(off(html),yearly ? [most,less(15),less(11)] : [most]);
    const [,pro,max]=html.split('</article>');
    for (const [card,{month,each,year}] of [[pro,DeskPlans.pro],[max,s]]) {
      const price=card.match(/<div class="pprice">.*?<\/div>/)[0], note=card.match(/<p class="dp-note[^>]*>(.*?)<\/p>/)[1];
      assert.equal(price.includes(`<strong>${each}</strong>`),yearly);
      assert.equal(price.includes(`>${month}</s>`),yearly || card === pro && !app);     // the website's first month
      assert.equal(note.includes(once(year)),yearly);
    }
  }
}
// a member who keeps Pro's price from before saves a little less, and nothing is promised when a year saves nothing
LANG='en'; annualPlans=true; maxPick=0;
billing.price='$16.99/month';
me={...base,product:'pro'};
assert.deepEqual(off(planCards()),['11% off','11% off','11% off']);
assert.ok(planCards().includes('Billed at $179.88 once a year.'));
const same={id:'pro20',month:'$20',year:'$240',each:'$20'};
assert.deepEqual(off(DeskPlans.html('en',true,{pro:same,sizes:[{...DeskPlans.sizes[0],year:'$1,200',each:'$100'}],actions:{}})),[]);
""")


def test_max_card_offers_the_sizes_the_server_sells(js):
    check(js, SIZES + r"""
me={...base,plan:'free',why:'free'};
const button={en:s=>`Upgrade to Max ${s.times}×`,'zh-Hans':s=>`升级到 Max ${s.times} 倍`,'zh-Hant':s=>`升級到 Max ${s.times} 倍`};
for (LANG of ['en','zh-Hans','zh-Hant']) for (annualPlans of [false,true]) for (const s of DeskPlans.sizes) {
  const html=card(s.id);
  assert.match(html,new RegExp(`data-size="${s.id}"\\s+aria-pressed="true"`));
  assert.equal(html.match(/aria-pressed="true"/g).length,1);
  assert.ok(html.includes(`<strong>${annualPlans ? s.each : s.month}</strong>`));
  assert.ok(html.includes(`id="subMax">${button[LANG](s)}</button>`),html);
  assert.ok(html.includes(LANG==='en' ? `${s.times}× the Credits of Pro` : `Pro 的 ${s.times} 倍`));
  assert.ok(html.includes(LANG==='en' ? `${s.updates} AI updates a day` : `最多 ${s.updates} 次`));
}
LANG='en'; annualPlans=false;
// a server with one size, one from before the sizes, and rows the page can't show
const good=billing.max_sizes;
for (billing.max_sizes of [[good[0]],[],undefined,[{...good[0],times:'7'}],[{...good[0],month:'<b>'}]]) {
  const html=card(500);
  assert.doesNotMatch(html,/data-size/);
  assert.ok(html.includes('<strong>$100</strong>') && html.includes('id="subMax">Upgrade to Max</button>'),html);
}
""")


def test_max_member_moves_up_right_away_and_down_at_the_end_of_the_period(js):
    check(js, SIZES + r"""
me=at(200);
assert.match(card(0),/aria-pressed="true">10×/);
assert.match(card(200),/dp-current/);
assert.doesNotMatch(card(200),/subToSize|subToYear/);
assert.match(card(500),/id="subToSize">Upgrade to Max 25×<[\s\S]*Review your Max 10× credit and the amount due/);
assert.match(card(100),/id="subToSize">Switch to Max 5× monthly<[\s\S]*keep Max 10× until the end of this billing period, then move to Max 5×/);
assert.match(planCards(),/id="subToPro">[\s\S]*then move to Pro/);
annualPlans=true;
assert.match(card(200),/subToYear/);
for (const other of [100,500]) assert.doesNotMatch(card(other),/subToYear|dp-current/);
annualPlans=false;
// scheduled: that one is marked, and a bigger one asks to cancel it first
me=at(200,{next_plan:{at:172800,plan:'max',size:100,cycle:'month'}});
assert.match(billingStatus(),/switch to Max 5× · Monthly on 1970-01-03/);
assert.match(billingStatus(),/id="subKeepMax">Keep Max 10×</);
assert.match(card(100),/disabled>Scheduled</);
assert.match(card(500),/disabled>Upgrade to Max 25×<[\s\S]*“Keep Max 10×” above first/);
assert.doesNotMatch(card(500),/subToSize/);
LANG='zh-Hans';
assert.ok(card(500).includes('请先点上方的「保留 Max 10 倍」'));
LANG='zh-Hant';
assert.ok(card(500).includes('請先點上方的「保留 Max 10 倍」'));
""")


def test_size_changes_name_both_plans_and_only_accept_their_own_answer(js):
    check(js, SIZES + r"""
me=at(200);
post({...quote,to:'max500',amount_due:30000},{upgraded:true});
await run('max500');
assert.deepEqual(calls.map(c=>c.data),[{to:'max500',from_plan:'max200'},
  {to:'max500',confirmation:quote.confirmation,from_plan:'max200'}]);
assert.equal(confirmations[0][0],'Upgrade to Max 25× · Monthly');
for (const text of ['unused Max 10× time','US$300.00','Max 25× activates','$500 per month'])
  assert.ok(confirmations[0][1].includes(text),text);
post(at(500));
await payCheck();
assert.equal(me.max_size,500);
assert.deepEqual(purchases,['max']);
// a quote for another size is never confirmed
me=at(100);
post({...quote,to:'max500'});
await run('max200');
assert.equal(confirmations.length,1);
assert.deepEqual(calls.at(-1).data,{to:'max200',from_plan:'max'});
// down: no charge now, and an answer about another size isn't taken as done
me=at(500);
const next={at:172800,plan:'max',size:200,cycle:'year'};
post({scheduled:true,next_plan:{...next,size:100}});
await run('max200_year');
assert.ok(!me.next_plan);
post({scheduled:true,next_plan:next});
await run('max200_year');
assert.deepEqual(calls.at(-1).data,{to:'max200_year',from_plan:'max500'});
assert.deepEqual(me.next_plan,next);
assert.match(confirmations.at(-1)[1],/Max 10× would start on 1970-01-03/);
assert.match(confirmations.at(-1)[1],/\$2,136 per year/);
post({scheduled:false});
await run('max500');
assert.equal(me.next_plan,null);
assert.match(notices.at(-1),/switch to Max 10× is canceled. You're staying on Max 25×/);
""")


def test_switch_quote_and_paid_activation(js):
    check(js, r"""
approve=false;
post(quote);
await run('max_year');
assert.equal(calls.length,1);
assert.match(confirmations[0][1],/US\$1,059\.67/);
assert.match(confirmations[0][1],/1,068/);
assert.match(confirmations[0][1],/1971-01-01/);
approve=true;
post({...quote,currency:'eur'});
await run('max_year');
assert.equal(calls.length,2);
assert.equal(confirmations.length,1);
post(quote,{pending:true,url:'https://invoice.stripe.com/example'});
await run('max_year');
assert.deepEqual(calls.at(-1).data,{to:'max_year',confirmation:quote.confirmation,from_plan:'pro'});
assert.equal(me.plan,'pro');
assert.match(billingStatus(),/subContinue/);
assert.doesNotMatch(planCards(),/id="subMaxPortal"/);
assert.equal(opened.length,1);
post({...base,payment_failed:true,payment_pending:true,pending_to:'max_year'});
await payCheck();
assert.equal(me.plan,'pro');
assert.deepEqual(purchases,[]);
assert.doesNotMatch(billingStatus(),/Payment failed/);
assert.match(billingStatus(),/Waiting for payment confirmation/);
assert.ok(payWait);
post({upgraded:true},{...base,plan:'max',billing_cycle:'year'});
await run('max_year',true);
assert.equal(me.plan,'pro');
await payCheck();
assert.equal(me.plan,'max');
assert.deepEqual(purchases,['max']);
""")


def test_schedule_change_cancel_and_stale_status(js):
    check(js, r"""
me={...base,plan:'max',billing_cycle:'year'};
const next={at:172800,plan:'pro',cycle:'month'};
assert.match(subscriptionHtml(),/1970-01-03/);
assert.doesNotMatch(subscriptionHtml(),/1970-01-04/);
let resolve;
api=async()=>new Promise(r=>{resolve=r});
const previous = {...me}, read=refreshSubscription();
post({scheduled:true,next_plan:next});
await run('pro');
assert.deepEqual(me.next_plan,next);
resolve(previous);
await read;
for (LANG of ['en','zh-Hans','zh-Hant']) {
  assert.match(billingStatus(),/1970-01-03/);
  assert.match(billingStatus(),/subKeepMax/);
  assert.doesNotMatch(planCards(),/subToYear/);
}
post({error:'failed',url:'https://example.invalid'});
await run('max_year');
assert.deepEqual(me.next_plan,next);
assert.deepEqual(opened,[]);
post({scheduled:false});
await run('max_year');
assert.equal(me.next_plan,null);
post({...me,next_plan:next,dup_refund_pending:true});
await refreshSubscription();
assert.deepEqual(me.next_plan,next);
assert.match(billingStatus(),/subKeepMax/);
""")


def test_purchased_credits_are_available_after_gift(js):
    check(js, r"""
me={...base,plan:'welcome',why:'welcome',per:'gift',points_limit:1000,points_used:1000};
assert.equal(usageState().left,3000);
assert.equal(usageState().planLeft,0);
assert.equal(usageDate(usageState()),'');
assert.equal(canTopUp(usageState()),false);
assert.doesNotMatch(creditsCard(),/<packs>/);
me={...me,plan:'free',why:'credits',per:'credits',points_limit:0,points_used:0};
assert.equal(freePlan(),false);
assert.equal(needsDiaryPlan(),true);
assert.equal(usageState().left,3000);
assert.equal(tagOf(me),FREE);
assert.doesNotMatch(creditsCard(),/<packs>/);
me={...base};
assert.match(creditsCard(),/<packs>/);
""")


def test_switch_is_single_flight_and_does_not_cross_accounts(js):
    check(js, r"""
let respond;
api=async(path,data)=>new Promise(resolve=>{calls.push({path,data}); respond=resolve;});
const first=run('max_year');
await run('max_year');
assert.equal(calls.length,1);
me={...me,user:'someone-else'};
respond(quote);
await first;
assert.equal(confirmations.length,0);
assert.equal(calls.length,1);
assert.deepEqual(opened,[]);
me={...base,cancels:true};
assert.match(subscriptionHtml(),/1970-01-03/);
assert.doesNotMatch(planCards(),/id="subMaxPortal"/);
me={...base,dup_refund_pending:true};
assert.match(billingStatus(),/refund is not confirmed/);
""")


def test_monthly_upgrade_shows_the_term_and_accepts_a_zero_balance(js):
    check(js, r"""
post({...quote,to:'max',amount_due:0},{pending:true});
await run('max');
assert.match(confirmations[0][1],/full month/);
assert.match(confirmations[0][1],/US\$0\.00/);
assert.match(confirmations[0][1],/\$100 per month/);
assert.equal(me.plan,'pro');
assert.match(billingStatus(),/subContinue/);
assert.deepEqual(opened,[]);
""")


def test_yearly_pro_upgrade_shows_whole_months_and_remaining_invoice_credit(js):
    check(js, r"""
me={...base,billing_cycle:'year'};
approve=false;
const annual={...quote,to:'max',amount_due:0,unused_months:11,pro_credit:16489,remaining_credit:6489};
for (const [lang,rule,carry,card] of [
  ['en', /already started/, /automatically apply to future invoices/, /refunded to your card/],
  ['zh-Hans', /已开始/, /自动抵扣后续账单/, /不会退回原支付卡/],
  ['zh-Hant', /已開始/, /自動折抵後續帳單/, /不會退回原付款卡/],
]) {
  LANG=lang;
  post(annual);
  await run('max');
  const [,body,button]=confirmations.at(-1);
  for (const expected of [rule,carry,card,/11/,/US\$164\.89/,/US\$64\.89/,/US\$0\.00/,/\$100/,/1971-01-01/]) {
    assert.match(body,expected);
  }
  assert.match(button,/US\$0\.00/);
  assert.doesNotMatch(planCards(),/unused Pro time|Pro 剩余时间|Pro 剩餘時間/);
}
assert.equal(calls.length,3);
assert.ok(calls.every(c=>!c.data.confirmation));
LANG='en';
// Discounted Pro and an existing invoice credit. The UI must display the server's figures.
post({...annual,pro_credit:13191,remaining_credit:4191});
await run('max');
assert.match(confirmations.at(-1)[1],/US\$131\.91/);
assert.match(confirmations.at(-1)[1],/US\$41\.91/);
post({...annual,to:'max_year',amount_due:105301,unused_months:1,pro_credit:1499,remaining_credit:0});
await run('max_year');
const [,body,button]=confirmations.at(-1);
assert.match(body,/1 full month of Pro/);
assert.match(body,/US\$14\.99/);
assert.match(body,/full year/);
assert.match(body,/\$1,068 per year/);
assert.match(button,/US\$1,053\.01/);
assert.doesNotMatch(body,/remaining|refunded/);
post({...annual,amount_due:10000,unused_months:0,pro_credit:0,remaining_credit:0});
await run('max');
assert.match(confirmations.at(-1)[1],/0 full months of Pro.*US\$0\.00/);
assert.match(confirmations.at(-1)[2],/US\$100\.00/);
""")


def test_receipt_separates_list_price_difference_from_credit_and_carry(js):
    check(js, r"""
approve=false;
const annual={...quote,unused_months:11,pro_credit:16489,remaining_credit:6489};
const card=()=>confirmations.at(-1)[3].planCard;
post({...quote,to:"max",amount_due:9101});
await run("max");
assert.match(card(),/US\$8\.99 below list price/);
assert.match(card(),/US\$91\.01/);
assert.doesNotMatch(card(),/Balance after upgrade/);
me={...base,billing_cycle:"year"};
post({...annual,to:"max",amount_due:0});
await run("max");
assert.match(card(),/US\$100\.00 below list price/);
assert.match(card(),/US\$164\.89/);
assert.match(card(),/US\$64\.89/);
assert.match(card(),/US\$0\.00/);
assert.doesNotMatch(card(),/164\.89 below/);
post({...annual,amount_due:90311,remaining_credit:0});
await run("max_year");
assert.match(card(),/US\$164\.89 below list price/);
assert.match(card(),/US\$903\.11/);
me={...base,plan:"max"};
await run("pro");
assert.match(card(),/US\$0\.00/);
assert.match(card(),/1970-01-03/);
assert.doesNotMatch(card(),/below list price/);
""")


def test_annual_pro_never_accepts_a_legacy_quote_even_when_nothing_is_due(js):
    check(js, r"""
me={...base,billing_cycle:'year'};
for (const legacy of [quote, {...quote,to:'max',amount_due:0}]) {
  post(legacy);
  await run(legacy.to);
  assert.match(billingStatus(),/yearly Pro credit and remaining balance.*No payment was submitted/);
}
assert.equal(confirmations.length,0);
assert.equal(calls.length,2);
assert.ok(calls.every(c=>!c.data.confirmation));
assert.deepEqual(opened,[]);
assert.equal(me.plan,'pro');
""")


def test_invalid_annual_credit_breakdown_never_confirms(js):
    check(js, r"""
me={...base,billing_cycle:'year'};
const annual={...quote,to:'max',amount_due:0,unused_months:11,pro_credit:16489,remaining_credit:6489};
for (const change of [{unused_months:12},{unused_months:-1},{pro_credit:5.1},
                      {remaining_credit:-1},{remaining_credit:'0'},{pro_credit:undefined}]) {
  post({...annual,...change});
  await run('max');
}
assert.equal(confirmations.length,0);
assert.equal(calls.length,6);
assert.ok(calls.every(c=>!c.data.confirmation));
assert.equal(me.plan,'pro');
""")


def test_billing_balance_is_discoverable_and_separate_from_ai_credits(js):
    check(js, r"""
const last={at:172800,cycle:'month',unused_months:11,pro_credit:16489,amount_due:0,remaining_credit:6489};
const balance={currency:'usd',remaining_credit:1200,last_upgrade:last};
const annual={...quote,to:'max',...last};
for (const [lang,title,current,after] of [
  ['en','Billing credit & details','Available billing credit','Balance after upgrade'],
  ['zh-Hans','账单余额与抵扣明细','当前可用账单余额','升级时结余'],
  ['zh-Hant','帳單餘額與折抵明細','目前可用帳單餘額','升級時結餘'],
]) {
  LANG=lang;
  const heading=subscriptionHeading();
  assert.match(heading,/id="subBalance"/);
  assert.ok(heading.includes(title) && heading.includes(t('manage')));
  await confirmUpgrade(annual,'max');
  assert.ok(confirmations.at(-1)[1].includes([t('settings'),t('subscription'),title].join(' → ')));
  const body=balanceHtml(balance);
  for (const part of [current,'US$12.00','AI','1970-01-03','Pro '+cycleText(true)+' → Max '+cycleText(false),
                      '11','US$164.89','US$0.00',after,'US$64.89']) assert.ok(body.includes(part),part);
  assert.doesNotMatch(body,/3,000|3000/);
  const zero=balanceHtml({...balance,remaining_credit:0,last_upgrade:null});
  assert.ok(zero.includes('US$0.00') && !zero.includes(after));
}
LANG='en';
const yearly=balanceHtml({...balance,last_upgrade:{...last,cycle:'year',unused_months:1,pro_credit:1499,
  remaining_credit:0,amount_due:105301}});
assert.match(yearly,/Max Yearly/);
assert.match(yearly,/1 full month of Pro/);
assert.match(yearly,/US\$1,053\.01/);
me={...base,plan:'free',why:'credits'};
assert.match(subscriptionHeading(),/id="subBalance"/);
for (me of [null,{signed_in:false},{...base,preview:true}]) assert.doesNotMatch(subscriptionHeading(),/subBalance/);
assert.equal(calls.length,0);
""")


def test_last_yearly_upgrade_names_the_sizes_it_was_between(js):
    check(js, SIZES + r"""
const last={at:172800,cycle:'year',unused_months:11,pro_credit:97900,amount_due:115700,remaining_credit:0,from:'max',to:'max200'};
const html=change=>balanceHtml({currency:'usd',remaining_credit:0,last_upgrade:{...last,...change}});
for (const [lang,...texts] of [
  ['en','Last upgrade from annual Max 5×','Max 5× Yearly → Max 10× Yearly','11 full months of Max 5×'],
  ['zh-Hans','最近一次 Max 5 倍年付升级','Max 5 倍年付 → Max 10 倍年付'],
  ['zh-Hant','最近一次 Max 5 倍年付升級','Max 5 倍年付 → Max 10 倍年付'],
]) {
  LANG=lang;
  for (const text of [...texts,'US$979.00','US$1,157.00']) assert.ok(html().includes(text),text);
}
LANG='en';
assert.ok(html({from:'max200',to:'max500',cycle:'month'}).includes('Max 10× Yearly → Max 25× Monthly'));
assert.ok(html({from:undefined,to:undefined}).includes('Pro Yearly → Max 5× Yearly'));   // a receipt from before the sizes
for (const wrong of ['max300','<b>',7]) assert.equal(html({from:wrong}),'');
""")


def test_balance_reads_are_on_demand_retryable_and_account_scoped(js):
    check(js, r"""
page='set:sub';
const setup=()=>{
  const button=elements.subBalance={isConnected:true,setAttribute(k,v){this[k]=v}};
  const pane=elements.subBalanceDetails={hidden:true};
  const result=elements.subBalanceResult={
    set textContent(v){this.innerHTML=v}, get textContent(){return this.innerHTML}
  };
  const refresh=elements.subBalanceRefresh={disabled:false};
  wireBalance();
  return {button,pane,result,refresh};
};
const balance={currency:'usd',remaining_credit:6489,last_upgrade:null};
const {button,pane,result,refresh}=setup();
assert.equal(calls.length,0);
let finish;
api=(path,data)=>new Promise(resolve=>{calls.push({path,data});finish=resolve;});
const read=button.onclick();
assert.equal(button['aria-expanded'],'true');
assert.equal(pane.hidden,false);
assert.equal(refresh.disabled,true);
assert.equal(billingAction,null);
assert.match(subscriptionHtml(),/id="subStop"/);
await button.onclick(); await button.onclick(); await refresh.onclick();
assert.deepEqual(calls,[{path:'/api/billing/balance',data:{}}]);
finish(balance); await read;
assert.match(result.innerHTML,/US\$64\.89/);
await button.onclick(); await button.onclick();
assert.equal(calls.length,1);
api=async()=>{throw Error('private details')};
await refresh.onclick();
assert.match(result.textContent,/Couldn't load/);
assert.doesNotMatch(result.textContent,/US\$|private/);
assert.equal(refresh.disabled,false);
assert.equal(refresh.textContent,t('retry'));
post({status:404,error:'private details'});
await refresh.onclick();
assert.match(result.textContent,/aren't available on this server/);
assert.doesNotMatch(result.textContent,/US\$|private/);
for (const change of [{currency:'cad'},{remaining_credit:-1},{remaining_credit:'0'},{last_upgrade:{}},
                      {last_upgrade:undefined},{error:'private details',remaining_credit:0}]) {
  post({...balance,...change});
  await refresh.onclick();
  assert.doesNotMatch(result.textContent,/US\$|private/);
  assert.equal(refresh.disabled,false);
}
post({...balance,remaining_credit:0});
await refresh.onclick();
assert.match(result.innerHTML,/US\$0\.00/);
for (const change of [b=>{b.isConnected=false},()=>{page='today'},()=>{me={...base,user:'other'}}]) {
  page='set:sub';me={...base};
  const view=setup();
  api=()=>new Promise(resolve=>{finish=resolve});
  const pending=view.button.onclick();
  change(view.button);finish(balance);await pending;
  assert.doesNotMatch(view.result.textContent,/US\$/);
}
assert.ok(calls.every(c=>c.path==='/api/billing/balance'));
assert.deepEqual(opened,[]);
""")


def test_quote_failure_does_not_submit_payment_or_expose_details(js):
    check(js, r"""
post({status:502, error:"private customer error",need:"billing_service"});
await run("max");
assert.equal(calls.length,1);
assert.deepEqual(calls[0].data,{to:"max",from_plan:"pro"});
assert.match(billingStatus(),/upgrade price.*No payment was submitted/);
assert.doesNotMatch(billingStatus(),/private customer/);
assert.equal(confirmations.length,0);
assert.equal(opened.length,0);
assert.equal(purchases.length,0);
post({error:"not confirmed", status:409, need:"current_invoice"});
await run("max");
assert.match(billingStatus(),/current invoice/);
post(quote,{status:409,error:"expired",need:"quote_changed"},base);
await run("max_year");
assert.match(billingStatus(),/quote changed or expired/);
assert.equal(me.plan,"pro");
assert.equal(calls.at(-1).path,"/api/me?fresh=1");
assert.equal(calls.filter(x=>x.data?.confirmation).length,1);
""")


def test_confirmation_loss_reads_back_and_never_replays_payment(js):
    check(js, r"""
const max={...base,plan:"max",billing_cycle:"year",points_limit:60000};
post(quote,null,max);
await run("max_year");
assert.equal(calls.length,3);
assert.equal(calls.at(-1).path,"/api/me?fresh=1");
assert.equal(me.plan,"max");
assert.deepEqual(purchases,["max"]);
me={...base};
post({unchanged:true},max);
await run("max_year");
assert.equal(me.plan,"max");
assert.deepEqual(purchases,["max"]);
assert.equal(calls.filter(x=>x.data?.confirmation).length,1);
me={...base};
post(quote,{error:"timeout"},base);
await run("max_year");
assert.match(billingStatus(),/payment is unconfirmed/);
assert.deepEqual(opened,[]);
assert.deepEqual(purchases,["max"]);
assert.equal(me.plan,"pro");
""")


def test_cancel_renewal_requires_a_visible_reason_and_other_details(js):
    app = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    survey = app[app.index("function toastMsg("):app.index("function choiceBox(")]
    check(js, survey + r"""
const reasons = ["too_expensive", "missing_features", "switched_service", "other"];
for (LANG of ["en", "zh-Hans", "zh-Hant"]) {
  const fields = surveyFields(true);
  assert.doesNotMatch(fields + t("stopRenewBody"), /<select\b|\bskip\b|optional|跳过|略過|选填|選填/i);
  const radios = fields.match(/<input\b[^>]*\btype=["']radio["'][^>]*>/gi) || [];
  assert.equal(radios.length, 4);
  for (const tag of radios) {
    assert.match(tag, /\bname=["']ecReason["']/);
    assert.doesNotMatch(tag, /\schecked\b/);
  }
  assert.deepEqual(radios.map(tag => tag.match(/\bvalue=["']([^"']+)["']/)[1]), reasons);
}
let selected = null;
const group = {querySelector: () => selected};
const other = {value:"",setAttribute(){}};
const elements = {ecReason:group, ecOther:other, ecReasonError:{}, cbYes:{}, cbNo:{focus(){}},
  modalBody:{},modal:{classList:{add(){},remove(){}}}};
const $ = id => elements[id];
const MutationObserver = class {observe(){} disconnect(){}};
assert.equal(surveyValid(true), false);
assert.equal(surveyValid(false), true);  // Account deletion keeps feedback optional.
selected = {value:"other"};
for (const blank of ["", "   ", "\t\n", "　"]) {
  other.value = blank;
  assert.equal(surveyValid(true), false);
}
other.value = "  personal note  ";
assert.equal(surveyValid(true), true);
assert.deepEqual(surveyAnswer(), {feedback:"other",comment:"personal note"});
for (const feedback of reasons.slice(0,3)) {
  selected = {value:feedback};
  assert.equal(surveyValid(true), true);
  assert.deepEqual(surveyAnswer(), {feedback,comment:""});
}
selected = null;
const result = confirmBox(t("stopRenew"), t("stopRenewBody"), t("stopRenew"), {survey:true,cancel:t("back")});
assert.match($("modalBody").innerHTML, /type="radio"/);
assert.ok($("cbYes").disabled && other.hidden && $("ecReasonError").textContent);
$("cbYes").onclick(); // A synthetic click must also respect the guard.
selected = {value:"other"};
group.onchange();
assert.ok($("cbYes").disabled && !other.hidden && !other.disabled);
assert.equal($("ecReasonError").textContent, t("renewalDescribe"));
other.value = "  one reason  ";
other.oninput();
assert.ok(!$("cbYes").disabled && !$("ecReasonError").textContent);
selected = {value:"too_expensive"};
group.onchange();
assert.ok(other.hidden && other.disabled);
$("cbYes").onclick();
assert.deepEqual(await result, {feedback:"too_expensive",comment:""});
""")


def test_dispute_keeps_portal_and_blocks_duplicate_purchase(js):
    check(js, """
me={...base,plan:"free",why:"dispute"};
assert.match(billingStatus(),/may still renew/);
assert.match(billingStatus(),/subBillingPortal/);
assert.match(billingStatus(),/subRefresh/);
assert.doesNotMatch(planCards(),/id="sub(Go|Max|MaxPortal)"/);
me={...base,plan:"free",why:"free"};
assert.match(planCards(),/id="subGo"/);
me=base;
assert.doesNotMatch(billingStatus(),/dispute/);
assert.match(planCards(),/id="subMaxPortal"/);
""")


def test_subscription_dates_and_budget_limits(js):
    check(js, r"""
const now = Math.floor(Date.now()/1000);
me={...base,per:"month",billing_cycle:"year",resets_at:now+86400*12,billing_until:now+86400*275,
    diary_limit:30,diary_used:7,diary_resets_at:now+3600};
assert.ok(subscriptionHtml().includes(when(me.resets_at)));
assert.ok(subscriptionHtml().includes("subscription date"));
for(const label of ["Up to 2/day for 30 days", "Up to 6/day", "Up to 12, 24 or 48/day", "One-time purchases"])
  assert.ok(DeskPlans.html("en",true).includes(label));
assert.ok(DeskPlans.html("zhs",false).includes("原套餐续费保留原额度"));
assert.ok(DeskPlans.html("zhs",false).includes("每月重置"));
assert.ok(DeskPlans.html("zht",true).includes("每日次數與預算"));
me.cancels=true;
assert.ok(subscriptionHtml().includes(when(me.resets_at))); // still has monthly refills
me.resets_at=me.billing_until;
assert.ok(!subscriptionHtml().includes(t("resetsOn",when(me.resets_at))));
for (const reason of ["budget","input"]) {
  await diaryCall(async()=>({quota:"diary",error:"denied",diary_reason:reason}),true);
  assert.match(notices.at(-1),/lighter model/);
  assert.equal(me.diary_used,7);
  assert.ok(!diaryFull());
}
me.diary_budget_reached=true;
await diaryCall(async()=>{ throw Error("Daily budget exhausted"); },true);
assert.match(notices.at(-1),/budget used up/);
assert.equal(me.diary_used,7);
me.diary_resets_at=now-1;
assert.ok(!diaryFull());
await diaryCall(async()=>({quota:"diary",error:"count"}),true);
assert.equal(me.diary_used,30);
assert.ok(diaryFull());
""")


def test_plan_comparison_and_prices_stay_in_sync_in_all_locales(js):
    check(js, r"""
for (const [lang, desktop, rate, caps, pack] of [
  ['en','en',/20 Credits.*40/,/2\/day.*6\/day.*12, 24 or 48\/day/,'One-time purchases'],
  ['zhs','zh-Hans',/20 点.*40 点/,/最多 2 次.*最多 6 次.*最多 12、24 或 48 次/,'一次性加购'],
  ['zht','zh-Hant',/20 點.*40 點/,/最多 2 次.*最多 6 次.*最多 12、24 或 48 次/,'一次性加購'],
]) {
  LANG = desktop;                      // "This is a Pro feature" names the model that the table names
  assert.ok(t('upL4').includes(DeskPlans.html(lang, false).match(/Claude Sonnet [\d.]+/)[0]));
  for (const year of [false,true]) {
    const web = DeskPlans.html(lang, year);
    const app = DeskPlans.html(desktop, year, {intro:true,actions:{}});
    const table = h => h.match(/<table>.*?<\/table>/s)[0];
    assert.equal(table(web), table(app));
    for (const h of [web, app]) {
      assert.match(table(h), caps);
      assert.match(h, rate);
      assert.ok(h.includes(pack));
      for (const v of ['$8.99', '$20', '$204', '$17', '$1,068', '$2,136', '$5,340', '2,000', '8,000', '20,000', '40,000'])
        assert.ok(h.includes(v), v);
      // Max is described as so many times Pro. How many Credits that is stands in the terms and on the usage page
      assert.match(table(h), lang === 'en' ? /5, 10 or 25 times the Credits of Pro/ : /Pro 的 5、10 或 25 倍/);
      assert.match(table(h), {en:/Every week.*Every two weeks \(5×, 10×\) or every month \(25×\)/,
        zhs:/每周.*每两周（5 倍、10 倍）或每月（25 倍）/, zht:/每週.*每兩週（5 倍、10 倍）或每月（25 倍）/}[lang]);
      assert.doesNotMatch(h, /[^\d,](2,500|10,000|25,000|50,000|100,000|250,000)\b/);
    }
  }
}
""")
