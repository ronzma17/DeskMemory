// Extra test cases outside the initial six scenes. Use the same public test photos.
const {createCanvas,loadImage}=require('@napi-rs/canvas'), fs=require('fs'),{execFileSync}=require('child_process');
const photos=execFileSync(process.env.PYTHON||'python',['-c',"import sklearn,pathlib;print(pathlib.Path(sklearn.__file__).parent/'datasets'/'images')"],{encoding:'utf8'}).trim();
let seed=183674;function rng(){seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296;}
(async()=>{fs.mkdirSync('stress',{recursive:true});
let im=await loadImage(photos+'/flower.jpg'), city=await loadImage(photos+'/china.jpg'),base=await loadImage('fixtures/FHD-grid.png');
for(let kind of ['gradient','dither','scan','dark','symbols','thumbs','overlay','multiphoto']){
 const W=1920,H=1080,B=880,canvas=createCanvas(W,H),c=canvas.getContext('2d');
 const bg=kind==='dark'?'#202020':'white';c.fillStyle=bg;c.fillRect(0,0,W,H);
 if(kind==='gradient'){let g=c.createLinearGradient(0,0,1600,850);g.addColorStop(0,'#f0fcff');g.addColorStop(.6,'#e8dded');g.addColorStop(1,'#b2d8e1');c.fillStyle=g;c.fillRect(0,0,W,B)}
 if(kind==='dither'){let a=c.createImageData(W,B);for(let i=0;i<a.data.length;i+=4){let v=251+Math.floor(rng()*5);a.data.set([v,v,v,255],i)}c.putImageData(a,0,0)}
 if(kind==='overlay'||kind==='multiphoto')for(let j=0;j<3;j++)for(let i=0;i<3;i++)c.drawImage((i+j)%2?im:city,i*640,j*427)
 if(kind!=='multiphoto')for(let j=0;j<36;j++){
   let y=24*j+22;
   for(let x=15;x<1850;x+=590){
    let z=String(Math.floor(100000+rng()*899999));
    let str=kind==='symbols'?Array.from({length:35},()=>String.fromCharCode(0x4e00+Math.floor(rng()*6000))).join(''):'Reference No. '+z+'    待付款  USD '+z.slice(1,4)+'.'+z.slice(4)+'    部门审核中    2026-12-20';
    c.font='14px "Liberation Sans","Noto Sans CJK SC"';
    if(kind==='overlay'){c.fillStyle='rgba(0,0,0,.5)';c.fillRect(x,y-16,452,19)}
    c.fillStyle=['dark','overlay'].includes(kind)?(j%3===0?'#82dbff':'white'):(j%3===0?'#2466b2':'#182431');c.fillText(str,x,y)
   }
 }
 if(kind==='thumbs')for(let j=0;j<9;j++)c.drawImage(j%2?im:city,1000,16+j*96,114,76)
 if(kind==='scan')c.drawImage(await loadImage(canvas.toBuffer('image/jpeg',84)),0,0)
 c.drawImage(base,0,B,1920,200,0,B,1920,200);
 fs.writeFileSync('stress/FHD-'+kind+'.png',canvas.toBuffer('image/png'));
}
})();
