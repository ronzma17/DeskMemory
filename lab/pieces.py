"""TEMPORARY. Some pages: the picture itself (base64 in the log) and what every piece was read as, both ways."""
import base64, io
import way2 as W
from way2 import *
from deskmemory import textlines as X
c = sys.argv[1].replace("_", " "); only = sys.argv[2].split(","); W.PAGES = {n: f for n, f in PAGES.items() if n in only}; W.draw([c])
class R(X.Reader):
    async def _sheet(self, pieces, way):
        got = await super()._sheet(pieces, way)
        for (p, at, color, tall), lines in zip(pieces, got): print("     ", way, f"{tall} high {p.size}", " / ".join("".join(t for t, _ in l) for l in lines)[:120])
        return got
for n in W.PAGES:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); print("==", n, c); r = R(zh); asyncio.run(r.read(img)); print("usual", r.usual)
    b = io.BytesIO(); img.save(b, "WEBP", lossless=True); print(f"PIC {n}@{sys.argv[1]} {base64.b64encode(b.getvalue()).decode()}")
