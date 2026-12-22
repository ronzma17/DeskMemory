"""TEMPORARY. The rows of one drawn mail, as talks.py sees them."""
import sys
sys.argv, ARGS = [sys.argv[0], sys.argv[2]], sys.argv
import talkpages as T
from talkpages import *
name, k = ARGS[1], float(ARGS[2]); T.META = META = {name: T.META[name]}; draw(); ocr = MultiOcr(); m = META[name]
img = Image.open(SHOTS / f"{name}@{k}.png").convert("RGB"); ocr.recognize_full(img); first = ocr.last_lines; real = talks._rows
def rows(runs):
    r = real(runs)
    for row in r: print("   row", [(t.text, round(t.x0), round(t.y0), round(t.x1), round(t.y1), round(t.h)) for t in row])
    return r
talks._rows = rows
def again(piece, box, chinese):
    r = ocr.words_at_once(piece, chinese); print("-- again", piece.size, box, chinese)
    for l in r[:9] + r[-3:]: print("     ", [(t, round(b[0]), round(b[1]), round(b[2]), round(b[3])) for t, b in l][:16])
    return r
print(json.dumps(talks.read(m["app"], m["title"], first, img, tuple(int(v * k) for v in m["box"]), NOW, again), ensure_ascii=False))
