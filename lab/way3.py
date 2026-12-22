"""TEMPORARY. Which ways of showing a line complement each other?"""
from itertools import combinations
import way2 as W
from way2 import *
c = sys.argv[1].replace("_", " "); k = CONFIGS[c][2]; names = [n for n in PAGES if n != "english" and not n.startswith("c_a_") ]
truth = draw([c]); SINGLE = {f"{at}/{g}": dict(ways=((at, g),)) for at in (22, 25, 28, 32, 36) for g in (1.0, .7, .5)}
total, now, whole, found, cpu, misses, english, eng_all = 0, 0, 0, {}, Counter(), 0, Counter(), 0; union1 = Counter(); per = {}
for n in names:
    img = Image.open(SHOTS / f"{n}@{c}.png").convert("RGB"); want, wante = Counter(), Counter()
    for size, line, rects in truth[n, c]: a, b = bits(line); want += a; wante += b
    with Timer() as t: e_text, e_lines = read(en, img)
    cpu["English 1x"] += t.cpu
    with Timer() as t: z_text, z_lines = read(zh, img)
    cpu["Chinese 1x"] += t.cpu; have = bits(e_text + "\n" + z_text); a = sum(v for w, v in want.items() if have[0][w]); now += a; total += sum(want.values()); per[n] = [sum(want.values()), a]
    english["English 1x"] += sum(v for w, v in wante.items() if bits(e_text)[1][w]); english["now"] += sum(v for w, v in wante.items() if have[1][w]); eng_all += sum(wante.values())
    for name, o in SINGLE.items():
        T.SEEN.clear()
        with Timer() as t: lines, once, flat, rough, tall = look(img, o)
        cpu[name] += t.cpu; h = bits(text_of(lines)); s = {w for w in want if h[0][w]}; found.setdefault(name, {})[n] = s; union1[name] += sum(v for w, v in want.items() if w in s or have[0][w]); english[name] += sum(v for w, v in wante.items() if h[1][w])
    per[n].append(want)
N = len(names); print(f"{c}: {total} two-character words on {N} pages. Now {100 * now / total:.1f}%", flush=True)
score = lambda ways: sum(sum(v for w, v in per[n][2].items() if any(w in found[x][n] for x in ways)) for n in names) / total * 100
print("one way:", "; ".join(f"[{w}] {score([w]):.1f}% ({cpu[w] / N:.0f} ms, with today's {100 * union1[w] / total:.1f}%)" for w in SINGLE)); print(f"English 1x {cpu['English 1x'] / N:.0f} ms, Chinese 1x {cpu['Chinese 1x'] / N:.0f} ms")
for m in (2, 3, 4):
    best = sorted(((score(x), x) for x in combinations(SINGLE, m)), reverse=True)[:9]; print(f"{m} ways:", "; ".join(f"[{' + '.join(x)}] {s:.1f}" for s, x in best))
print("English words and numbers:", f"{eng_all};", "; ".join(f"[{w}] {100 * v / max(1, eng_all):.1f}%" for w, v in english.items()))
pair = max(combinations(SINGLE, 2), key=score); one = max(SINGLE, key=lambda w: score([w])); print(f"by page: words, now, [{one}], {pair}")
for n in names:
    if per[n][0]: print(f"   {n:<18}{per[n][0]:>6}{100 * per[n][1] / per[n][0]:>8.1f}" + "".join(f"{100 * sum(v for w, v in per[n][2].items() if any(w in found[x][n] for x in ways)) / per[n][0]:>8.1f}" for ways in ([one], pair)))
