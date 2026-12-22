import sys, time, random
sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image, ImageDraw
from deskmemory import textlines as X
def t(name,img):
    a=time.perf_counter(); l,p=X.find(img); b=time.perf_counter(); n=[X._cut(img.crop((max(0,q[0]-3),max(0,q[1]-2),min(img.width,q[2]+3),min(img.height,q[3]+2)))) for q in l]; c=time.perf_counter()
    print(f"{name:<34} find {1000*(b-a):6.0f} ms, cut {1000*(c-b):6.0f} ms; {len(l)} lines ({sum(x is None for x in n)} without a plain background), {len(p)} pictures")
r=random.Random(1)
for size in ((1920,1080),(3840,2160)):
    w,h=size; print(size)
    t("grey noise",Image.effect_noise(size,80).convert("RGB")); t("fine noise",Image.effect_noise(size,16).convert("RGB"))
    for step in (8,16,24,40):
        i=Image.new("RGB",size,"white"); d=ImageDraw.Draw(i)
        for y in range(0,h,2):
            for x in range(0,w,step): d.point((x,y),0)
        t(f"dots every {step} px on every other row",i)
    i=Image.new("RGB",size,"white"); d=ImageDraw.Draw(i)
    for _ in range(60000): x,y=r.randrange(w),r.randrange(h); d.rectangle((x,y,x+r.randrange(2,9),y+r.randrange(1,5)),fill=tuple(r.randrange(256) for _ in range(3)))
    t("60000 small marks",i)
    i=Image.new("RGB",size,"white"); d=ImageDraw.Draw(i)
    for _ in range(6000): x,y=r.randrange(w),r.randrange(h); d.rectangle((x,y,x+r.randrange(2,40),y+r.randrange(1,20)),outline=tuple(r.randrange(256) for _ in range(3)))
    t("6000 boxes",i)
from pathlib import Path
for f in ("sheet","video","scenes","photos"):
    t(f,Image.open(f"/tmp/lab/zh/shots/{f}.png").convert("RGB"))
