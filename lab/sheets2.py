"""Only here: the sheets of the app's own code for pictures."""
import sys, asyncio, time
sys.path[:0]=['/home/claude/deskmemory']
from PIL import Image
from deskmemory import textlines as X
class E:
    max_dim=10000
    def __init__(self): self.got=[]
    async def read_image_async(self, img): self.got.append(img); return []
for f in sys.argv[1:]:
    img=Image.open(f).convert('RGB'); e=E(); r=X.Reader(e); t=time.perf_counter(); asyncio.run(r.read(img)); t1=time.perf_counter(); asyncio.run(r.read(img)); t2=time.perf_counter()
    name=f.split('/')[-1].rsplit('.',1)[0]; print(name, [g.size for g in e.got], f"{1000*(t1-t):.0f} ms, again {1000*(t2-t1):.0f} ms, letters {r.usual} high")
    e.got[0].save(f"/tmp/lab/zh/win/sheet-{name}-0.png")
