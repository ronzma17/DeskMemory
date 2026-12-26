"""Temporary, on this branch only: how long DeskMemory takes to appear on a real Windows, and what it leaves behind.
Made-up data, no real server. Usage: python tools/ci_once.py <folder of the program> <label>"""
import base64
import ctypes
import io
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import psutil
import win32api
import win32event
import win32gui
import win32process
from PIL import Image

TEMP = Path(os.environ["RUNNER_TEMP"])
SCRATCH = Path(os.environ["TEMP"])
RELAY = {"delay": 0.05, "asked": 0}


def say(*words):
    print(*words, flush=True)


# ---- a pretend server ---------------------------------------------------------------------
class Relay(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(RELAY["delay"])
        if self.path == "/v1/me":
            RELAY["asked"] += 1
            return self.answer(200, {"user": "fixture@example.invalid", "plan": "pro", "why": "paid", "ai": True,
                                     "models": ["m"], "all_models": {"m": {"plan": "pro", "usd_per_m_in": 1, "usd_per_m_out": 1}},
                                     "points_used": 10, "points_limit": 9000, "credits": 0, "per": "month"})
        self.answer(404, {"error": "none"})

    do_GET = do_POST


# ---- made-up history ----------------------------------------------------------------------
def history(folder, screens):
    from deskmemory import consent, privacy, web
    from deskmemory.crypto import load_key, write_encrypted
    from deskmemory.store import Store
    sys.path.insert(0, str(ROOT / "benchmarks" / "office-day"))
    import screens as S
    folder.mkdir(parents=True)
    key, r, began = load_key(folder), random.Random(5), time.time()
    store = Store(folder / "screenmemory.db")
    store.redact_enabled = False
    picture = io.BytesIO()
    Image.effect_noise((1600, 900), 40).convert("RGB").save(picture, "JPEG", quality=70)
    kinds = list(S.APPS)
    days = max(1, screens // 900)
    for n in range(screens):
        day = n // 900
        ts = began - (days - day) * 86400 + (n % 900) * 30
        kind, doc, top = r.choice(kinds), r.randrange(60), r.randrange(180)
        rows = S.document(kind if kind in ("excel", "mail", "code", "chat") else "word", doc)
        lines = [" ".join(map(str, x)) if isinstance(x, tuple) else str(x) for x in rows[top:top + 45]]
        lines += [S.phrase(r) for _ in range(6)]
        rel = ""
        if screens - n <= 60:
            day_folder = time.strftime("%Y-%m-%d", time.localtime(ts))
            rel = f"shots/{day_folder}/{time.strftime('%H%M%S', time.localtime(ts))}_000.jpg.enc"
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            write_encrypted(key, folder / rel, picture.getvalue())
        store.add_copied(ts=ts, image_path=rel, dhash=str(n), app=S.APPS[kind], window_title=f"{kind} {doc} - Demo",
                         size=(1600, 900), lines=lines, ocr_ms=300)
        if n % 200 == 199:
            store.conn.commit()
            store.pack_links()
    store.conn.commit()
    store.pack_links()
    api = web.Api(store, folder)
    api.set_flag({"name": "welcomed", "on": True})
    store.close()
    s = privacy.load_settings(folder)
    s.ui_lang, s.theme, s.skip_login = "zh-Hans", "light", True
    s.ai_relay_url = f"http://127.0.0.1:{RELAY['port']}"
    privacy.save_settings(folder, s)
    consent.configure(folder, True)
    say(f"-- history: {screens} screens, {(folder / 'screenmemory.db').stat().st_size / 1e6:.1f} MB, made in {time.time() - began:.0f} s")


def clips(folder, texts=80, pictures=20):
    from deskmemory import clipboard
    from deskmemory.crypto import load_key
    h = clipboard.History(folder / "clipboard.db", load_key(folder))
    r = random.Random(3)
    for i in range(texts):
        h.add("chrome.exe", "text", " ".join(r.choice(("invoice", "vessel", "订单", "提单", "please", "confirm")) for _ in range(r.randint(3, 120))) + f" {i}", ts=time.time() - 9000 + i)
    for i in range(pictures):
        out = io.BytesIO()
        Image.effect_noise((900, 600), 30 + i).convert("RGB").save(out, "PNG")
        h.add("snip", "image", f"900 x 600 #{i}", out.getvalue(), ts=time.time() - 9000 + 4 * i)
    h.set_history(True, False)
    n = h.db.execute("SELECT count(*), sum(length(data)) FROM clips").fetchone()
    h.db.close()
    (folder / "clipboard.enabled").write_text("1")
    say("-- clipboard:", n)


# ---- looking at the screen ----------------------------------------------------------------
def shown():
    """Visible top-level windows with an area: hwnd -> (pid, class, title, rect)."""
    found = {}

    def one(h, _):
        if win32gui.IsWindowVisible(h):
            l, t, r, b = win32gui.GetWindowRect(h)
            cloaked = ctypes.c_int()
            ctypes.windll.dwmapi.DwmGetWindowAttribute(h, 14, ctypes.byref(cloaked), 4)
            if r - l > 40 and b - t > 40 and l > -20000 and not cloaked.value:
                found[h] = (win32process.GetWindowThreadProcessId(h)[1], win32gui.GetClassName(h), (l, t, r, b))
        return True
    win32gui.EnumWindows(one, None)
    return found


class Camera:
    def __init__(self):
        import mss
        self.mss = mss.mss()
        self.area = self.mss.monitors[1]

    def small(self):
        s = self.mss.grab(self.area)
        im = Image.frombuffer("RGB", s.size, s.raw, "raw", "BGRX", 0, 1)
        return im.resize((320, 180), Image.NEAREST), im


def unlike(a, b):
    """Share of the picture that isn't the same, in %."""
    from PIL import ImageChops
    d = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 14 else 0)
    return 100 * d.histogram()[255] / (d.width * d.height)


def photo(name, im):
    out = io.BytesIO()
    im.resize((960, 540), Image.BILINEAR).save(out, "JPEG", quality=55)
    text = base64.b64encode(out.getvalue()).decode()
    for i in range(0, len(text), 4000):
        say(f"@@{name}@@{text[i:i + 4000]}")


def watch(label, trigger, seconds=6.0, wants=None, picture=False, quiet=None):
    """From the trigger to: a new window is visible, the screen looks as it will stay."""
    cam, before = Camera(), set(shown())
    frames, new, t0 = [], {}, time.perf_counter()
    wall = time.time()
    trigger()
    fired = time.perf_counter() - t0
    last = big = None
    moved = 0
    while time.perf_counter() - t0 < seconds:
        if quiet and time.perf_counter() - t0 > max(moved + quiet, 1.5) and any(wants is None or wants(i) for _, i in new.values()):
            break
        now = shown()
        at = time.perf_counter() - t0
        for h, info in now.items():
            if h not in before and h not in new:
                new[h] = (at, info)
        im, full = cam.small()
        at = time.perf_counter() - t0
        if last is None or im.tobytes() != last:
            frames.append((at, im))
            if big is None or unlike(im, big) > .5:
                big, moved = im, at
            last = im.tobytes()
            keep = full if picture else None
    end = frames[-1][1]
    diffs = [(at, unlike(im, end)) for at, im in frames]
    base = diffs[0][1]
    settled = next((at for i, (at, d) in enumerate(diffs) if all(x < 1.5 for _, x in diffs[i:])), None)
    mine = [(at, i) for at, i in new.values() if wants is None or wants(i)]
    visible = min((at for at, _ in mine), default=None)
    ms = lambda x: None if x is None else round(x * 1000)          # noqa: E731
    say(f"   {label}: window visible {ms(visible)} ms, looks final {ms(settled)} ms"
        f" | new windows {[(ms(at), i[1][:28], i[2]) for at, i in new.values()]}"
        f" | steps {[(ms(at), round(d, 1)) for at, d in diffs if d > .3][:14]} (at the start {base:.0f}% different, trigger took {ms(fired)} ms)")
    if picture and keep:
        photo(label.replace(" ", "_"), keep)
    return dict(visible=ms(visible), settled=ms(settled), wall=wall, windows=new)


CLOSING = []


def close_windows(result, wait=12):
    """Close them, and wait until their program has ended too. How long that takes: CLOSING."""
    pids = {i[0] for _, i in result["windows"].values()}
    for h in result["windows"]:
        if win32gui.IsWindow(h):
            win32gui.PostMessage(h, 0x10, 0, 0)
    t = time.monotonic()
    gone = None
    while time.monotonic() - t < wait:
        if gone is None and not any(win32gui.IsWindow(h) and win32gui.IsWindowVisible(h) for h in result["windows"]):
            gone = time.monotonic() - t
        if gone is not None and not any(psutil.pid_exists(p) for p in pids):
            CLOSING.append((round(gone * 1000), round((time.monotonic() - t) * 1000)))
            break
        time.sleep(.02)
    time.sleep(.5)


def press(vk, *mods):
    for m in mods:
        win32api.keybd_event(m, 0, 0, 0)
    win32api.keybd_event(vk, 0, 0, 0)
    win32api.keybd_event(vk, 0, 2, 0)
    for m in reversed(mods):
        win32api.keybd_event(m, 0, 2, 0)


def med(rows, key):
    v = [r[key] for r in rows if r[key] is not None]
    return round(statistics.median(v)) if v else None


# ---- the app ------------------------------------------------------------------------------
class App:
    def __init__(self, command, folder, **env):
        self.command, self.folder = command, folder
        self.env = {**os.environ, "DESKMEMORY_HOME": str(folder), **env}
        self.tray = None

    def start(self):
        self.tray = subprocess.Popen(self.command, env=self.env, cwd=str(ROOT))

    def ring(self):
        from deskmemory.instance import mutex_name
        h = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, mutex_name(self.folder, "Local\\DeskMemoryShow"))
        win32event.SetEvent(h)
        win32api.CloseHandle(h)

    def icon(self):
        subprocess.Popen(self.command, env=self.env, cwd=str(ROOT))

    def family(self):
        p = psutil.Process(self.tray.pid)
        out = [("tray", p)]
        for c in p.children(recursive=True):
            try:
                out.append((c.name(), c))
            except psutil.Error:
                pass
        return out

    def memory(self, label):
        rows, total = [], 0
        for name, p in self.family():
            try:
                m = p.memory_full_info()
                rows.append(f"{name}#{p.pid}<{p.ppid()} {m.uss / 1e6:.0f}")
                total += m.uss
            except psutil.Error:
                pass
        say(f"   memory, {label}: {total / 1e6:.0f} MB of its own in {len(rows)} programs: {'; '.join(rows)}")

    def idle(self, label, seconds=10):
        """How much each program works while nobody uses it."""
        before = {p.pid: sum(p.cpu_times()[:2]) for _, p in self.family()}
        time.sleep(seconds)
        rows = []
        for name, p in self.family():
            try:
                if p.pid in before:
                    rows.append(f"{name}#{p.pid}<{p.ppid()} {(sum(p.cpu_times()[:2]) - before[p.pid]) / seconds * 100:.1f}")
            except psutil.Error:
                pass
        say(f"   work while idle, {label} (% of one core): {'; '.join(rows)}")

    def quit(self):
        """Like Quit in the tray's menu."""
        icons = []

        def one(h, _):
            if win32gui.GetClassName(h).endswith("SystemTrayIcon") and win32process.GetWindowThreadProcessId(h)[1] == self.tray.pid:
                icons.append(h)
            return True
        win32gui.EnumWindows(one, None)
        for i in icons:
            win32gui.PostMessage(i, 0x400 + 11, 0, 0x205)
        end, menu = time.monotonic() + 8, 0
        while not menu and time.monotonic() < end:
            time.sleep(.2)
            menu = win32gui.FindWindow("#32768", None)
        time.sleep(.6)
        for key in (0x26, 0x0D) if menu else ():
            win32gui.PostMessage(menu, 0x100, key, 0)
            time.sleep(.3)
        t = time.monotonic()
        try:
            self.tray.wait(40)
            say(f"   quit from the tray's menu: {time.monotonic() - t:.1f} s")
        except subprocess.TimeoutExpired:
            say("   quitting didn't work: killed")
            for _, p in self.family():
                p.kill()
        time.sleep(3)


def leftovers():
    """Browser folders of closed windows in the temp folder."""
    found = []
    for d in SCRATCH.glob("tmp*"):
        if (d / "EBWebView").exists():
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            found.append((d.name, round(size / 1e6, 1)))
    return found


def ours(i):
    return i[1].startswith("WindowsForms")


def page_times():
    """What the page itself says about its start, through the browser's debugging port."""
    from playwright.sync_api import sync_playwright
    script = """() => { const n = performance.getEntriesByType('navigation')[0];
      return {url: location.pathname, origin: performance.timeOrigin, response: Math.round(n.responseEnd), interactive: Math.round(n.domInteractive),
        load: Math.round(n.loadEventEnd), paint: performance.getEntriesByType('paint').map(p => [p.name, Math.round(p.startTime)]),
        body: document.body.className,
        calls: performance.getEntriesByType('resource').map(r => [new URL(r.name).pathname + (new URL(r.name).searchParams.get('name') || ''), Math.round(r.startTime), Math.round(r.responseEnd)])} }"""
    out = []
    with sync_playwright() as p:
        for f in SCRATCH.glob("tmp*/EBWebView/DevToolsActivePort"):
            try:
                port = f.read_text().split()[0]
                b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=8000)
                for c in b.contexts:
                    for page in c.pages:
                        out.append(page.evaluate(script))
                b.close()
            except Exception as e:
                say("   (no debugging port:", type(e).__name__, str(e)[:100] + ")")
    return out


def session(name, work):
    say(f"== {name}")
    try:
        work()
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()


def main():
    program, label = Path(sys.argv[1]), sys.argv[2]
    exe = program / "DeskMemory.exe"
    say(f"######## {label}: {exe}")
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), "| cores:", psutil.cpu_count(), "| memory:", round(psutil.virtual_memory().total / 1e9), "GB")
    from deskmemory.appwindow import webview2_version
    from deskmemory import ask, privacy, config
    from urllib.parse import urlsplit
    hosts = Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
    real = urlsplit(config.DEFAULT_RELAY).hostname
    if real not in hosts.read_text():
        with hosts.open("a") as f:
            f.write(f"\n127.0.0.1 {real}\n")
    say("WebView2:", webview2_version())
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    files = [f for f in program.rglob("*") if f.is_file()]
    say(f"-- the program: {sum(f.stat().st_size for f in files) / 1e6:.0f} MB in {len(files)} files; the biggest:",
        [(f.name, round(f.stat().st_size / 1e6, 1)) for f in sorted(files, key=lambda f: -f.stat().st_size)[:12]])
    tag = "".join(c if c.isalnum() else "-" for c in label)
    small, big = TEMP / f"small-{tag}", TEMP / f"big-{tag}"
    history(small, 1800)

    def bare():
        rows = []
        for _ in range(6):
            t = time.perf_counter()
            subprocess.run([str(exe), "window"], env={**os.environ, "DESKMEMORY_UI_URL": "", "DESKMEMORY_HOME": str(small)})
            rows.append(round((time.perf_counter() - t) * 1000))
        say("   the window's program, started and ended without a window (ms):", rows)
    session("starting the program alone", bare)

    def plain():
        app = App([str(exe)], small)
        a = watch("first start from the icon", app.start, 14, ours, picture=True)
        time.sleep(4)
        app.memory("window open")
        close_windows(a)
        app.memory("window closed")
        rows = []
        for n in range(5):
            r = watch(f"opened from the tray {n + 1}", app.ring, 6, ours, picture=n == 0)
            rows.append(r)
            close_windows(r)
        say(f"   => from the tray: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
        rows = []
        for n in range(4):
            r = watch(f"opened by the icon again {n + 1}", app.icon, 7, ours)
            rows.append(r)
            close_windows(r)
        say(f"   => by the icon, app running: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
        rows = []
        for n in range(3):
            r = watch(f"quick search, window closed {n + 1}", lambda: press(ord("M"), 0x12), 6, ours, picture=n == 0)
            rows.append(r)
            close_windows(r)
        say(f"   => quick search, window closed: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
        a = watch("opened for the next ones", app.ring, 6, ours)
        rows = []
        for n in range(4):
            r = watch(f"quick search, window open {n + 1}", lambda: press(ord("M"), 0x12), 2.5)
            rows.append(r)
            time.sleep(.5)
        say(f"   => quick search, window open: final {med(rows, 'settled')} ms")
        close_windows(a)
        rows = []
        for n in range(6):
            r = watch(f"screenshot {n + 1}", lambda: press(0xC0, 0x12), 2.5, picture=n == 0)
            rows.append(r)
            press(0x1B)
            time.sleep(1.5)
        say(f"   => screenshot at 1920x1080: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
        say("   browser folders left after closing windows:", leftovers())
        a = watch("open while quitting", app.ring, 5, ours)
        app.quit()
        say("   browser folders left after quitting:", leftovers())
        log = small / "window.log"
        say("   window.log:", log.read_text(encoding="utf-8", errors="replace")[-900:] if log.exists() else "none")
    session("not signed in, a small history", plain)

    def inside():
        app = App([str(exe)], small, WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=0")
        a = watch("first start", app.start, 10, ours)
        close_windows(a)
        for n in range(2):
            r = watch(f"opened {n + 1}", app.ring, 6, ours)
            for p in page_times():
                say(f"   the page began {round((p['origin'] / 1000 - r['wall']) * 1000)} ms after the click:", json.dumps(p))
            close_windows(r)
        app.quit()
    session("inside the page", inside)

    def signed_in():
        ask.save_relay_token(small, "fixture")
        s = privacy.load_settings(small)
        s.skip_login, s.ai_relay_url = False, f"http://127.0.0.1:{RELAY['port']}"
        privacy.save_settings(small, s)
        for delay in (.05, .6, 2.5):
            RELAY["delay"], RELAY["asked"] = delay, 0
            app = App([str(exe)], small)
            a = watch(f"server answers in {delay} s, first start", app.start, 14, ours, picture=delay == .6)
            asked = RELAY["asked"]
            close_windows(a)
            time.sleep(61)
            r = watch(f"server answers in {delay} s, opened a minute later", app.ring, 9, ours)
            say(f"   asked the server {asked} times at the start, {RELAY['asked']} in all")
            close_windows(r)
            app.quit()
    session("signed in", signed_in)

    def clipboard():
        clips(small)
        RELAY["delay"] = .05
        app = App([str(exe)], small)
        a = watch("start", app.start, 10, ours)
        close_windows(a)
        time.sleep(12)
        app.memory("window closed, clipboard ready")
        note = subprocess.Popen(["notepad.exe"])
        time.sleep(3)
        rows = []
        for n in range(8):
            r = watch(f"clipboard {n + 1}", lambda: press(ord("V"), 0x12), 2.5, ours, picture=n == 1)
            rows.append(r)
            press(ord("V"), 0x12)
            time.sleep(1.2)
        say(f"   => clipboard: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
        note.kill()
        app.quit()
        say("   browser folders left after quitting:", leftovers())
    session("clipboard history", clipboard)

    if label != "quick":
        history(big, 12000)

        def large():
            app = App([str(exe)], big)
            a = watch("first start", app.start, 14, ours)
            close_windows(a)
            rows = []
            for n in range(4):
                r = watch(f"opened from the tray {n + 1}", app.ring, 6, ours, picture=n == 0)
                rows.append(r)
                close_windows(r)
            say(f"   => large history, from the tray: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
            app.memory("large history, window closed")
            app.quit()
        session("not signed in, a large history", large)
    shutil.rmtree(big, ignore_errors=True)


def steps(folder, since):
    """The program's own notes since a moment (DM_FAST=...,log), in ms from the trigger."""
    f = folder / "steps.log"
    out = []
    for line in f.read_text(encoding="utf-8").splitlines() if f.exists() else ():
        at, pid, what = line.split(" ", 2)
        if float(at) >= since - .02:
            born = what.partition("born ")[2]
            out.append(f"{round((float(at) - since) * 1000)} {what.partition(', born')[0]}" + (f" (its program began at {round((float(born) - since) * 1000)})" if born else ""))
    return out


def compare(exe, variants, folder):
    """The same program with different ideas switched on, one after the other, on the same machine."""
    table = {}
    for name, flags in variants:
        def one():
            data = TEMP / ("v-" + "".join(c if c.isalnum() else "-" for c in name))
            shutil.copytree(folder, data)
            row = table[name] = {}
            app = App([str(exe)], data, DM_FAST=(flags + ",log").lstrip(","))
            firsts = []
            for n in range(2):
                r = watch(f"first start {n + 1}", app.start, 14, ours, quiet=1.5)
                say("      ", steps(data, r["wall"]))
                firsts.append(r)
                time.sleep(3)
                if n == 0:
                    app.memory("window open")
                    close_windows(r)
                    app.quit()
            row["first start"] = med(firsts, "settled")
            close_windows(firsts[-1])
            time.sleep(15)
            app.memory("window closed")
            app.idle("window closed")
            CLOSING.clear()
            rows = []
            for n in range(6):
                r = watch(f"from the tray {n + 1}", app.ring, 6, ours, quiet=1.3, picture=n == 0)
                if n < 2:
                    say("      ", steps(data, r["wall"]))
                rows.append(r)
                close_windows(r)
                time.sleep(3)
            row["from the tray"] = med(rows, "settled")
            row["window"] = med(rows, "visible")
            rows = []
            for n in range(4):
                r = watch(f"by the icon {n + 1}", app.icon, 7, ours, quiet=1.3)
                rows.append(r)
                close_windows(r)
                time.sleep(3)
            row["by the icon"] = med(rows, "settled")
            rows = []
            for n in range(3):
                r = watch(f"quick search {n + 1}", lambda: press(ord("M"), 0x12), 6, ours, quiet=1.3, picture=n == 0)
                rows.append(r)
                close_windows(r)
                time.sleep(3)
            row["quick search"] = med(rows, "settled")
            a = watch("open again right after closing: first", app.ring, 6, ours, quiet=1.3)
            for h in a["windows"]:
                win32gui.PostMessage(h, 0x10, 0, 0)
            time.sleep(.4)
            r = watch("open again right after closing", app.ring, 6, ours, quiet=1.3)
            row["again right after closing"] = r["settled"] if r["visible"] is not None else "nothing opens"
            close_windows(r)
            app.quit()
            say("   closing, (window gone, program ended) in ms:", CLOSING)
            row["program ends after closing"] = round(statistics.median(b for _, b in CLOSING)) if CLOSING else None
            log = data / "window.log"
            say("   window.log:", log.read_text(encoding="utf-8", errors="replace")[-500:] if log.exists() else "none")
        session(f"{name} [{flags or 'nothing'}]", one)
    say("######## compared (ms until it looks final)")
    for name, row in table.items():
        say(f"   => {name}: {row}")


def screenshots(exe, folder):
    big = []
    i = 0
    while True:
        try:
            m = win32api.EnumDisplaySettings(None, i)
        except Exception:
            break
        big.append((m.PelsWidth, m.PelsHeight))
        i += 1
    sizes = sorted(set(big), key=lambda x: x[0] * x[1])
    say("   sizes this screen can have:", sizes[-8:])
    pick = [(1920, 1080)] + [x for x in sizes if x[0] * x[1] > 1920 * 1080 * 1.5][-1:]
    for name, flags in (("as it is now", ""), ("quicker", "snip")):
        def one():
            data = TEMP / ("s-" + "".join(c if c.isalnum() else "-" for c in name))
            shutil.copytree(folder, data)
            app = App([str(exe)], data, DM_FAST=(flags + ",log").lstrip(","))
            a = watch("start", app.start, 14, ours, quiet=1.5)
            close_windows(a)
            for size in pick:
                mode = win32api.EnumDisplaySettings(None, -1)
                mode.PelsWidth, mode.PelsHeight = size
                say(f"   {size}:", win32api.ChangeDisplaySettings(mode, 0))
                time.sleep(4)
                rows = []
                for n in range(9):
                    r = watch(f"screenshot {n + 1}", lambda: press(0xC0, 0x12), 2.0, picture=n == 1)
                    if n:
                        rows.append(r)
                    if n in (1, 2):
                        say("      ", steps(data, r["wall"]))
                    press(0x1B)
                    time.sleep(1.2)
                say(f"   => {name}, screenshot at {size[0]}x{size[1]}: visible {med(rows, 'visible')} ms, final {med(rows, 'settled')} ms")
            app.quit()
        session(f"screenshot, {name}", one)


def account(exe, folder):
    """Signed in: how much opening waits for the server's answer, a minute after the last time."""
    from deskmemory import ask, privacy
    ask.save_relay_token(folder, "fixture")
    s = privacy.load_settings(folder)
    s.skip_login, s.ai_provider, s.ai_relay_url = False, "relay", f"http://127.0.0.1:{RELAY['port']}"
    privacy.save_settings(folder, s)
    for name, flags in (("as it is now", ""), ("what was known last, at once", "me")):
        for delay in (.3, 1.0):
            def one():
                RELAY["delay"], RELAY["asked"] = delay, 0
                data = TEMP / f"a-{flags or 'now'}-{delay}"
                shutil.copytree(folder, data)
                app = App([str(exe)], data, DM_FAST=(flags + ",log").lstrip(","))
                a = watch("first start", app.start, 14, ours, quiet=2.2, picture=not flags)
                close_windows(a)
                b = watch("opened again at once", app.ring, 9, ours, quiet=2.2)
                close_windows(b)
                time.sleep(61)
                r = watch("opened a minute later", app.ring, 9, ours, quiet=2.2)
                close_windows(r)
                say(f"   => {name}, server answers in {delay} s: first start {a['settled']}, again within a minute {b['settled']},"
                    f" a minute later {r['settled']} ms (asked the server {RELAY['asked']} times)")
                app.quit()
            session(f"signed in, {name}, {delay} s", one)


def second(part):
    """What the ideas are worth, with a program built from this branch."""
    exe = Path(sys.argv[1]) / "DeskMemory.exe"
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), "| cores:", psutil.cpu_count(), "| memory:", round(psutil.virtual_memory().total / 1e9), "GB")
    from deskmemory import config
    from urllib.parse import urlsplit
    hosts = Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
    with hosts.open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    small = TEMP / "small"
    history(small, 1800)
    (small / "ui").mkdir(exist_ok=True)

    def alone():
        for flags in ("", "import"):
            rows = []
            for _ in range(8):
                t = time.perf_counter()
                subprocess.run([str(exe), "window"], env={**os.environ, "DESKMEMORY_UI_URL": "", "DESKMEMORY_HOME": str(small), "DM_FAST": flags})
                rows.append(round((time.perf_counter() - t) * 1000))
            say(f"   the window's program without a window, {flags or 'as it is now'} (ms):", rows)
    session("starting the program alone", alone)
    if part == "windows":
        clips(small)
        compare(exe, [("as it is now", ""),
                      ("small fixes", "me,import,profile,filter"),
                      ("small fixes, one browser for both", "me,import,shared,filter"),
                      ("a window kept ready", "me,import,shared,filter,spare,first"),
                      ("a window kept ready, little memory", "me,import,shared,filter,spare,first,low")], small)
    else:
        screenshots(exe, small)
        account(exe, small)


def hide(result, stays):
    """Close the window. Its program ends, or (with "stay") only hides it."""
    if not stays:
        return close_windows(result)
    for h in result["windows"]:
        win32gui.PostMessage(h, 0x10, 0, 0)
    t = time.monotonic()
    while any(win32gui.IsWindow(h) and win32gui.IsWindowVisible(h) for h in result["windows"]) and time.monotonic() - t < 6:
        time.sleep(.01)
    CLOSING.append((round((time.monotonic() - t) * 1000), 0))
    time.sleep(2)


def everything(app, label):
    """All of our programs and the browser engine's, also those whose starter has ended."""
    rows, total = [], 0
    known = {p.pid: ("tray" if n == "tray" else "ours") for n, p in app.family()}
    for p in psutil.process_iter(["name"]):
        n = p.info["name"] or ""
        if n.lower() in ("msedgewebview2.exe", "deskmemory.exe") or p.pid in known:
            try:
                m = p.memory_full_info().uss / 1e6
                line = p.cmdline()
                kind = next((x.split("=")[1] for x in line if x.startswith("--type=")), "")
                rows.append(f"{'tray' if known.get(p.pid) == 'tray' else n.split('.')[0]} {kind} {m:.0f}".replace("  ", " "))
                total += m
            except psutil.Error:
                pass
    say(f"   => memory, {label}: {total:.0f} MB in {len(rows)} programs: {'; '.join(rows)}")
    return round(total)


def third(part):
    exe = Path(sys.argv[1]) / "DeskMemory.exe"
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), "| cores:", psutil.cpu_count(), "| memory:", round(psutil.virtual_memory().total / 1e9), "GB")
    from deskmemory import config
    from urllib.parse import urlsplit
    hosts = Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
    with hosts.open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    plain = TEMP / "small"
    history(plain, 1800)
    (plain / "ui").mkdir(exist_ok=True)
    clip = TEMP / "small-clip"
    shutil.copytree(plain, clip)
    clips(clip)
    base = "me,import,shared,filter"
    kinds = {"as it is now": "", "small fixes, ends at once": base + ",quit", "kept ready, only hides": base + ",spare,first,stay",
             "kept ready, only hides, little memory": base + ",spare,first,stay,low"}

    def fresh(name, source, flags):
        data = TEMP / ("t-" + "".join(c if c.isalnum() else "-" for c in name))
        shutil.copytree(source, data)
        return data, App([str(exe)], data, DM_FAST=(flags + ",log").lstrip(","))

    def speed(name, flags):
        stays = "stay" in flags
        data, app = fresh(name, clip, flags)
        row = {}
        rows = []
        for n in range(2):
            r = watch(f"first start {n + 1}", app.start, 14, ours, quiet=1.5)
            rows.append(r)
            time.sleep(2)
            hide(r, stays)
            if n == 0:
                app.quit()
        row["first start"] = [r["settled"] for r in rows]
        time.sleep(8)
        for what, trigger, count in (("from the tray", app.ring, 5), ("by the icon", app.icon, 3)):
            rows = []
            for n in range(count):
                r = watch(f"{what} {n + 1}", trigger, 7, ours, quiet=1.3, picture=n == 1)
                if n < 2:
                    say("      ", steps(data, r["wall"]))
                rows.append(r)
                hide(r, stays)
                time.sleep(2.5)
            row[what] = med(rows, "settled")
            row[what + ", visible"] = med(rows, "visible")
        if stays:
            time.sleep(100)
            r = watch("from the tray, after 100 s of rest", app.ring, 7, ours, quiet=1.3)
            row["after 100 s of rest"] = (r["visible"], r["settled"])
            hide(r, stays)
        for gap in (.3, 1.2):
            seen = []
            for n in range(2):
                a = watch(f"open, to close it again ({gap})", app.ring, 7, ours, quiet=.6)
                for h in a["windows"]:
                    win32gui.PostMessage(h, 0x10, 0, 0)
                time.sleep(gap)
                r = watch(f"open again {gap} s after closing", app.ring, 6, ours, quiet=1.3)
                seen.append(r["settled"] if r["visible"] is not None else "nothing")
                hide(r if r["windows"] else a, stays)
                time.sleep(3.5)
            row[f"again after {gap} s"] = seen
        rows = []
        for n in range(3):
            r = watch(f"quick search {n + 1}", lambda: press(ord("M"), 0x12), 6, ours, quiet=1.3, picture=n == 1)
            rows.append(r)
            hide(r, stays)
            time.sleep(2.5)
        row["quick search"] = med(rows, "settled")
        app.quit()
        say("   left behind:", leftovers(), [p.info["name"] for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "msedgewebview2.exe"])
        return row

    def memory(name, flags, source, clipboard):
        stays = "stay" in flags
        label = name + (", clipboard on" if clipboard else ", clipboard off")
        data, app = fresh(label, source, flags)
        r = watch("first start", app.start, 14, ours, quiet=1.5)
        time.sleep(3)
        hide(r, stays)
        time.sleep(18)
        row = {"closed": everything(app, "window closed, 20 s")}
        r = watch("from the tray", app.ring, 7, ours, quiet=1.3)
        time.sleep(4)
        row["open"] = everything(app, "window open")
        hide(r, stays)
        app.idle("window closed", 20)
        time.sleep(15)
        row["closed, later"] = everything(app, "window closed, 35 s")
        app.quit()
        return row
    def at_login():
        """Started by Windows itself: do the shortcuts answer in the first half minute?"""
        data = TEMP / "at-login"
        shutil.copytree(clip, data)
        app = App([str(exe), "--login"], data)
        t = time.monotonic()
        app.start()
        for after in (8, 24, 40):
            time.sleep(max(0, after - (time.monotonic() - t)))
            v = watch(f"clipboard, {after} s after signing in to Windows", lambda: press(ord("V"), 0x12), 2.5, picture=after == 40)
            press(0x1B)
            time.sleep(1)
            c = watch(f"screenshot, {after} s after signing in to Windows", lambda: press(0xC0, 0x12), 2.5, picture=after == 40)
            press(0x1B)
            time.sleep(1)
            say(f"   => {after} s after signing in to Windows: clipboard {v['visible']} ms, screenshot {c['visible']} ms (None: nothing opened)")
        app.quit()
    table = {}
    if part != "windows":
        session("the first half minute after signing in to Windows", at_login)
    if part == "windows":
        for name, flags in kinds.items():
            session(f"{name} [{flags or 'nothing'}]", lambda: table.__setitem__(name, speed(name, flags)))
    else:
        for source, clipboard in ((plain, False), (clip, True)):
            for name, flags in kinds.items():
                if "small" not in name:
                    session(f"memory: {name}, clipboard {'on' if clipboard else 'off'}",
                            lambda: table.__setitem__(name + (", clipboard on" if clipboard else ", clipboard off"), memory(name, flags, source, clipboard)))
    say("######## compared")
    for name, row in table.items():
        say(f"   => {name}: {row}")


RECYCLE = r'''Add-Type -AssemblyName Microsoft.VisualBasic
foreach ($name in 'DeskMemory.before-restore-20261210-193835', 'DeskMemory.before-restore-20261221-120113') {
    $folder = "$env:LOCALAPPDATA\$name"
    if (Test-Path $folder) {
        [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($folder, 'OnlyErrorDialogs', 'SendToRecycleBin')
        "已移到回收站：$name"
    } else {
        "没有这个文件夹：$name"
    }
}
'''


def recycle():
    base = Path(os.environ["LOCALAPPDATA"])
    names = ("DeskMemory.before-restore-20261210-193835", "DeskMemory.before-restore-20261221-120113")
    for shell in ("powershell", "pwsh"):
        for n in names + ("DeskMemory", "DeskMemory.before-restore-20261212-130943"):
            (base / n / "shots" / "2026-12-10").mkdir(parents=True, exist_ok=True)
            for i in range(30):
                (base / n / "shots" / "2026-12-10" / f"{i:06}.jpg.enc").write_bytes(os.urandom(4000))
        out = subprocess.run([shell, "-NoProfile", "-Command", RECYCLE], capture_output=True, timeout=120)
        say(f"== {shell}:", out.returncode, out.stdout.decode("utf-8", "replace") if shell == "pwsh" else out.stdout.decode("mbcs", "replace"), out.stderr.decode("utf-8", "replace")[-800:])
        say("   still in AppData\\Local:", sorted(p.name for p in base.glob("DeskMemory*")))
        look = "(New-Object -ComObject Shell.Application).Namespace(10).Items() | ForEach-Object { $_.Name + ' | ' + $_.ExtendedProperty('System.Recycle.DeletedFrom') + ' | ' + $_.IsFolder }"
        say("   in the Recycle Bin:", subprocess.run(["powershell", "-NoProfile", "-Command", look], capture_output=True, text=True, errors="replace", timeout=120).stdout)


def fourth(part):
    """Does the window kept ready ever fail to open at the first start, next to the clipboard's helper?"""
    if part != "windows":
        session("the block that puts old folders in the Recycle Bin", recycle)
    exe = Path(sys.argv[1]) / "DeskMemory.exe"
    from deskmemory import config
    from urllib.parse import urlsplit
    with (Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts").open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    clip = TEMP / "small-clip"
    history(clip, 300)
    (clip / "ui").mkdir(exist_ok=True)
    clips(clip)
    flags = "me,import,filter,spare,first,stay," + ("shared" if part == "windows" else "profile")
    say(f"######## {flags}")
    good = bad = 0
    for n in range(12):
        data = TEMP / f"f-{n}"
        shutil.copytree(clip, data)
        app = App([str(exe)], data, DM_FAST=flags + ",log")
        t = time.monotonic()
        app.start()
        seen = None
        while seen is None and time.monotonic() - t < 9:
            for h, (pid, cls, rect) in shown().items():
                if cls.startswith("WindowsForms") and rect[2] - rect[0] > 800:
                    seen = round((time.monotonic() - t) * 1000)
            time.sleep(.05)
        time.sleep(1.5)
        if seen is not None:
            good += 1
            say(f"   start {n + 1}: the window is there after {seen} ms")
        else:
            bad += 1
            say(f"   start {n + 1}: NO WINDOW after 9 s; programs: {[(name, p.pid, round(time.time() - p.create_time(), 1)) for name, p in app.family()]}")
            for name in ("steps.log", "window.log", "deskmemory.log"):
                f = data / name
                say(f"   ---- {name}:\n", f.read_text(encoding="utf-8", errors="replace")[-2500:] if f.exists() else "none")
            press(ord("M"), 0x12)
            time.sleep(5)
            say("   and with quick search:", [r for _, (p, c, r) in shown().items() if c.startswith("WindowsForms")])
        app.quit()
    say(f"   => {flags}: opened {good} times, failed {bad} times")



def fifth(part):
    """The small fix alone: the window's program ends at once. Can the window be opened again right away?"""
    exe = Path(sys.argv[1]) / "DeskMemory.exe"
    from deskmemory import config
    from urllib.parse import urlsplit
    with (Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts").open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    folder = TEMP / "small"
    history(folder, 900)
    (folder / "ui").mkdir(exist_ok=True)
    if part == "windows":
        clips(folder)

    def edges():
        return [round(time.time() - p.create_time(), 1) for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "msedgewebview2.exe"]

    def one():
        app = App([str(exe)], folder, DM_FAST="me,import,shared,filter,quit,log")
        a = watch("first start", app.start, 14, ours, quiet=1.5)
        CLOSING.clear()
        close_windows(a)
        time.sleep(4)
        say("   programs of the browser engine, 4 s after closing (their age in s):", edges())
        for gap in (.1, .3, 1.2, .1, .3, 1.2):
            a = watch(f"open, to close it again ({gap})", app.ring, 7, ours, quiet=.6)
            for h in a["windows"]:
                win32gui.PostMessage(h, 0x10, 0, 0)
            time.sleep(gap)
            r = watch(f"open again {gap} s after closing", app.ring, 6, ours, quiet=1.3)
            say(f"   => asked again {gap} s after closing: {'nothing opens' if r['visible'] is None else str(r['visible']) + ' ms, final ' + str(r['settled']) + ' ms'}")
            close_windows(r if r["windows"] else a)
            time.sleep(1.5)
        say("   closing, (window gone, program ended) in ms:", CLOSING)
        app.quit()
        say("   left behind:", leftovers(), edges())
    session("the small fix, clipboard " + ("on" if part == "windows" else "off"), one)


if __name__ == "__main__":
    fifth(sys.argv[2])
