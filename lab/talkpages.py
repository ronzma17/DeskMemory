"""TEMPORARY (branch lab/windows-ocr only): the drawn mail and chat pages in Edge, read by Windows."""
import json, sys, tempfile, time
from collections import Counter
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image
from deskmemory import talks
from deskmemory.ocr import MultiOcr
from deskmemory.store import Store
HERE = Path(__file__).resolve().parent / "pages"; META = json.loads((HERE / "meta.json").read_text("utf8")); SHOTS = Path("D:/shots") if Path("D:/").exists() else Path(tempfile.mkdtemp())
SCALES = [float(a) for a in sys.argv[1:]] or [1, 1.5]
NOW = datetime(2026, 12, 21, 16, 5).timestamp()

def draw():
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        for k in SCALES:
            page = b.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=k).new_page()
            for name in META:
                page.goto((HERE / f"{name}.html").as_uri()); page.screenshot(path=str(SHOTS / f"{name}@{k}.png"))
        b.close()

def judge(m, r):
    s = Store(Path(tempfile.mkdtemp()) / "t.db", bytes(32)); cid = s.add(ts=NOW, image_path="", dhash="1", app=m["app"], window_title=m["title"], size=(1, 1), text="x")
    if r: talks.keep(s, cid, r)
    later = 5 * 86400 if m["want"] == "chase" else 5 * 3600
    w = talks.waiting(s, NOW + later); s.close()
    return w[0]["kind"] if w else ""

if __name__ == "__main__":
    t = time.time(); draw(); print(f"drew {len(META) * len(SCALES)} pages in {time.time() - t:.0f} s", flush=True)
    ocr = MultiOcr(); print("languages:", ocr.languages, flush=True)
    first = {}
    for k in SCALES:
        for name in META:
            img = Image.open(SHOTS / f"{name}@{k}.png").convert("RGB"); ocr.recognize_full(img); first[name, k] = ocr.last_lines
        for at in (28, 0):
            talks.READ_AT = at; talks._Look.seen.clear(); talks._Look.areas.clear(); right, notes, asked, took = 0, [], Counter(), []; want = found = none = extra = 0
            def again(piece, box, chinese): asked["area" if chinese is not None or piece.height > 700 else "small"] += 1; return ocr.words_at_once(piece, chinese)
            for name, m in META.items():
                img = Image.open(SHOTS / f"{name}@{k}.png").convert("RGB"); t1 = time.perf_counter()
                r = talks.read(m["app"], m["title"], first[name, k], img, tuple(int(v * k) for v in m["box"]), NOW, again); took.append(time.perf_counter() - t1)
                if m.get("skip"): ok = r is None
                else: ok = bool(r) and bool(r["m"]) and (not m.get("last") or r["m"][-1][0] == m["last"]) and (not m["who"] or talks.alike(r["w"], m["who"], .6)) and bool(r.get("a")) == bool(m.get("done")) and (r["k"] == "mail" or bool(r["g"]) == bool(m.get("group")))
                kind = judge(m, r); right += ok
                if m["want"]: want += 1; found += kind == m["want"]
                else: none += 1; extra += bool(kind)
                if not ok or (kind != m["want"]): notes.append(f"  {'' if ok else 'MISREAD '}{name}: wanted {m.get('who')!r} {m.get('last')!r} {m['want'] or '-'}, to the AI {kind or '-'}; {json.dumps(r, ensure_ascii=False)[:330]}")
            took.sort(); print(f"\n{k} {'without enlarging the pane' if not at else 'with the pane enlarged'}: {right} of {len(META)} read right; {found} of {want} that should be reach the AI, {extra} of {none} others too; {1000 * sum(took) / len(took):.0f} ms per page (longest {1000 * took[-1]:.0f}), {asked['area']} areas, {asked['small']} small ones", flush=True)
            print("\n".join(notes), flush=True)
