"""Only here: every candidate for a line of large letters, with the number of strokes per pixel of width, as a picture to look at."""
import sys, glob; sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image, ImageChops, ImageDraw
from deskmemory import textlines as X
got=[]
for f in sorted(glob.glob('/tmp/lab/zh/shots/*.png')+glob.glob('/tmp/lab/zh/win/*@*.webp')):
    if 'sheet-' in f: continue
    img=Image.open(f).convert('RGB'); g=img.convert('L')
    for x0,y0,x1,y1 in X._edges(g.reduce(3))[0]:
        box=max(0,3*x0-6),max(0,3*y0-4),min(img.width,3*x1+6),min(img.height,3*y1+4)
        if box[3]-box[1]<30: continue
        p=img.crop(box); color,share=X._paper(p)
        if share<=X.PLAIN: continue
        ink=ImageChops.difference(p,Image.new('RGB',p.size,color)).convert('L').point([0]*40+[255]*216); runs=wide=0; ok=X._one_line(p)
        for a,c,b,d,n in X._parts(ink,6):
            if n<.8*(b-a)*(d-c): q=ink.crop((a,0,b,p.height)); runs+=q.tobytes().count(b'\xff\x00'); wide+=b-a
        if wide: got.append((runs/wide,ok,f.split('/')[-1],box,p))
got.sort(key=lambda v:v[0]); print(len(got),'candidates;', 'accepted now', sum(v[1] for v in got)); import collections
H=collections.Counter((round(2*v[0])/2,v[1]) for v in got); print(sorted(H.items()))
o=Image.new('RGB',(1900,2000),'#fff'); d=ImageDraw.Draw(o); x=y=4; tall=0
for r,ok,f,box,p in got:
    if not ok: continue
    if tall and r<float(sys.argv[1]): pass
    if r<float(sys.argv[1]): continue
    k=min(1,40/p.height); q=p.resize((max(1,int(p.width*k)),max(1,int(p.height*k)))); q=q.crop((0,0,min(q.width,440),q.height))
    if x+q.width+40>1900: x=4; y+=58
    if y>1940: break
    o.paste(q,(x,y+12)); d.text((x,y),f'{r:.1f} {f[:22]}',fill='red'); x+=max(q.width,130)+10
o.crop((0,0,1900,min(2000,y+60))).save('/tmp/lab/zh/look.png')
