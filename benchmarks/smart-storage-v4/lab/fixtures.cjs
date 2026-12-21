// Local, deterministic synthetic UI. No network, no access to a user's screen.
const {createCanvas,loadImage}=require('@napi-rs/canvas'),fs=require('fs'),{execFileSync}=require('child_process');
const photos=execFileSync(process.env.PYTHON||'python',['-c',"import sklearn,pathlib;print(pathlib.Path(sklearn.__file__).parent/'datasets'/'images')"],{encoding:'utf8'}).trim();
const sizes={FHD:[1920,1080,1],QHD:[2560,1440,1],UHD:[2560,1440,1.5],Retina:[1512,982,2]};
const kinds=['grid','code','mail','paper','mixed','photo'];
const tokens="582791 671423 290561 854206 491732 608923 174586 353980 792935 946525 671248 413098 507328 286395 653721 928567 127364 389745 502931 634578 095172 438921 984307 765209 516738 307486 673109 504376 201953 953602 481573 673482 135704 329867 617345 301265 187362 841396 158620 471569".split(" ");
const blue='#154cbd',red='#bc3621',dark='#233144';
let slides,seed=3489;
function next(){seed=seed*16807%2147483647;return seed/2147483647;}
function render(name,kind,n=0,mode='normal'){
 let [W,H,s]=sizes[name],canvas=createCanvas(W*s,H*s),c=canvas.getContext('2d');c.scale(s,s);seed=3489;
 function fill(x,y,w,h,col='white'){c.fillStyle=col;c.fillRect(x,y,w,h)}
 function t(str,x,y,size=14,col=dark,font='Liberation Sans'){c.fillStyle=col;c.font=size+'px "'+font+'", "Noto Sans CJK SC"';c.fillText(''+str,x,y)}
 function mono(str,x,y,size=13,col=dark){t(str,x,y,size,col,'Liberation Mono')}
 fill(0,0,W,H);fill(0,0,W,48,'#203752');t('WORKSPACE    /    2026',22,30,16,'white');t('Documents　　　收件箱　　　Reports　　　Projects　　　History　　　Help',320,30,15,'white')
 let B=H-200,o=mode==='scroll'?n*3:0;
 c.save();c.beginPath();c.rect(0,48,W,B-48);c.clip();
 if(kind==='grid'){
   let labels=['#','Reference','Container','Port','Status','Due date','Count','Amount','Unit','Tax','Booking','Note'];
   let widths=[.035,.089,.117,.092,.092,.084,.063,.095,.061,.062,.108,.102];
   for(let j=-1;j<=(B-48)/25;j++){
    let i=j+o,y=73+j*25,arr=j<0?labels:[i+1,'INV-'+(32746+i*171),'CMAU'+(1547987+i*163),['上海','Houston','New York','Savannah'][i%4],['确认','Pending','On hold','Released','审核中'][i%5],'2026/12/'+(10+i%18),13+i*2,'$'+(124+i*19)+'.00','USD',(i%6*.1).toFixed(2),'BL'+(4530291+i*132),['已签收','Overdue','ETA 16:30'][i%3]];
    fill(0,y,W,25,j<0?'#e3eee9':i%2?'#f6f9fc':'white');fill(0,y+24,W,1,'#d4dce7');
    let x=0;arr.forEach((v,k)=>{fill(x,y,1,25,'#d4dce7');t(v,x+8,y+17,13,k===11?(i%3===1?red:blue):dark);x+=Math.round(W*widths[k])})
   }
 }
 if(kind==='code'){
  fill(0,48,W,B,'#192538');
  let cols=W>2100?3:2;
  for(let col=0;col<cols;col++)for(let j=0;j<(B-48)/21;j++){
    let i=j+o+col*53,x=col*W/cols+10,y=68+j*21;
    mono(('   '+(i+1)).slice(-4),x,y,14,'#8e9dac');
    mono(['def compute_total_'+i+'(rows: list[Record], tax: float) -> float:','    # 根据本地账单计算金额，保留两位小数','    total = sum(row.amount for row in rows if row.selected)','    if total < 0: raise ValueError("Negative amount")','    return round(total * (1 + tax), 2)',''][i%6],x+70,y,14,['#c9a3ff','#87d2b8','#e0e9fb','#ffab91','#84c8ee','white'][i%6])
  }
 }
 if(kind==='mail'||kind==='mixed'){
  fill(0,48,W*.18,B,'#f0f5fa');['Inbox         314','Starred','Sent','Drafts       12','Archive','自动分类','工作记录','Receipts'].forEach((v,j)=>t(v,29,89+40*j,16))
  let x=Math.floor(W*.18)+32;t('Revised invoice  # 0934    ·    对账记录',x,100,24);
  for(let j=0;j<(B-110)/46;j++){
    let i=j+o,y=146+46*j;t(['E. Young','D. Li','Y. Chen','M. Blair'][i%4],x,y);t(['Review the attached receipt','空箱归还凭证','Invoice available','请核对账单金额','Release confirmation'][i%5],x+130,y);
    t('BL-'+(76844+i*134),x+420,y,14,blue);t((10+i%12)+':'+(10+i%49),x+550,y); fill(x,y+16,W-x-30,1,'#d9e2ec')
  }
  if(kind==='mixed'){let pw=Math.floor(W*.35);c.drawImage(slides[0],W-pw-24,130,pw,Math.round(pw*427/640))}
 }
 if(kind==='paper'){
  const terms='Port date ledger invoice approved statement accounting freight shipment number updated responsible release record amount note carrier review items received balance details archive export shipping handling receipt charges payment verification report'.split(' ');
  let cw=W>2000?Math.floor(W/3):Math.floor(W/2);
  for(let x=32;x<W-60;x+=cw)for(let j=0;j<(B-48)/25;j++){
    let y=76+j*25,i=j+o;if(i%6===0)t('第 '+(i+1)+' 节   保存与核对    /    Account reconciliation   '+(34212+i*837),x,y,17,blue);
    else if(i%3===1)t('按照日期和状态检索记录，检查文档内容和对应的凭证。开票日期、金额与收款单位需一致。',x,y,15);
    else{let str='';while(str.length<Math.floor((cw-102)/7.6)-10)str+=terms[Math.floor(next()*terms.length)]+' ';t(str+String(10145+i*253)+'.',x,y,15)}
  }
 }
 if(kind==='photo'){let im=slides[n%2];c.drawImage(im,0,-n%10*10,W,W*427/640)}
 c.restore();
 fill(0,B,W,1,'#d4dce7');
 for(let j=0;j<5;j++)mono(tokens.slice(j*8,j*8+8).join('   '),24,B+25+j*22,13,'#12151d');
 ['提单号与付款状态　请仔细核对单价，金额差异为 0.01 元。　　已支付　/　未支付','上海港 → 洛杉矶　集装箱到港时间更新，下周三下午三点前提交。　繁體中文測試','文档已保存至本地　点击查看发票附件　链接与数字 1234567890','细小文字混排　发票编号　柜号　预计到达　异常备注　未结清款项　退款处理中','提交失败　请先检查日期和尾号，再重新发送。'].forEach((v,j)=>t(v,670,B+25+22*j,13,[dark,dark,'#02799c',dark,red][j],'Noto Sans CJK SC'));
 mono('INV-1742986   3,291.76 USD    2026/01/15   function compute(x) { return x + 1; }',24,B+151,13,blue);
 mono('Status: Unpaid     ERROR 409      Order ID 86Q2OXZ-501S       1.00 -> 1.01',24,B+173,13,red);
 mono('Ref. 00736295    $1,483.'+(mode==='edit'?String(n).padStart(2,'0'):'00')+'   '+(mode==='status'&&n?'Paid  ':'Unpaid')+'    '+(mode==='clock'?('09:'+String(n).padStart(2,'0')):'09:00'),W-421,B+172,14,dark)
 return canvas.toBuffer('image/png');
}
(async()=>{slides=await Promise.all(['china','flower'].map(x=>loadImage(photos+'/'+x+'.jpg')));
for(let d of ['fixtures','sequences'])fs.mkdirSync(d,{recursive:true});
fs.writeFileSync('tokens.txt',tokens.join(' '));
for(let size in sizes)for(let k of kinds)fs.writeFileSync('fixtures/'+size+'-'+k+'.png',render(size,k));
for(let [mode,k,count] of [['edit','grid',24],['clock','grid',12],['status','grid',2],['scroll','grid',24],['scroll','paper',20],['motion','photo',20],['switch','mail',18]])for(let i=0;i<count;i++)fs.writeFileSync('sequences/'+mode+'-'+k+'-'+String(i).padStart(2,'0')+'.png',render('FHD',mode==='switch'?kinds[i%6]:k,i,mode))
})();
