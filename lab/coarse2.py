"""Only here: every line of large letters that find() takes from the smaller picture."""
import sys, glob; sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image, ImageDraw
from deskmemory import textlines as X
real=X._one_line; seen=[]
def spy(p):
    r=real(p); seen.append((r,p)); return r
X._one_line=spy; got=[]
for f in sorted(glob.glob('/tmp/lab/zh/shots/*.png')+glob.glob('/tmp/lab/zh/win/*@*.webp')):
    if 'sheet-' in f: continue
    seen.clear(); X.find(Image.open(f).convert('RGB')); got+=[(r,f.split('/')[-1],p) for r,p in seen]
print('asked',len(got),'accepted',sum(r for r,*_ in got))
want=sys.argv[1]=='yes'; o=Image.new('RGB',(1900,2400),'#fff'); d=ImageDraw.Draw(o); x=y=4
for r,f,p in got:
    if r!=want: continue
    k=min(1,34/p.height); q=p.resize((max(1,int(p.width*k)),max(1,int(p.height*k)))); q=q.crop((0,0,min(q.width,300),q.height))
    if x+max(q.width,96)>1900: x=4; y+=50
    if y>2350: break
    o.paste(q,(x,y+12)); d.text((x,y),f[:16],fill='red'); x+=max(q.width,96)+8
o.crop((0,0,1900,min(2400,y+52))).save('/tmp/lab/zh/look.png')
