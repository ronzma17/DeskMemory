"""Measure warm full local text search over many matching lines per screen."""
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
sys.path.insert(0, str(Path.cwd()))
from deskmemory.store import Store

def measure(store, count):
    # Repeated menu and column labels. Use the actual schema and indexes.
    store.add(ts=0, image_path="", app="Demo", window_title="Panel", dhash="0",
              size=(1920, 1080), text="\n".join(f"Total {j} pending" for j in range(count)))
    cols = "ts,image_path,app,window_title,dhash,width,height"
    with store.conn:
        store.conn.executemany(f"INSERT INTO captures ({cols}) VALUES(?,?,?,?,?,?,?)", (
            (i*5, "" if i%4 else f"shots/synthetic/{i}.webp.enc","Demo", "Demo"+"x"*124,"0",1920,1080)
            for i in range(1,8000)))
        store.conn.execute("INSERT INTO links (line_id,capture_id) SELECT l.id,c.id FROM lines l CROSS JOIN captures c WHERE c.id>1")
    store.pack_links()
    times=[]
    for i in range(12):
        start=time.perf_counter()
        hits=store.search("Total",limit=50)
        times.append((time.perf_counter()-start)*1000)
        assert len(hits)==50 and all("[Total]" in h.snippet for h in hits)
        assert all(h.frames == 121 for h in hits)
    return dict(lines=count, captures=8000, median_ms=round(statistics.median(times[2:]),3), times_ms=[round(t,3) for t in times[2:]])
results=[]
for n in (1,3,10):
    with tempfile.TemporaryDirectory() as tmp:
        db=Store(Path(tmp)/'bench.db',bytes(range(32)))
        try:
            results.append(measure(db,n))
        finally:
            db.close()
print(json.dumps(results,indent=2))
