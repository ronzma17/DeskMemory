"""How much is new, if only the raw pixels of a line are compared, and if the cleaned letters are compared too?"""
import sys, time
sys.path[:0]=['/tmp/lab/zh','/home/claude/deskmemory','/home/claude/deskmemory/benchmarks/office-day']
import importlib.util, hashlib
from collections import Counter, OrderedDict
spec=importlib.util.spec_from_file_location('day','/home/claude/deskmemory/benchmarks/office-day/day.py'); day=importlib.util.module_from_spec(spec); sys.modules['day']=day; spec.loader.exec_module(day)
import screens, textlines as T
size,scale=day.SIZES[sys.argv[1]]; hours=float(sys.argv[2])
spans=day.workday(22,int(9*3600)); desk=screens.Desktop(size,scale); last=None; every=0; start=3*3600
raw,clean=OrderedDict(),set(); A=B=C=n=0; most=0; hist=Counter(); lens=[]
for s in spans:
    if s.end<start or s.view is None: continue
    if s.start>start+hours*3600: break
    if s.phase=='video' and s.start%15: continue
    if s.phase=='typing' and s.start-every<5: continue
    if s.view==last: continue
    last=s.view; every=s.start
    img,_=desk.render(*s.view[:5],clock=f"{9+s.start//3600:02d}:{s.start//60%60:02d}",frame=s.view.frame,unread=s.view.unread,toast=s.view.toast)
    lines,big=T.find(img); n+=1; new=0; tot=0
    for x in lines:
        x0,y0,x1,y1=max(0,x[0]-3),max(0,x[1]-2),min(img.width,x[2]+3),min(img.height,x[3]+2)
        p=img.crop((x0,y0,x1,y1)); key=hashlib.blake2b(p.tobytes()+b"%d"%p.width,digest_size=16).digest(); tot+=x[2]-x[0]
        if key not in raw:
            A+=x[2]-x[0]; new+=x[2]-x[0]
            for q in T.cut(img,x):
                if q[4] not in clean: B+=q[0].width; clean.add(q[4])
        raw[key]=n
    C+=tot; hist[min(9,int(10*new/max(1,tot)))]+=1
print(f"{sys.argv[1:]}: {n} screenshots; new by raw pixels {100*A/C:.1f}%, by cleaned letters {100*B/C:.1f}%; {len(raw)} raw lines, {len(clean)} cleaned")
print("   share of new text on a screenshot, tenths:", [hist[i] for i in range(10)])
