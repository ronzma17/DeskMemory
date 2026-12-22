"""Only here: what the packed sheets look like for the real pictures."""
import sys, asyncio
sys.path[:0]=['/tmp/lab/zh','/home/claude/deskmemory']
from PIL import Image
import textlines as T
for f in sys.argv[1:]:
    img=Image.open(f).convert('RGB'); out=[]
    async def none(c): out.append(c); return []
    lines,big=T.find(img); o=T.Once(none); asyncio.run(o(img,[b for b in lines if (c:=T.cut(img,b)) and c[0][3]>.3])); print(f,len(lines),[c.size for c in out])
    for i,c in enumerate(out): c.save(f.rsplit('/',1)[0]+'/sheet-'+f.rsplit('/',1)[1].replace('.webp',f'-{i}.png'))
