import sys, time, asyncio, io
sys.path[:0]=['/tmp/lab/zh','/home/claude/deskmemory']
from PIL import Image
import textlines as T
class E(Exception): pass
async def none(c): sizes.append(c.size); return []
for n in sys.argv[1:] or ('admin','sheet','news','code','calendar','shop','wiki','comments'):
    img=Image.open(f'shots/{n}.png').convert('RGB'); sizes=[]; T.SEEN.clear(); t=time.perf_counter(); lines,pics=T.find(img); t1=time.perf_counter(); o=T.Once(none); asyncio.run(o(img,lines)); t2=time.perf_counter(); asyncio.run(o(img,lines)); t3=time.perf_counter()
    print(f"{n:<10} {len(lines)} lines, {len(pics)} pictures: find {1000*(t1-t):.0f} ms, cut+show+pack {1000*(t2-t1):.0f} ms, all known {1000*(t3-t2):.0f} ms, sheets {sizes}")
