"use strict";
const $ = id => document.getElementById(id);
const esc = value => String(value ?? "").replace(/[&<>"']/g, c => "&#" + c.charCodeAt(0) + ";");
const money = v => "$" + Number(v).toFixed(2);
const cost = v => v > 0 && v < .01 ? "<$0.01" : money(v);
const utc = ts => ts ? new Date(ts*1000).toISOString().slice(0,16).replace("T"," ") : "—";
const titles = {home:"运营概览",users:"用户列表",events:"近期动态",billing:"付款与退款",diagnostics:"诊断中心"};
const actions = {created:"注册账号",gift:"领取新人礼包",checkout:"订阅结账",upgrade:"年付升级",refund:"订阅全额退款",feedback:"提交反馈",crash:"提交错误报告"};
const states = {free:"免费",paid:"订阅中",admin:"管理员",comped:"赠送权益",failed:"付款异常",pending:"等待付款",ending:"订阅已结束",refunded:"订阅已全额退款",stopping:"已关续费",dispute:"争议冻结"};
const icons = [
  "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  "M16 21v-2a6 6 0 0 0-6-6H8a6 6 0 0 0-6 6v2 M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M16 4q6 3 0 6 M18 14q4 1 4 7",
  "M2 12h5l3-9 4 18 3-9h5",
  "M3 5h18v14H3z M3 10h18 M7 15h3",
  "M3 3h18v14H3z M7 21h10 M12 17v4 M6 10h3l2-4 3 8 2-4h2"
];
const nav = [...document.querySelectorAll("nav button")];
nav.forEach((b,i)=>{
  b.insertAdjacentHTML("afterbegin",'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="'+icons[i]+'"/></svg>');
  b.onclick=()=>go(b.dataset.page);
});
let data, bills, byId=new Map(), page="home", offset=0, generation=0, timer;
const size=15;
const empty = text=>'<div class="empty">'+text+'</div>';
const pair = (label,value)=>'<div class="pair"><span>'+esc(label)+'</span><b>'+esc(value)+'</b></div>';
const card = (tone,label,value,note)=>'<div class="stat '+tone+'">'+label+'<strong>'+esc(value)+'</strong><small>'+esc(note)+'</small></div>';
const plan = u=>u.plan==="max"?"Max"+(u.size>100?" $"+u.size:""):u.plan==="pro"?"Pro":"Free";
function identity(u) {
  if(!u) return '<span class="user">匿名或已注销</span>';
  return '<span class="user"><i class="'+["a","b","c","d"][u.id.charCodeAt(0)%4]+'">'+esc(u.email[0].toUpperCase())+
    '</i><span>'+esc(u.email)+'<small>#'+esc(u.id)+'</small></span></span>';
}
function line(u,middle,end) {
  const tag=u?"button":"div";
  return '<'+tag+' class="item" '+(u?'data-id="'+esc(u.id)+'"':'')+'>'+identity(u)+'<span>'+middle+
    '</span><span class="end">'+end+'</span><span class="chev">'+(u?"›":"")+'</span></'+tag+'>';
}
function userLine(u) {
  if(listEmails?.[u.id])u={...u,email:listEmails[u.id]};
  return line(u,'<span class="tag '+u.plan+'">'+plan(u)+'</span> '+states[u.status],
    u.active.at(-1)?.slice(5) ? 'AI · '+u.active.at(-1).slice(5) : '<small>近 7 天无 AI 请求</small>');
}
const eventLine=e=>line(byId.get(e.id),actions[e.action],'<small>'+utc(e.ts)+'</small>');
function billLine(b) {
  const u=byId.get(b.id);
  const label=b.status==="failed"?"未成功":b.status==="pending"?"处理中":!b.captured?"未捕获":
    b.refunded===b.captured?"全额退款":b.refunded?"部分退款":"已收款";
  return line(u,label+(b.disputed?" · 有争议":"")+(u?.status==="admin"?" · 管理员":"")+'<small>'+utc(b.ts)+'</small>',
    b.refunded?'实收 '+money(b.net/100)+'<small>收 '+money(b.captured/100)+' · 退 '+money(b.refunded/100)+'</small>':
    money((b.status==="succeeded"?b.captured:b.amount)/100));
}
function chart() {
  const max=Math.max(1,...data.week.flatMap(d=>[d.new,d.active]));
  let svg='<svg viewBox="0 0 420 152" role="img" aria-label="每日 AI 活跃和新增账号">';
  for(const y of [28,68,108,148])svg+='<path stroke="#e5e1ec" stroke-dasharray="3 4" d="M0 '+y+'H420"/>';
  data.week.forEach((d,i)=>[d.active,d.new].forEach((v,k)=>{
    const x=i*60+11+k*21,h=120*v/max;
    svg+='<rect x="'+x+'" y="'+(148-h)+'" width="17" height="'+h+'" rx="4" stroke="#251e39" fill="'+(k?"#90e8cd":"#b69bfa")+'"/>'+
      '<text text-anchor="middle" x="'+(x+8.5)+'" y="'+(140-h)+'">'+v+'</text>';
  }));
  return '<div class="plot">'+svg+'</svg>'+data.week.map(d=>'<small>'+d.day.slice(5)+'</small>').join("")+'</div>';
}
function overview() {
  const users=data.users, today=data.week.at(-1), n=users.length;
  const pro=users.filter(u=>u.paid&&u.plan==="pro").length, max=users.filter(u=>u.paid&&u.plan==="max").length;
  const gifts=users.filter(u=>u.gift).length;
  const rating=data.stars.length ? (data.stars.reduce((a,b)=>a+b,0)/data.stars.length).toFixed(1)+" / 5":"暂无评分";
  const groups=[["Free（含礼包）",users.filter(u=>u.plan==="free").length,"#90e8cd"],
    ["Pro 订阅",pro,"#b69bfa"],["Max 订阅",max,"#ffdd87"],["赠送 Pro",users.filter(u=>u.status==="comped").length,"#ffb6d0"],
    ["管理员 · Max",users.filter(u=>u.status==="admin").length,"#5a4a89"]];
  let x=0;
  const bar=groups.map(([,v,color])=>{
    const w=v/(n||1)*100;x+=w;return '<rect x="'+(x-w)+'%" width="'+w+'%" height="100%" fill="'+color+'"/>';
  }).join("");
  const models=Object.entries(data.models).sort((a,b)=>b[1]-a[1]);
  return '<div class="stats">'+card("a","账号总数",n,"今日新增 "+today.new)+
    card("b","今日 AI 活跃",today.active,"近 7 天去重 "+users.filter(u=>u.active.length).length)+
    card("c","有效付费账号",pro+max,"Pro "+pro+" · Max "+max)+
    card("d","已领新人礼包",gifts,"今日领取 "+today.gifts)+'</div>'+
    '<div class="grid"><section class="box"><h2>近 7 天趋势</h2><div class="legend"><span><i></i>AI 活跃账号</span><span><i></i>新增账号</span></div>'+
    chart()+'<small>AI 活跃按云端请求去重，包含自动整理，不代表软件打开次数。</small></section>'+
    '<section class="box"><h2>套餐分布</h2><div class="mix"><svg width="100%" height="100%">'+bar+'</svg></div>'+
    groups.map(([label,v])=>pair(label,v)).join("")+
    '<small class="breakdown">已关续费 '+users.filter(u=>u.stopping).length+' 人，权益到期前仍计入付费。管理员和赠送账号单列。</small></section></div>'+
    '<section class="box"><div class="row"><h2>近期动态</h2><button class="link" data-go="events">查看全部 →</button></div><div class="list">'+
    (data.events.slice(0,5).map(eventLine).join("")||empty("还没有动态"))+'</div></section>'+
    '<div class="grid"><section class="box"><h2>AI 成本估算</h2>'+
    pair("今日免费用量",cost(data.freeCost)+(data.cap?" / "+money(data.cap):""))+
    pair("本月合计",cost(models.reduce((v,m)=>v+m[1],0)))+models.map(([k,v])=>pair(k,cost(v))).join("")+
    '</section><section class="box"><h2>用户反馈</h2>'+pair("平均评分",rating)+pair("有效评分",data.stars.length)+
    '<small>取最近 '+data.reports+' 条反馈与错误报告，最多 200 条。</small></section></div>';
}
// Closing the profile or leaving
// the tab invalidates pending responses as well as hiding the visible address.
let hideEmail=()=>{};
function bindEmail(u) {
  const title=$("who"),toggle=$("toggleEmail"),copy=$("copyEmail"),note=$("emailNote");
  let sequence=0,hideTimer;
  hideEmail=()=>{
    sequence++;clearTimeout(hideTimer);
    title.textContent=u.email;
    toggle.disabled=false;toggle.setAttribute("aria-pressed","false");
    toggle.querySelector("span").textContent="查看完整邮箱";
    copy.disabled=true;note.textContent="";
  };
  toggle.onclick=async()=>{
    if(!copy.disabled){hideEmail();return}
    const current=++sequence;
    toggle.disabled=true;note.textContent="正在读取…";
    try{
      const result=await request("email/reveal",{ref:u.emailRef});
      if(current!==sequence || !$("detail").open || document.hidden)return;
      title.textContent=result.email;
      toggle.setAttribute("aria-pressed","true");
      toggle.querySelector("span").textContent="隐藏邮箱";
      copy.disabled=false;note.textContent="30 秒后自动隐藏";
      hideTimer=setTimeout(hideEmail,30000);
    }catch(e){
      if(current!==sequence||expired(e))return;
      note.textContent=e.status===404?"账号已不存在，请刷新列表。":"暂时无法查看，请刷新后重试。";
    }finally{if(current===sequence)toggle.disabled=false}
  };
  copy.onclick=async()=>{
    const current=sequence;
    try{
      await navigator.clipboard.writeText(title.textContent);
      if(current===sequence)note.textContent="邮箱已复制";
    }catch{
      if(current===sequence)note.textContent="请选中上方邮箱手动复制";
    }
  };
}
$("detail").onclose=()=>{
  if($("detail").open)return;
  hideEmail();hideEmail=()=>{};$("profile").replaceChildren();
};
// A pasted address must not remain visible behind a re-masked profile.
// Keep a successful filter via its public dashboard ID instead.
function clearEmailQuery(){
  if(!exactMatch)return;
  $("search").value=exactMatch.id?"#"+exactMatch.id:"";
  resetSearch();
}
document.addEventListener("visibilitychange",()=>{
  if(document.hidden){
    hideEmail();
    if(exactMatch){clearEmailQuery();offset=0;render()}
  }
});
function profile(id) {
  const u=byId.get(id);
  if(!u)return;
  hideEmail();clearEmailQuery();
  $("profile").innerHTML='<h2 id="who">'+esc(u.email)+'</h2><div class="muted">#'+esc(id)+' · UTC</div>'+
    '<div class="emailActions"><button id="toggleEmail" aria-pressed="false" aria-controls="who">'+
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12Q12 -3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="slash" d="M3 3L21 21"/></svg>'+
    '<span>查看完整邮箱</span></button><button id="copyEmail" disabled>'+
    '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V3H3V16H5"/></svg>复制邮箱</button></div>'+
    '<small role="status" id="emailNote"></small>'+
    pair("注册",utc(u.created))+pair("套餐",plan(u)+(u.cycle==="year"?" 年付":u.cycle==="month"?" 月付":""))+
    pair("状态",states[u.status])+
    (u.status==="admin"?pair("权限来源","管理员名单 · 不计入付费"):pair("账期结束",utc(u.end)))+
    (u.stopping&&u.status!=="stopping"?pair("自动续费","已关闭"):"")+pair("领取礼包",utc(u.gift))+
    (u.giftEnd?pair("礼包到期",utc(u.giftEnd)):"")+
    '<h3>AI 使用情况</h3>'+pair("近 7 天 AI 活跃",u.active.length+" 天")+
    pair("最近 AI 请求日（近 7 天）",u.active.at(-1)||"—")+pair("本期套餐已用点数",u.points)+
    pair("礼包已用点数",u.giftUsed)+pair("加购剩余点数",Math.max(0,u.bought-u.spent))+pair("本月 AI 成本估算",cost(u.cost))+
    '<h3>近期记录</h3>'+ (data.events.filter(e=>e.id===id).slice(0,8).map(e=>pair(actions[e.action],utc(e.ts))).join("")||empty("暂无记录"))+
    '<button class="link" id="seePay">查看近期付款 →</button>';
  bindEmail(u);
  $("seePay").onclick=()=>{$("detail").close();go("billing",id)};
  $("detail").scrollTop=0;
  $("detail").showModal();
}
let listEmails, listNote="", listSeq=0, listTimer;
const prefsKey=()=>"dm.dashboard.users."+data.adminId;
function restoreOptions(){
  $("saveNote").textContent="";
  $("showEmails").checked=false;$("exclude").value="";
  try{
    const prefs=JSON.parse(localStorage.getItem(prefsKey()));
    $("showEmails").checked=prefs?.reveal===true;
    if(typeof prefs?.exclude==="string")$("exclude").value=prefs.exclude;
  }catch{$("saveNote").textContent="无法读取本机设置"}
}
function resetList(){
  ++listSeq;clearTimeout(listTimer);listEmails=null;listNote="";
}
function loadList(delay=0){
  resetList();
  const reveal=$("showEmails").checked,exclude=$("exclude").value.trim();
  if(page!=="users"||(!reveal&&!exclude))return;
  const current=listSeq;
  listNote="正在读取用户列表…";
  listTimer=setTimeout(async()=>{
    try{
      const result=await request("email/list",{reveal,exclude});
      if(current!==listSeq)return;
      listEmails=result;listNote="";
    }catch(e){
      if(current!==listSeq||expired(e))return;
      listNote="无法读取用户列表，请刷新重试。";
    }
    render();
  },delay);
}
function saveOptions(e){
  const prefs={reveal:$("showEmails").checked,exclude:$("exclude").value};
  try{
    localStorage.setItem(prefsKey(),JSON.stringify(prefs));
    $("saveNote").textContent="";
  }catch{$("saveNote").textContent="本机无法保存设置"}
  offset=0;loadList(e.target===$("exclude")?400:0);render();
}
$("showEmails").onchange=saveOptions;
$("exclude").oninput=saveOptions;
// Anonymous daily counters are read only on the diagnostics page. A second
// request (or leaving the page) invalidates a late response, including errors.
const modules={app:"应用",recorder:"记录",web:"界面",script:"脚本",capture:"截图",ocr:"OCR",database:"数据库",
  backup:"备份",settings:"设置",login:"登录",billing:"付款",ai:"AI"};
const stages={quota:"检查额度",list:"读取列表",upload:"上传",download:"下载",cleanup:"清理",other:"其他环节"};
const reasons={auth:"授权",permission:"权限",storage:"存储空间",rate:"限流",network:"网络",timeout:"超时",
  server:"服务端",missing:"资源缺失",invalid:"无效数据",other:"其他原因"};
const previous={unknown:"未知",lt24h:"不足 24 小时",d1_7:"1–7 天",gt7d:"超过 7 天",never:"无备份记录"};
const diagFilters=[["diagModule","module","全部模块"],["diagOS","os","全部系统"],["diagVersion","version","全部版本"]];
let diagnostics, diagSeq=0, diagDate="";
function clearDiagnostics(){
  ++diagSeq;diagnostics=null;diagDate="";
  for(const [id] of diagFilters)$(id).replaceChildren();
  $("diagDays").value="7";$("diagOutcome").value="";
}
function diagOptions(rows){
  for(const [id,key,label] of diagFilters){
    const input=$(id), value=input.value;
    const options=[...new Set(rows.map(r=>r[key]))].sort((a,b)=>a.localeCompare(b,"en",{numeric:true}));
    if(key==="version")options.reverse();
    // A refresh with no matches should not silently broaden the filter.
    if(value&&!options.includes(value))options.unshift(value);
    input.replaceChildren(new Option(label,""));
    for(const v of options)input.add(new Option(key==="module"?modules[v]||v:v,v));
    input.value=value;
  }
}
async function loadDiagnostics(){
  const current=++diagSeq, days=Number($("diagDays").value);
  diagnostics=null;diagDate="";offset=0;render();
  try{
    const result=await request("diagnostics?days="+days);
    if(current!==diagSeq)return;
    if(result.days!==days||!Number.isFinite(Date.parse(result.today))||!Array.isArray(result.rows))throw Error();
    diagOptions(result.rows);
    diagnostics=result;render();
  }catch(e){
    if(current!==diagSeq||expired(e))return;
    diagnostics={error:true};render();
  }
}
$("diagFilter").onchange=e=>{
  if(e.target===$("diagDays")){loadDiagnostics();return}
  diagDate="";offset=0;render();
};
$("diagReset").onclick=()=>{
  for(const [id] of diagFilters)$(id).value="";
  $("diagOutcome").value="";diagDate="";offset=0;render();
};
function diagnosticTrend(counts){
  const {today,days}=diagnostics;
  const dates=Array.from({length:days},(_,i)=>new Date(Date.parse(today)-(days-1-i)*86400000).toISOString().slice(0,10));
  const max=Math.max(1,...counts.values());
  return '<section class="box"><div class="row"><h2>每日上报</h2><small>选日期查看明细 · UTC</small></div>'+
    '<div class="diagChart">'+dates.map(date=>{
      const n=counts.get(date)||0, h=n?Math.max(3,96*n/max):0;
      return '<button data-day="'+date+'" aria-pressed="'+(date===diagDate)+'" aria-label="'+date+' 上报 '+n+' 次">'+
        '<b>'+n+'</b><svg width="24" height="100" aria-hidden="true"><rect x="1" y="'+(98-h)+'" width="22" height="'+h+'" rx="3"/></svg>'+
        '<small>'+(date===today?"今天":date.slice(5))+'</small></button>';
    }).join("")+'</div></section>';
}
function diagnosticRow(r){
  let details="",tag="";
  if(r.code==="drive"){
    const stage=esc(stages[r.stage]||"操作");
    if(r.outcome==="failed")tag='<span class="tag failed">'+stage+'失败</span>';
    if(r.outcome==="recovered")tag='<span class="tag">'+stage+'重试恢复</span>';
    details=esc(reasons[r.reason]||"原因未知")+
      (r.http?" · HTTP "+esc(r.http):"")+'<small>距上次已备份的数据库快照 · '+esc(previous[r.last_success]||"未知")+'</small>';
  }
  return '<div class="diagRow"><span>'+esc(r.date)+'<small>'+esc(r.os)+' · '+esc(r.version)+'</small></span>'+
    '<span><b>'+esc(modules[r.module]||r.module)+' · '+esc(r.code==="drive"?"Drive":r.code)+'</b> '+tag+
    '<small>'+esc(r.site||"—")+'</small></span><span>'+details+'</span><strong>'+esc(r.count)+' 次</strong></div>';
}
function renderDiagnostics(){
  const ready=diagnostics&&!diagnostics.error;
  for(const control of $("diagFilter").children)control.disabled=control.id!=="diagDays"&&!ready;
  $("stamp").textContent=ready?diagnostics.today+" UTC":"";
  if(!ready){
    $("view").innerHTML='<section class="box" role="status">'+empty(diagnostics?
      "无法读取诊断数据，请刷新重试。":"正在读取诊断数据…")+'</section>';
    return;
  }
  const filters=[...diagFilters,["diagOutcome","outcome"]].map(([id,key])=>[key,$(id).value]);
  const rows=diagnostics.rows.filter(r=>filters.every(([key,value])=>!value||r[key]===value));
  const daily=new Map(), byModule=new Map();
  const failed={n:0,last:""}, recovered={n:0,last:""};
  let count=0, last="";
  for(const r of rows){
    count+=r.count;
    if(r.date>last)last=r.date;
    daily.set(r.date,(daily.get(r.date)||0)+r.count);
    byModule.set(r.module,(byModule.get(r.module)||0)+r.count);
    if(r.code==="drive"&&(r.outcome==="failed"||r.outcome==="recovered")){
      const group=r.outcome==="failed"?failed:recovered;
      group.n+=r.count;
      if(r.date>group.last)group.last=r.date;
    }
  }
  const recent=date=>date?"最近上报 "+date:"暂无上报";
  const list=rows.filter(r=>!diagDate||r.date===diagDate).sort((a,b)=>b.date.localeCompare(a.date)||b.count-a.count);
  const notice=diagnostics.truncated?'<p class="diagWarning" role="status">已达到查询上限，以下仅统计部分上报。</p>':"";
  $("view").innerHTML=notice+'<div class="stats">'+
    card("b","上报总次数",count,"当前筛选 · "+diagnostics.days+" 天")+
    card("c","今日上报",daily.get(diagnostics.today)||0,recent(last))+
    card("d","Drive 操作失败",failed.n,recent(failed.last))+
    card("a","Drive 重试恢复",recovered.n,recent(recovered.last))+'</div>'+
    '<div class="grid">'+diagnosticTrend(daily)+'<section class="box"><div class="row"><h2>高频模块</h2><small>前 5 项</small></div>'+
    ([...byModule].sort((a,b)=>b[1]-a[1]).slice(0,5).map(([k,n])=>pair(modules[k]||k,n+" 次")).join("")||empty("暂无上报"))+
    '</section></div><section class="box"><div class="row"><h2 id="diagDetails" tabindex="-1">'+
    (diagDate||"每日明细")+' · '+list.length+' 组</h2>'+(diagDate?'<button class="link" data-day="">全部日期</button>':"")+'</div>'+
    '<p class="muted">按 UTC 日期和异常特征汇总。匿名上报次数为估计值，无法推算人数。Drive 结果按操作统计，清理失败不代表备份失败。</p>'+
    (list.slice(offset,offset+size).map(diagnosticRow).join("")||empty("当前范围内没有匹配的上报"))+'</section>';
  const chart=$("view").querySelector(".diagChart");
  if(chart.scrollWidth>chart.clientWidth)chart.previousElementSibling.querySelector("small").textContent="左右滚动选日期 · UTC";
  const selected=chart.querySelector('[aria-pressed="true"]');
  chart.scrollLeft=selected?selected.offsetLeft-(chart.clientWidth-selected.clientWidth)/2:chart.scrollWidth;
  paginate(list.length);
}
function go(next,query="") {
  resetSearch();page=next;offset=0;$("search").value=query;
  const filters={users:{paid:"有效付费",pro:"Pro 订阅",max:"Max 订阅",stopping:"已关续费",refunded:"订阅全额退款",admin:"管理员",comped:"赠送 Pro",free:"Free",pending:"等待付款",failed:"付款异常",dispute:"争议冻结",gift:"已领礼包",active:"AI 活跃"},
    events:actions,billing:{succeeded:"扣款成功",failed:"未成功",pending:"处理中",refund:"含退款",full:"全额退款",partial:"部分退款",dispute:"有争议"}};
  $("scope").innerHTML='<option value="">全部</option>'+Object.entries(filters[page]||{}).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join("");
  loadList();
  if(page==="diagnostics")loadDiagnostics();
  else{clearDiagnostics();render()}
  window.scrollTo(0,0);
  if(page==="billing"&&!bills)loadPayments();
}
// Full addresses are matched on the server. Partial, masked and ID queries
// stay local as before, including the ID passed from a profile to billing.
let exactMatch, searchTimer, searchSeq=0;
function resetSearch(){
  ++searchSeq;clearTimeout(searchTimer);exactMatch=null;
}
function searchUsers(){
  resetSearch();offset=0;
  const email=$("search").value.trim();
  if(!email.includes("***@") && /^[^@:/\s]+@[^@:/\s]+\.[^@:/\s.]{2,}$/.test(email)){
    const current=searchSeq;
    exactMatch={note:"正在查找账号…"};
    searchTimer=setTimeout(async()=>{
      try{
        const {id}=await request("email/search",{email});
        if(current!==searchSeq)return;
        exactMatch={id,note:!id?"没有使用该邮箱的账号。":
          !byId.has(id)?"账号已注册，但不在当前列表中。请刷新后重试。":""};
      }catch(e){
        if(current!==searchSeq||expired(e))return;
        exactMatch={note:e.status===400?"请检查完整邮箱地址。":"暂时无法搜索，请重试。"};
      }
      render();
    },300);
  }
  render();
}
function match(u) {
  if(exactMatch)return !!u && exactMatch.id===u.id;
  const q=$("search").value.toLowerCase().trim().replace(/^#/,"");
  return !q || (u && (u.email+" "+u.id+" "+(listEmails?.[u.id]||"")).toLowerCase().includes(q));
}
function render() {
  if(!data)return;
  nav.forEach(b=>b.setAttribute("aria-current",page===b.dataset.page?"page":"false"));
  $("title").textContent=titles[page];
  $("stamp").textContent=utc(data.now).slice(5)+" UTC";
  $("env").textContent=data.demo?"模拟数据":data.beta?"测试环境":"正式环境";
  $("env").className=data.demo?"demo":data.beta?"test":"";
  const diag=page==="diagnostics";
  $("filter").hidden=page==="home"||diag;
  $("status").hidden=diag;
  $("diagFilter").hidden=!diag;
  $("paging").hidden=true;
  $("userOptions").hidden=page!=="users";
  if(page==="home"){$("view").innerHTML=overview();return}
  if(diag){renderDiagnostics();return}
  if(listNote||exactMatch?.note){
    $("view").innerHTML='<section class="box" role="status">'+empty(listNote||exactMatch.note)+'</section>';
    return;
  }
  const mode=$("scope").value;
  let list,row,note;
  if(page==="users"){
    list=data.users.filter(u=>(!listEmails||Object.hasOwn(listEmails,u.id))&&match(u)&&(!mode||mode===u.status||
      (mode==="paid"&&u.paid)||(mode===u.plan&&(u.paid||mode==="free"))||
      (mode==="refunded"&&u.refunded)||(mode==="stopping"&&u.stopping)||
      (mode==="active"&&u.active.length)||(mode==="gift"&&u.gift))).sort((a,b)=>b.created-a.created);
    row=userLine;note=mode==="refunded"?"仅列出有全额退款记录且订阅已结束的账号。历史退款请在付款页查看。":"按注册时间排序。点击用户查看详情。";
  }else if(page==="events"){
    list=data.events.filter(e=>match(byId.get(e.id))&&(!mode||e.action===mode));
    row=eventLine;note="由现有账号字段和最近报告整理。只保留部分事件，不能还原完整操作历史。";
  }else{
    if(!bills||bills.error){
      $("view").innerHTML='<div class="box">'+empty(bills?'付款记录暂不可用，请核对 Stripe 读取权限后刷新。':'正在读取付款记录…')+'</div>';
      return;
    }
    list=bills.items.filter(b=>match(byId.get(b.id))&&(!mode||b.status===mode||
      (mode==="refund"&&b.refunded)||(mode==="dispute"&&b.disputed)||
      (mode==="full"&&b.refunded>0&&b.refunded===b.captured)||
      (mode==="partial"&&b.refunded>0&&b.refunded<b.captured)));
    row=billLine;note=(bills.test?"Stripe 测试模式":"Stripe 正式模式")+" · 最近 100 笔扣款中匹配现有用户的美元记录，含管理员。实收为收款减退款，未扣手续费及争议款。";
  }
  const sum = field=>money(list.reduce((n,b)=>n+b[field],0)/100);
  const totals=page==="billing"?'<div class="stats receipts">'+
    card("a","退款后实收",sum("net"),"当前筛选 · USD")+
    card("b","收款总额",sum("captured"),list.filter(b=>b.captured).length+" 笔收款")+
    card("d","退款总额",sum("refunded"),new Set(list.filter(b=>b.refunded).map(b=>b.id)).size+" 个退款账号")+
    '</div>':"";
  $("view").innerHTML=totals+'<section class="box"><div class="row"><h2>'+list.length+' 条记录</h2></div><p class="muted">'+note+'</p>'+
    '<div class="list">'+(list.slice(offset,offset+size).map(row).join("")||empty("没有匹配的记录"))+'</div></section>';
  paginate(list.length);
}
function paginate(length){
  $("paging").hidden=length<=size;
  $("prev").disabled=!offset;$("next").disabled=offset+size>=length;
  $("paging").querySelector("span").textContent=(1+offset/size)+" / "+Math.ceil(length/size);
}
$("view").onclick=e=>{
  const button=e.target.closest("button");if(!button)return;
  if(button.hasAttribute("data-day")){
    const date=button.dataset.day;
    diagDate=diagDate===date?"":date;offset=0;render();
    if(date)$("view").querySelector('[data-day="'+date+'"]').focus({preventScroll:true});
    else $("diagDetails").focus({preventScroll:true});
  }
  if(button.dataset.id)profile(button.dataset.id);
  if(button.dataset.go)go(button.dataset.go);
};
$("search").oninput=searchUsers;
$("scope").onchange=()=>{offset=0;render()};
$("prev").onclick=()=>{offset-=size;render();window.scrollTo(0,0)};
$("next").onclick=()=>{offset+=size;render();window.scrollTo(0,0)};
async function request(name,body) {
  const res=await fetch("/admin/"+name,{method:body?"POST":"GET",credentials:"same-origin",cache:"no-store",
    headers:{"X-DM-Dashboard":"1","Content-Type":"application/json"},body:body?JSON.stringify(body):undefined,
    signal:AbortSignal.timeout(30000)});
  const payload=await res.json().catch(()=>null);
  if(!res.ok)throw {status:res.status,code:payload?.error};
  if(!payload)throw new Error("Invalid response");
  return payload;
}
function lock(message=""){
  hideEmail();resetSearch();resetList();clearDiagnostics();
  $("showEmails").checked=false;$("exclude").value="";
  generation++;clearTimeout(timer);data=null;bills=null;byId.clear();
  $("detail").close();$("view").replaceChildren();$("profile").replaceChildren();
  $("shell").hidden=true;$("gate").hidden=false;$("message").textContent=message;
  $("login").reset();$("second").hidden=true;$("search").value="";page="home";
}
function expired(e){
  if([401,403].includes(e.status)){lock("请重新登录管理员账号。");return true}
  return false;
}
async function loadPayments(){
  const current=generation;
  let value;
  try{value=await request("payments")}
  catch(e){if(current!==generation||expired(e))return;value={error:true}}
  if(current!==generation)return;
  bills=value;if(page==="billing")render();
}
async function load(first=false){
  const current=++generation;
  $("refresh").disabled=true;$("status").textContent="正在更新…";
  try{
    const result=await request("summary");
    if(current!==generation)return;
    const changed=data?.adminId!==result.adminId;
    data=result;byId=new Map(data.users.map(u=>[u.id,u]));bills=null;offset=0;
    $("status").textContent=data.partial?"已达到查询上限，下方仅统计部分记录。":"";
    $("gate").hidden=true;$("shell").hidden=false;
    if(first||changed){
      restoreOptions();
      clearTimeout(timer);timer=setTimeout(()=>lock("会话已到期，请重新登录。"),(data.expires-data.now)*1000);
      go("home");
    }else if(page==="diagnostics")loadDiagnostics();
    else{loadList();searchUsers();if(page==="billing")loadPayments()}
  }catch(e){
    if(current!==generation)return;
    if(first&&e.status===401){lock();return}
    if(expired(e))return;
    if(first)lock("暂时无法连接后台，请稍后重试。");
    else $("status").textContent="刷新失败，当前显示上一次结果。";
  }finally{$("refresh").disabled=false}
}
$("login").onsubmit=async e=>{
  e.preventDefault();
  const form=e.currentTarget, button=form.querySelector("button");
  if(button.disabled)return;
  button.disabled=true;$("message").textContent="登录中…";
  try{
    await request("login",Object.fromEntries(new FormData(form)));
    form.reset();$("second").hidden=true;await load(true);
  }catch(e){
    if(e.code==="totp"){
      $("second").hidden=false;form.elements.totp.select();
      $("message").textContent="请输入有效的两步验证码。";
    }else{
      $("message").textContent=e.status===429?"尝试次数过多，稍后再试。":e.status===401||e.status===403?
        "登录失败，请检查账号、密码和管理员权限。":"服务暂不可用，请稍后重试。";
    }
  }finally{button.disabled=false}
};
$("refresh").onclick=()=>page==="diagnostics"?loadDiagnostics():load();
$("logout").onclick=async()=>{
  lock("正在退出…");
  try{await request("logout",{});$("message").textContent="已退出登录。"}
  catch{$("message").textContent="未能确认退出，请清除此站点的 Cookie。"}
};
window.addEventListener("pagehide",()=>lock());
window.addEventListener("pageshow",e=>{if(e.persisted)load(true)});
load(true);
