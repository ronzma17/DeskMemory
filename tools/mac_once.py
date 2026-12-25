"""Temporary, on this branch only: how long DeskMemory's windows take to appear on one of GitHub's throwaway Macs.
Made-up data, no real server. Runs from the source, with the same Python for everything."""
import io
import os
import random
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "benchmarks" / "office-day")]
import psutil
import Quartz
from PIL import Image

TEMP = Path(os.environ["RUNNER_TEMP"])
OPTION = Quartz.kCGEventFlagMaskAlternate


def say(*words):
    print(*words, flush=True)


def history(folder, screens=1800):
    import screens as S
    from deskmemory import clipboard, consent, privacy, web
    from deskmemory.crypto import load_key, write_encrypted
    from deskmemory.store import Store
    folder.mkdir(parents=True)
    key, r, began = load_key(folder), random.Random(5), time.time()
    store = Store(folder / "screenmemory.db")
    store.redact_enabled = False
    picture = io.BytesIO()
    Image.effect_noise((1600, 900), 40).convert("RGB").save(picture, "JPEG", quality=70)
    kinds = list(S.APPS)
    for n in range(screens):
        ts = began - (2 - n // 900) * 86400 + (n % 900) * 30
        kind, doc, top = r.choice(kinds), r.randrange(60), r.randrange(180)
        rows = S.document(kind if kind in ("excel", "mail", "code", "chat") else "word", doc)
        lines = [" ".join(map(str, x)) if isinstance(x, tuple) else str(x) for x in rows[top:top + 45]]
        store.add_copied(ts=ts, image_path="", dhash=str(n), app=S.APPS[kind], window_title=f"{kind} {doc} - Demo",
                         size=(1600, 900), lines=lines, ocr_ms=300)
    store.conn.commit()
    store.pack_links()
    api = web.Api(store, folder)
    api.set_flag({"name": "welcomed", "on": True})
    store.close()
    s = privacy.load_settings(folder)
    s.ui_lang, s.theme, s.skip_login, s.ai_relay_url = "zh-Hans", "light", True, "http://127.0.0.1:9"
    privacy.save_settings(folder, s)
    consent.configure(folder, True)
    h = clipboard.History(folder / "clipboard.db", key)
    for i in range(100):
        h.add("Safari", "text", " ".join(r.choice(("invoice", "vessel", "订单", "提单", "please")) for _ in range(r.randint(3, 120))) + f" {i}", ts=began - 9000 + i)
    h.set_history(True, False)
    h.db.close()
    (folder / "clipboard.enabled").write_text("1")
    say(f"-- history: {screens} screens, {(folder / 'screenmemory.db').stat().st_size / 1e6:.1f} MB, made in {time.time() - began:.0f} s")


def shown():
    found = {}
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or ():
        b = w["kCGWindowBounds"]
        if b["Width"] > 120 and b["Height"] > 45 and w.get("kCGWindowAlpha", 1) > .05:
            found[int(w["kCGWindowNumber"])] = (int(w["kCGWindowOwnerPID"]), str(w.get("kCGWindowOwnerName")),
                                                tuple(int(b[k]) for k in ("X", "Y", "Width", "Height")), int(w["kCGWindowLayer"]))
    return found


class Camera:
    """What is on the screen, if this Mac lets us look."""
    def __init__(self):
        import mss
        self.mss = mss.mss()
        self.area = self.mss.monitors[1]

    def small(self):
        s = self.mss.grab(self.area)
        im = Image.frombuffer("RGB", s.size, s.raw, "raw", "BGRX", 0, 1)
        return im.resize((320, 200), Image.NEAREST), im


def unlike(a, b):
    from PIL import ImageChops
    d = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 14 else 0)
    return 100 * d.histogram()[255] / (d.width * d.height)


def steps(folder, since):
    f = folder / "steps.log"
    out = []
    for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else ():
        at, pid, what = line.split(" ", 2)
        if float(at) >= since - .02:
            out.append((round((float(at) - since) * 1000), what))
    return out


def watch(label, trigger, seconds=8.0, quiet=1.4, picture=False):
    cam, before = Camera(), set(shown())
    pids = set(psutil.pids())
    frames, new, wall, t0 = [], {}, time.time(), time.perf_counter()
    trigger()
    big, moved, last, keep = None, 0, None, None
    while time.perf_counter() - t0 < seconds:
        if new and time.perf_counter() - t0 > max(moved + quiet, 1.5):
            break
        now = shown()
        at = time.perf_counter() - t0
        for h, info in now.items():
            if h not in before and h not in new:
                new[h] = (at, info)
        im, full = cam.small()
        at = time.perf_counter() - t0
        if big is None or unlike(im, big) > .5:
            big, moved = im, at
        if im.tobytes() != last:
            frames.append((at, im))
            last, keep = im.tobytes(), full if picture else None
    end = frames[-1][1]
    diffs = [(at, unlike(im, end)) for at, im in frames]
    settled = next((at for i, (at, d) in enumerate(diffs) if all(x < 1.5 for _, x in diffs[i:])), None)
    visible = min((at for at, _ in new.values()), default=None)
    born = [psutil.Process(p).create_time() for p in set(psutil.pids()) - pids if psutil.pid_exists(p)]
    ms = lambda x: None if x is None else round(x * 1000)          # noqa: E731
    say(f"   {label}: window visible {ms(visible)} ms, looks final {ms(settled)} ms | new {[(ms(at), i[1], i[2], i[3]) for at, i in new.values()]}"
        f" | a program began at {[ms(b - wall) for b in sorted(born)][:3]} | screen {[(ms(at), round(d, 1)) for at, d in diffs if d > .3][:12]} ({diffs[0][1]:.0f}% different at the start, {len(frames)} frames)")
    if picture and keep:
        import base64
        out = io.BytesIO()
        keep.convert("RGB").resize((960, 600), Image.BILINEAR).save(out, "JPEG", quality=55)
        text = base64.b64encode(out.getvalue()).decode()
        for i in range(0, len(text), 4000):
            say(f"@@{label.replace(' ', '_')}@@{text[i:i + 4000]}")
    return dict(visible=ms(visible), settled=ms(settled), wall=wall, windows=new)


def press(code, flags=OPTION):
    for down in (True, False):
        e = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(e, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
        time.sleep(.01)


def end(result):
    """End the program of those windows, and wait."""
    for pid in {i[0] for _, i in result["windows"].values()}:
        try:
            p = psutil.Process(pid)
            if "window" in p.cmdline() or any("mac_snip" in x for x in p.cmdline()):
                p.terminate()
                p.wait(8)
        except psutil.Error as e:
            say("   (", type(e).__name__, ")")
    time.sleep(1.5)


def med(rows, key):
    v = [r[key] for r in rows if r[key] is not None]
    return round(statistics.median(v)) if v else None


def main():
    folder = TEMP / "mac-data"
    say("######## macOS", os.uname().machine, "cores:", psutil.cpu_count(), "memory:", round(psutil.virtual_memory().total / 1e9), "GB")
    history(folder)
    env = {**os.environ, "DESKMEMORY_HOME": str(folder), "DM_FAST": "log"}
    tray = []

    def many(name, trigger, n, close, what=5):
        rows = []
        for i in range(n):
            r = watch(f"{name} {i + 1}", trigger, picture=i == 1)
            if i < 2:
                say("      steps:", steps(folder, r["wall"])[:12])
            rows.append(r)
            close(r)
        say(f"   => {name}: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")

    def start():
        tray.append(subprocess.Popen([sys.executable, "-m", "deskmemory", "tray"], env=env, cwd=str(ROOT)))
    first = watch("first start", start, 20, quiet=2, picture=True)
    say("      steps:", steps(folder, first["wall"]))
    time.sleep(3)

    def memory(label):
        rows = []
        for p in [psutil.Process(tray[0].pid), *psutil.Process(tray[0].pid).children(recursive=True)]:
            try:
                rows.append((round(p.memory_full_info().uss / 1e6), " ".join(p.cmdline()[1:4])[-40:]))
            except psutil.Error:
                pass
        say(f"   memory, {label}:", rows)
    memory("window open")
    end(first)
    time.sleep(6)
    memory("window closed")

    def ring():
        (folder / "tray.show").touch()
    for name, trigger, n, close in (
            ("open the app (its bell is looked at every 0.4 s)", ring, 6, end),
            ("quick search, window closed", lambda: press(46), 4, end),
            ("clipboard", lambda: press(9), 6, end),
            ("screenshot", lambda: press(50), 6, lambda r: (press(53, 0), time.sleep(1.5), end(r)))):
        say(f"== {name}")
        try:
            many(name, trigger, n, close)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
    tray[0].terminate()
    log = folder / "deskmemory.log"
    say("log:", log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.exists() else "none")


if __name__ == "__main__":
    main()
