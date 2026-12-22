"""TEMPORARY. What does the Chinese engine see on English screens? Too much of it, and it would run for three days for nothing."""
import way2 as W
from way2 import *
from deskmemory.ocr import MultiOcr
c = sys.argv[1].replace("_", " "); names = [n for n in PAGES if n in ("english", "office_en", "chat_en", "code_en")]; W.PAGES = {n: PAGES[n] for n in PAGES}
truth = draw([c]); names += [n for n in PAGES if n.startswith("c_") and not any(bits(l)[0] for _, l, _ in truth[n, c])]; m = MultiOcr()
for n in names:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); before = read(zh, img)[0]; m.forget(); now = m.recognize_full(img, ["zh-Hans-CN"])[0]; f = lambda t: re.findall(r"[\u3400-\u9fff]+", t); from deskmemory.ocr import chinese_in
    print(f"{chinese_in(before):>3}{chinese_in(now):>4} {n:<18} before {sum(map(len, f(before))):>3}: {' '.join(f(before))[:70]:<72} now {sum(map(len, f(now))):>3}: {' '.join(f(now))[:90]}")
