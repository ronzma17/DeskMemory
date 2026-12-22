"""Only here: how many pieces have ink on their own border (cut-off letters), and what finding costs. border.py PICTURES"""
import sys, time; sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image, ImageChops, ImageDraw
from deskmemory import textlines as X
show='-v' in sys.argv; files=[f for f in sys.argv[1:] if f!='-v']; S=[0]*5; worst=[]
for f in files:
    img=Image.open(f).convert('RGB'); t=min((lambda a:(X.find(img),time.perf_counter()-a)[1])(time.perf_counter()) for _ in range(3)); lines,pics=X.find(img); n=[0]*4
    for x0,y0,x1,y1 in lines:
        b=max(0,x0-3),max(0,y0-2),min(img.width,x1+3),min(img.height,y1+2); p=img.crop(b); color,share=X._paper(p)
        if share<=X.PLAIN: continue
        d=ImageChops.difference(p,Image.new('RGB',p.size,color)).convert('L').point([0]*40+[255]*216); w,h=p.size
        for i,e in enumerate(((0,0,1,h),(0,0,w,1),(w-1,0,w,h),(0,h-1,w,h))):
            q=d.crop(e); full=sum(q.histogram()[255:])
            if 0<full<.5*max(q.size): n[i]+=1; worst.append((f.split('/')[-1],'left top right bottom'.split()[i],b))
    print(f"{f.split('/')[-1]:<28}{len(lines):>4} lines {len(pics):>3} pictures {1000*t:5.0f} ms  cut at left {n[0]}, top {n[1]}, right {n[2]}, bottom {n[3]}"); S=[a+b for a,b in zip(S,[len(lines),*n])]
print('all',S)
if show: [print(*w) for w in worst[:80]]
