"""Temporary, on this branch only: how long DeskMemory's windows take to appear on one of GitHub's throwaway Macs.
Made-up data, no real server. Runs from the source, with the same Python for everything."""
import io
import os
import random
import statistics
import shutil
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


def footprint(tray, before):
    """Real memory of our programs, as the Activity Monitor shows it (the browser engine's parts too)."""
    ours = {p.pid for p in [tray, *tray.children(recursive=True)]}
    engine = {p.pid for p in psutil.process_iter(["name"]) if "com.apple.WebKit" in (p.info["name"] or "")} - before
    rows, total = [], 0
    for pid in sorted(ours | engine):
        out = subprocess.run(["sudo", "vmmap", "--summary", str(pid)], capture_output=True, text=True, errors="replace").stdout
        for line in out.splitlines():
            if line.startswith("Physical footprint:"):
                text = line.split(":")[1].strip()
                size = float(text[:-1]) * {"K": .001, "M": 1, "G": 1000}[text[-1]]
                total += size
                try:
                    p = psutil.Process(pid)
                    name = p.name() if pid in engine else " ".join(p.cmdline()[1:4])[-40:]
                except psutil.Error:
                    name = "?"
                rows.append((round(size), name))
    return round(total), rows


def wait_for(folder, text, since, seconds=30):
    t = time.time()
    while time.time() - t < seconds:
        if any(text in what for _, what in steps(folder, since)):
            return round(time.time() - since, 1)
        time.sleep(.1)
    say("   (never saw:", text, ")")


def click(x, y):
    for kind in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft))
        time.sleep(.03)


def closed_and_again(source):
    """As it is now: the window closed with its red button, and asked for again at once."""
    say("== closed and opened again, as it is now")
    folder = TEMP / "mac-data-now"
    shutil.copytree(source, folder)
    env = {**os.environ, "DESKMEMORY_HOME": str(folder), "DM_FAST": "log"}
    tray = []
    first = watch("first start", lambda: tray.append(subprocess.Popen([sys.executable, "-m", "deskmemory", "tray"], env=env, cwd=str(ROOT))), 20, quiet=2)
    time.sleep(6)

    def red(result):
        """Click the red button. How long until the window is gone, until its program has ended."""
        h, (_, info) = next(iter(result["windows"].items()))
        x, y = shown().get(h, info)[2][:2]
        t = time.monotonic()
        click(x + 13, y + 16)
        gone = None
        while time.monotonic() - t < 12:
            if gone is None and h not in shown():
                gone = time.monotonic() - t
                yield round(gone * 1000)
            if gone is not None and not psutil.pid_exists(info[0]):
                break
            time.sleep(.02)
        yield round((time.monotonic() - t) * 1000) if gone is not None else "still there"
    say("   the window is gone after, its program has ended after (ms):", list(red(first)))
    time.sleep(2)
    for gap in (.3, 1.2, .3, 1.2):
        a = watch(f"quick search, to close it again ({gap})", lambda: press(46))
        time.sleep(1)
        closing = red(a)
        gone = next(closing)
        time.sleep(gap)
        r = watch(f"quick search, {gap} s after closing", lambda: press(46), 7)
        say(f"   => asked again {gap} s after closing (gone after {gone} ms): {'nothing opens' if not r['windows'] else str(r['visible']) + ' ms'}")
        time.sleep(1)
        if r["windows"]:
            say("   the window is gone after, its program has ended after (ms):", list(red(r)))
        time.sleep(3)
    tray[0].terminate()
    tray[0].wait(20)
    time.sleep(2)


def main():
    folder = TEMP / "mac-data"
    say("######## macOS", os.uname().machine, "cores:", psutil.cpu_count(), "memory:", round(psutil.virtual_memory().total / 1e9), "GB")
    history(folder)
    try:
        closed_and_again(folder)
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
    before = {p.pid for p in psutil.process_iter(["name"]) if "com.apple.WebKit" in (p.info["name"] or "")}
    env = {**os.environ, "DESKMEMORY_HOME": str(folder), "DM_FAST": "log,spare"}
    tray = []

    def many(name, trigger, n, close, ready=None):
        rows = []
        for i in range(n):
            r = watch(f"{name} {i + 1}", trigger, picture=i == 1)
            if i < 3:
                say("      steps:", steps(folder, r["wall"])[:12])
            rows.append(r)
            t = time.time()
            close(r)
            if ready:
                say("      ready again after", wait_for(folder, ready, t), "s")
                time.sleep(1.5)
        say(f"   => {name}: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")

    def start():
        tray.append(subprocess.Popen([sys.executable, "-m", "deskmemory", "tray"], env=env, cwd=str(ROOT)))
    first = watch("first start", start, 20, quiet=2, picture=True)
    say("      steps:", steps(folder, first["wall"]))
    top = psutil.Process(tray[0].pid)
    wait_for(folder, "snip: waiting", first["wall"])
    wait_for(folder, "panel: page loaded, waiting", first["wall"])
    time.sleep(3)
    say("   memory, window open, the clipboard and the screenshot ready:", footprint(top, before))
    t = time.time()
    end(first)
    say("   a window is ready again", wait_for(folder, "spare: ready", t), "s after closing it")
    time.sleep(8)
    say("   memory, window closed, everything ready:", footprint(top, before))
    busy = {p: p.cpu_times() for p in [top, *top.children(recursive=True)]}
    time.sleep(20)
    say("   work while idle, 20 s:", [(round(p.cpu_times().user + p.cpu_times().system - c.user - c.system, 2), " ".join(p.cmdline()[1:4])[-30:]) for p, c in busy.items() if p.is_running()])

    def ring():
        (folder / "tray.show").touch()

    def hide(r):
        press(9)
        time.sleep(1.5)
        if any(h in shown() for h in r["windows"]):
            say("   (still there)")
    for name, trigger, n, close, ready in (
            ("clipboard", lambda: press(9), 6, hide, None),
            ("screenshot", lambda: press(50), 6, lambda r: press(53, 0), "snip: waiting"),
            ("open the app (its bell is looked at every 0.4 s)", ring, 5, end, "spare: ready"),
            ("quick search, window closed", lambda: press(46), 4, end, "spare: ready")):
        say(f"== {name}")
        try:
            many(name, trigger, n, close, ready)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
    say("== after a minute of rest")
    time.sleep(60)
    r = watch("clipboard after a minute", lambda: press(9))
    say("      steps:", steps(folder, r["wall"]))
    hide(r)
    r = watch("open the app after a minute", ring)
    say("      steps:", steps(folder, r["wall"]))
    tray[0].terminate()
    log = folder / "deskmemory.log"
    say("log:", log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.exists() else "none")


if __name__ == "__main__":
    main()
