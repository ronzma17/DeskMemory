"""One-off (12-24), not for main. On GitHub's Windows machine: another program holds DeskMemory's
shortcuts, then its owner gives that program other ones. Does DeskMemory notice by itself?
The real tray, shortcuts, clipboard and page, with a made-up profile. Nothing is captured."""
import base64
import ctypes
import json
import os
import queue
import random
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from ctypes import wintypes
from pathlib import Path
from unittest.mock import Mock

if os.environ.get("GITHUB_ACTIONS") != "true" or sys.platform != "win32":
    sys.exit("Only for GitHub's own Windows machine.")
u = ctypes.windll.user32
HERE = Path(__file__).resolve()
MAIN = "9d1f36faeb33cc3ca1fb02d54bbb106586a008c8"
ALT, CTRL, SHIFT, NOREPEAT = 1, 2, 4, 0x4000
MINE = {"pause": ord("P"), "quick": ord("M"), "snip": 0xC0, "clipboard": ord("V"), "paste3": ord("3")}


def say(*words):
    print(*words, flush=True)


def until(test, seconds=20, step=.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = test()
        if found:
            return found
        time.sleep(step)
    return None


def other():
    """The other program: global shortcuts of its own. A line in is a command, a line out the answer."""
    lines, msg, got, held = queue.Queue(), wintypes.MSG(), 0, set()
    threading.Thread(target=lambda: [lines.put(x) for x in sys.stdin], daemon=True).start()
    while True:
        while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            got += msg.message == 0x312
        try:
            cmd, *args = lines.get(timeout=.01).split()
        except queue.Empty:
            continue
        if cmd == "take":
            n, mods, vk = map(int, args)
            ok = bool(u.RegisterHotKey(None, n, mods | NOREPEAT, vk))
            held.add(n) if ok else None
            say(int(ok))
        elif cmd == "dropall":
            say(sum(bool(u.UnregisterHotKey(None, n)) for n in held))
            held.clear()
        elif cmd == "got":
            say(got)


def target(out):
    """A window to paste into."""
    import tkinter as tk
    root = tk.Tk()
    root.title("paste here")
    root.geometry("500x200+40+40")
    text = tk.Text(root)
    text.pack()
    root.attributes("-topmost", True)

    def look():
        Path(out).write_text(text.get("1.0", "end"), encoding="utf-8")
        root.after(100, look)
    root.after(200, lambda: (root.lift(), root.focus_force(), text.focus_force()))
    look()
    root.mainloop()


class Other:
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE), "other"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)

    def __call__(self, *words):
        self.p.stdin.write(" ".join(map(str, words)) + "\n")
        self.p.stdin.flush()
        return int(self.p.stdout.readline())


def press(*keys, hold=.05):
    for k in keys:
        u.keybd_event(k, 0, 0, 0)
    u.keybd_event(keys[-1], 0, 2, 0)
    time.sleep(hold)
    for k in reversed(keys[:-1]):
        u.keybd_event(k, 0, 2, 0)


def app(root, label):
    root = Path(root)
    os.chdir(root)
    sys.path.insert(0, str(root))
    home = Path(tempfile.mkdtemp())
    os.environ["DESKMEMORY_HOME"] = str(home)
    from deskmemory import config
    config.DEFAULT_RELAY = "http://127.0.0.1:9"
    from deskmemory import (appwindow, clip_window, clipboard, consent, diagnostics, hotkey, privacy,
                            recorder, snip, tray, web)
    from deskmemory.config import Config
    assert Path(hotkey.__file__).is_relative_to(root), hotkey.__file__
    pages, pressed, sent = [], [], []

    class Page(web.WebUI):
        def start(self):
            pages.append(self)
            return super().start()

    class Snip:
        def __init__(self, *args):
            self.ready, self.busy = threading.Event(), False
            self.ready.set()

        def start(self):
            return self

        def trigger(self):
            pressed.append("snip")
            return True

    real_paste = clip_window.send_paste
    clip_window.send_paste = lambda user: sent.append(time.monotonic()) or real_paste(user)
    clipboard.Clipboard._maintain = lambda self, keys: None
    clipboard.Clipboard.toggle = lambda self, **k: pressed.append("clipboard")
    web.WebUI = Page
    snip.SnipService = Snip
    appwindow.desktop_shortcut = tray.autostart_by_default = diagnostics.start = Mock(return_value=None)
    tray._show_desktop = lambda window, modes, url, mode, **k: pressed.append("quick")
    recorder.record = lambda cfg, control: control.stop.wait()
    tray.LOGIN_DELAY = 0
    (home / "clipboard.enabled").touch()
    s = privacy.Settings(ui_lang="zh-Hans", theme="light", skip_login=True)
    s.ai_relay_url = config.DEFAULT_RELAY
    privacy.save_settings(home, s)
    consent.configure(home, True)

    def drive():
        theirs = Other()
        say(f"== {label}: the other program takes", {k: theirs("take", i, ALT, vk) for i, (k, vk) in enumerate(MINE.items(), 1)})
        started.set()
        ui = until(lambda: pages and pages[0], 60)
        api = ui.api
        api.set_flag({"name": "welcomed", "on": True})
        clips = until(lambda: api.clips)
        clips.command({"action": "enabled", "value": True, "ai": False}, "")

        def state():
            out = {"pause": hotkey.STATE["ok"], "quick": hotkey.QUICK_STATE["ok"], "snip": hotkey.SNIP_STATE["ok"]}
            out.update({n: c not in clips.failed for n, c in zip(hotkey.CLIP_DEFAULTS, hotkey.CLIP_CODES)})
            return out

        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge")
            page = browser.new_context(bypass_csp=True, viewport={"width": 1100, "height": 1000}).new_page()
            page.goto(ui.url)
            page.wait_for_function("typeof openSettings==='function' && !document.body.classList.contains('boot')", timeout=60000)
            page.evaluate("$('modal').classList.remove('on','top'); openSettings('keys')")
            page.wait_for_selector(".kyrow.clash", timeout=20000)
            time.sleep(5)
            red = lambda: page.evaluate("[...document.querySelectorAll('.kyrow.clash')].map(r=>r.dataset.a)")
            words = page.evaluate("document.querySelector('.kyclash').textContent")
            say(f"== {label}: refused", [k for k, ok in state().items() if ok is False], "| red on the page", red(), "|", words)
            photo(page, f"{label}-1-taken")
            press(0x12, ord("P")), time.sleep(.3), press(0x12, ord("3")), time.sleep(.5)
            say(f"== {label}: Alt+P and Alt+3 while taken: the other program got", theirs("got"), "| DeskMemory", pressed)
            say(f"== {label}: the other program lets go of", theirs("dropall"), "and takes others",
                [theirs("take", 20 + i, CTRL | ALT | SHIFT, 0x70 + i) for i in range(5)])
            t0, ok_at, white_at = time.monotonic(), {}, {}
            was_red = set(red())
            while time.monotonic() - t0 < 12 and not (len(ok_at) == len(MINE) and len(white_at) == len(MINE)):
                now = round(time.monotonic() - t0, 2)
                for k in MINE:
                    if state()[k]:
                        ok_at.setdefault(k, now)
                for k in was_red - set(red()):
                    white_at.setdefault(k, now)
                time.sleep(.03)
            say(f"== {label}: DeskMemory has it after (s)", ok_at, "| the red words are gone after (s)", white_at)
            say(f"== {label}: after {time.monotonic() - t0:.1f}s still red", red())
            photo(page, f"{label}-2-after")
            before = api.recorder.state()["paused"]
            for vk in (ord("P"), ord("M"), 0xC0, ord("V")):
                press(0x12, vk)
                time.sleep(.6)
            say(f"== {label}: pressed Alt+P M ` V: paused {before} -> {api.recorder.state()['paused']}, others", pressed)
            t = time.perf_counter()
            for _ in range(100):
                api.system()
            say(f"== {label}: /api/system takes {(time.perf_counter() - t) * 10:.2f} ms")
            browser.close()
        if api.recorder.state()["paused"]:
            api.recorder.pause(False)

        # Pastes while one shortcut stays taken: none may get lost to the asking.
        say(f"== {label}: the other program takes Ctrl+Alt+Shift+5", theirs("take", 40, CTRL | ALT | SHIFT, ord("5")))
        api.set_settings({"shortcuts": {"paste5": "Ctrl+Alt+Shift+5"}})
        clips.history.add("editor", "text", "DM1 ")
        out = home / "pasted.txt"
        window = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE), "target", str(out)])
        until(out.exists)
        time.sleep(2)
        say(f"== {label}: taken now", [k for k, ok in state().items() if ok is False], "foreground", bool(u.GetForegroundWindow()))
        sent.clear()
        rng = random.Random(7)
        for _ in range(60):
            press(0x12, ord("1"), hold=rng.uniform(.05, .6))
            time.sleep(.45)
        time.sleep(1)
        say(f"== {label}: pressed Alt+1 60 times, pasted {len(sent)}, in the window {out.read_text(encoding='utf-8').count('DM1')}")
        window.kill()

        # What does asking cost? All 13 taken, then all 13 fine.
        combos = {name: (CTRL | ALT | SHIFT, 0x41 + i) for i, name in enumerate([*hotkey.TRAY_DEFAULTS, *hotkey.CLIP_DEFAULTS])}
        taken = {name: theirs("take", 60 + i, m, vk) for i, (name, (m, vk)) in enumerate(combos.items())}
        theirs_now = {name: "Ctrl+Alt+Shift+" + chr(vk) for name, (_, vk) in combos.items()}
        for what, keys in (("all taken", theirs_now), ("none taken", {}), ("all taken", theirs_now), ("none taken", {})):
            api.set_settings({"shortcuts": keys})
            time.sleep(3)
            n = sum(ok is False for ok in state().values())
            c, t = time.process_time(), time.monotonic()
            time.sleep(20)
            say(f"== {label}: {what} ({n} of 13 refused): CPU {(time.process_time() - c) / (time.monotonic() - t) * 100:.3f}% of one core")
        n, vk = 20000, combos["pause"][1]
        t = time.perf_counter()
        for _ in range(n):
            assert not u.RegisterHotKey(None, 77, CTRL | ALT | SHIFT | NOREPEAT, vk)
        say(f"== {label}: one refused RegisterHotKey takes {(time.perf_counter() - t) / n * 1e6:.2f} microseconds", sum(taken.values()))
        theirs.p.kill()

    def cost():
        """CPU cycles of the whole app with all 13 keys refused, then with none refused, by turns."""
        theirs = Other()
        first = 0x41 if label == "OLD" else 0x4E
        names = [*hotkey.TRAY_DEFAULTS, *hotkey.CLIP_DEFAULTS]
        got = sum(theirs("take", 60 + i, CTRL | ALT | SHIFT, first + i) for i in range(13))
        started.set()
        api = until(lambda: pages and pages[0], 60).api
        clips = until(lambda: api.clips)
        clips.command({"action": "enabled", "value": True, "ai": False}, "")
        kernel, count = ctypes.windll.kernel32, ctypes.c_ulonglong()

        def cycles():
            kernel.QueryProcessCycleTime(ctypes.c_void_p(-1), ctypes.byref(count))
            return count.value
        thread = ctypes.c_ulonglong()
        end = time.perf_counter() + 1
        kernel.QueryThreadCycleTime(ctypes.c_void_p(-2), ctypes.byref(thread))
        a = thread.value
        while time.perf_counter() < end:
            pass
        kernel.QueryThreadCycleTime(ctypes.c_void_p(-2), ctypes.byref(thread))
        speed = thread.value - a
        used = {"all": [], "none": []}
        for _ in range(6):
            for what, mods in (("all", "Ctrl+Alt+Shift+"), ("none", "Ctrl+Alt+")):
                api.set_settings({"shortcuts": {n: mods + chr(first + i) for i, n in enumerate(names)}})
                time.sleep(2.6)
                states = [hotkey.STATE["ok"], hotkey.QUICK_STATE["ok"], hotkey.SNIP_STATE["ok"]]
                refused = sum(ok is False for ok in states) + len(clips.failed)
                assert refused == (13 if what == "all" else 0), (what, refused)
                c, t = cycles(), time.perf_counter()
                time.sleep(9.6)
                used[what].append(round((cycles() - c) / speed / (time.perf_counter() - t) * 100, 3))
        for what, values in used.items():
            say(f"== {label}: {what} of 13 refused: CPU {sum(values) / len(values):.3f}% of one core, each time {values}")
        n = 3000
        mapping = {i: "Ctrl+Alt+Shift+" + chr(first + 2 + i) for i in range(1, 11)}
        t = time.perf_counter()
        for _ in range(n):
            hotkey.register_clipboard(u, mapping, {})
        say(f"== {label}: asking for 10 refused clipboard keys once takes {(time.perf_counter() - t) / n * 1e6:.0f} microseconds ({got} taken)")
        theirs.p.kill()

    def photo(page, name):
        page.evaluate("document.body.scrollTop=0")
        text = base64.b64encode(page.screenshot()).decode()
        for i in range(0, len(text), 3000):
            say(f"PNG {name} {text[i:i + 3000]}")

    def guarded():
        try:
            cost()
            say(f"== {label}: DONE")
            os._exit(0)
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)

    hard = threading.Timer(420, lambda: (say("TOO SLOW"), os._exit(3)))
    hard.daemon = True
    hard.start()
    started = threading.Event()
    threading.Thread(target=guarded, daemon=True).start()
    started.wait(30)
    tray.run_tray(Config(data_dir=home), login=True)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "other":
        other()
    elif mode == "target":
        target(sys.argv[2])
    elif mode == "app":
        app(*sys.argv[2:4])
    else:
        root = HERE.parents[1]
        old = Path(tempfile.mkdtemp()) / "old"
        subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", MAIN], cwd=root, check=True)
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(old), "FETCH_HEAD"], cwd=root, check=True)
        both = [subprocess.Popen([sys.executable, "-X", "utf8", str(HERE), "app", str(where), label])
                for where, label in ((old, "OLD"), (root, "NEW"))]
        sys.exit(any([p.wait() for p in both]))
