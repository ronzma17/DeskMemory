"""Only here: a window in front of another one, cutting its lines of text. What is found of them?"""
import sys; sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image, ImageDraw
from deskmemory import textlines as X
S='/tmp/lab/zh/shots/'; show=len(sys.argv)>1
for a,b,at in (('doc','chat_en',(700,120)),('answers','code',(640,60)),('news','settings',(500,200)),('wiki','comments',(760,100)),('sheet','doc',(830,150)),('code','news',(560,90)),('comments','answers',(820,140)),('readme','code',(700,60))):
    img=Image.open(S+a+'.png').convert('RGB'); top=Image.open(S+b+'.png').convert('RGB').crop((300,60,1300,860)); base,_=X.find(img); img.paste(top,at); lines,pics=X.find(img)
    x0,y0=at; seen=[q for q in base if q[0]<x0-30 and y0<(q[1]+q[3])/2<y0+800]; cut=[q for q in seen if q[2]>x0]
    ok=lambda q:any(l[0]<=q[0]+6 and l[2]>=min(q[2],x0)-8 and abs(l[1]-q[1])<=3 and abs(l[3]-q[3])<=3 for l in lines)
    print(f"{a:<9} under {b:<9} {len(seen)} lines beside it, {sum(map(ok,seen))} found whole; of the {len(cut)} that go under it {sum(map(ok,cut))}; pictures {[(p[2]-p[0],p[3]-p[1]) for p in pics][:6]}")
    if show and a==sys.argv[1]:
        d=ImageDraw.Draw(img); [d.rectangle(q,outline=(255,0,0)) for q in lines]; [d.rectangle(q,outline=(0,200,0),width=2) for q in pics]; img.crop((0,0,1500,1000)).save('/tmp/lab/zh/look.png')
