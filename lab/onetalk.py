"""TEMPORARY. One drawn mail or chat: the lines as read, and those of the enlarged pane."""
import sys
sys.argv, ARGS = [sys.argv[0], sys.argv[2]], sys.argv
import talkpages as T
from talkpages import *
name, k = ARGS[1], float(ARGS[2]); T.META = META = {name: T.META[name]}; draw(); ocr = MultiOcr(); m = META[name]
img = Image.open(SHOTS / f"{name}@{k}.png").convert("RGB"); ocr.recognize_full(img); first = ocr.last_lines
show = lambda lines: [print("  ", [round(min(b[i] for _, b in l)) for i in (0, 1)], round(max(b[3] for _, b in l)), "".join(t for t, _ in l)) for l in lines]
print("box", [round(v * k) for v in m["box"]]); show(first)
def again(piece, box, chinese): r = ocr.words_at_once(piece, chinese); print("-- again", piece.size, box, chinese); show(r); return r
print(json.dumps(talks.read(m["app"], m["title"], first, img, tuple(int(v * k) for v in m["box"]), NOW, again), ensure_ascii=False))
