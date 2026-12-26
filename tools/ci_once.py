"""Temporary, on this branch only: what is typed when the window closes, what stays in the browser engine's folder,
and many starts in a row with the window and the clipboard getting ready together. From the source, on a real Windows.
Made-up data, no real server."""
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
from http.server import ThreadingHTTPServer
from pathlib import Path

import ci_kit as kit
from ci_kit import RELAY, ROOT, TEMP, ours, press, say, session, shown, watch
import psutil
import win32gui
import win32process

WORD, CLIP = "Quillwortzebra", "Clipwortzebra"          # made-up words: nothing else on this computer has them


class App(kit.App):
    def __init__(self, folder, temp, separate=False, **env):
        super().__init__([sys.executable, "-X", "utf8", "-m", "deskmemory", "tray"], folder, TEMP=str(temp), TMP=str(temp),
                         DM_CI_PORT="0", PYTHONUNBUFFERED="1", **({"DM_CI_SEPARATE": "1"} if separate else {}), **env)
        self.temp, self.separate = temp, separate
        temp.mkdir(parents=True, exist_ok=True)

    def start(self):
        self.log = open(self.temp.parent / f"{self.temp.name}.log", "ab")
        self.tray = subprocess.Popen(self.command, env=self.env, cwd=str(ROOT), stdout=self.log, stderr=self.log)

    def engines(self):
        """The browser engine's programs that use our folder. Its parent may be gone already."""
        out = []
        for p in psutil.process_iter(["name", "cmdline"]):
            if (p.info["name"] or "").lower() == "msedgewebview2.exe" and str(self.temp).lower() in " ".join(p.info["cmdline"] or []).lower():
                out.append(p)
        return out

    def helpers(self):
        return [p for n, p in self.family() if n.lower().startswith("python") and p.pid != self.tray.pid]

    def folders(self):
        out = []
        for d in sorted(self.temp.iterdir()):
            if d.is_dir():
                files = [f for f in d.rglob("*") if f.is_file()]
                out.append((d.name, len(files), round(sum(f.stat().st_size for f in files) / 1e6, 1)))
        return out

    def leave(self):
        """Quit in the tray's menu, without the pauses of the other script. -> seconds until the tray had ended"""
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
            time.sleep(.05)
            menu = win32gui.FindWindow("#32768", None)
        time.sleep(.4)
        for key in (0x26, 0x0D) if menu else ():
            win32gui.PostMessage(menu, 0x100, key, 0)
            time.sleep(.15)
        t = time.monotonic()
        try:
            self.tray.wait(20)
            took = round(time.monotonic() - t, 1)
        except subprocess.TimeoutExpired:
            took = None
            for _, p in self.family():
                p.kill()
        self.log.close()
        return took


def pages(app, work, tries=40):
    """work(page) for the pages of the app's windows, through the browser engine's debugging port. The first answer that isn't None."""
    from playwright.sync_api import sync_playwright
    last = None
    with sync_playwright() as p:
        for _ in range(tries):
            for f in app.temp.glob("*/EBWebView/DevToolsActivePort"):
                try:
                    b = p.chromium.connect_over_cdp(f"http://127.0.0.1:{f.read_text().split()[0]}", timeout=8000)
                    try:
                        for c in b.contexts:
                            for page in c.pages:
                                got = work(page)
                                if got is not None:
                                    return got
                                last = page.url.split("?")[0]
                    finally:
                        b.close()
                except Exception as e:
                    last = f"{type(e).__name__} {str(e)[:200]}"
            time.sleep(.25)
    say("   (no page answered:", last, ")")


def main_page(page, script):
    if "clipboard" in page.url:
        return None
    if not page.evaluate("typeof autoSave === 'function' && !document.body.matches('.boot')"):
        return None
    return page.evaluate(script)


def saved(folder):
    from deskmemory.store import Store
    s = Store(folder / "screenmemory.db")
    try:
        return s.get_meta("ui:nav_order")
    finally:
        s.close()


def wide(i):
    return ours(i) and i[2][2] - i[2][0] > 700


def narrow(i):
    return ours(i) and not wide(i)


def until(find, seconds, began=None):
    """The first moment a window like that is on the screen: (ms, handle, pid) or None."""
    began = began or time.perf_counter()
    while time.perf_counter() - began < seconds:
        for h, i in shown().items():
            if find(i):
                return round((time.perf_counter() - began) * 1000), h, i[0]
        time.sleep(.01)


def shut(h, pid, wait=12):
    """Alt+F4. When was it gone, when had its program ended (ms)?"""
    t, gone = time.monotonic(), None
    win32gui.PostMessage(h, 0x10, 0, 0)
    while time.monotonic() - t < wait:
        if gone is None and not (win32gui.IsWindow(h) and win32gui.IsWindowVisible(h)):
            gone = round((time.monotonic() - t) * 1000)
        if gone is not None and not psutil.pid_exists(pid):
            return gone, round((time.monotonic() - t) * 1000)
        time.sleep(.005)
    return gone, None


def typed(app):
    """Text in a box that saves itself, and the window is closed with Alt+F4: nobody left the box first."""
    rows = []
    for n, (steps, by) in enumerate(((1, "Alt+F4"), (1, "Alt+F4"), (3, "Alt+F4"), (3, "Alt+F4"), (1, "the X"), (8, "the X"))):
        app.ring()
        at = until(wide, 10)
        text = f"typed-{n}-{random.random():.6f}"
        ok = pages(app, lambda p: main_page(p, """() => {
            const el = document.createElement("input"); document.body.appendChild(el); el.value = "%s"; el.focus();
            autoSave(el, async () => { for (let i = 1; i < %d; i++) await api("/api/settings"); await api("/api/flag", {name: "nav_order", value: el.value}); });
            return true; }""" % (text, steps)))
        if by == "the X":
            t = time.monotonic()
            pages(app, lambda p: main_page(p, "() => { setTimeout(() => document.getElementById('wClose').click(), 50); return true; }"), 2)
            while psutil.pid_exists(at[2]) and time.monotonic() - t < 12:
                time.sleep(.01)
            times = ("-", round((time.monotonic() - t) * 1000))
        else:
            times = shut(at[1], at[2])
        time.sleep(.3)
        rows.append((by, steps, ok, saved(app.folder) == text, times))
        time.sleep(1)
    say("   => typed text, window closed: (how, requests, typed, saved, (window gone, program ended) in ms):", rows)


def scan(app, secrets):
    """Is anything of the page in the browser engine's folder?"""
    found, unread, seen, kinds = [], [], 0, {}
    for d in app.temp.iterdir():
        if not d.is_dir():
            continue
        for f in d.rglob("*"):
            if not f.is_file():
                continue
            seen += 1
            try:
                data = f.read_bytes()
            except OSError:
                unread.append((str(f.relative_to(d)), f.stat().st_size))
                continue
            for name, secret in secrets.items():
                if secret in data:
                    found.append((name, str(f.relative_to(d))))
            for kind, sign in (("jpeg", b"\xff\xd8\xff"), ("webp", b"WEBPVP8"), ("png", b"\x89PNG\r\n\x1a\n"), ("dump", b"MDMP")):
                if sign in data:
                    kinds.setdefault(kind, []).append(str(f.relative_to(d)))
    say(f"   {seen} files looked at, not readable: {unread[:20]}, holding a picture's or a crash report's first bytes: { {k: v[:6] for k, v in kinds.items()} }")
    say("   => found in the browser engine's folder:", found or "nothing")


def words(folder):
    """One screenshot and one clipping with words that exist nowhere else. -> what to look for."""
    import io
    from PIL import Image
    from deskmemory import clipboard
    from deskmemory.crypto import load_key, write_encrypted
    from deskmemory.store import Store
    key = load_key(folder)
    out = io.BytesIO()
    Image.effect_noise((1600, 900), 60).convert("RGB").save(out, "JPEG", quality=70)
    shot, ts = out.getvalue(), time.time() - 1500
    rel = f"shots/{time.strftime('%Y-%m-%d', time.localtime(ts))}/{time.strftime('%H%M%S', time.localtime(ts))}_777.jpg.enc"
    (folder / rel).parent.mkdir(parents=True, exist_ok=True)
    write_encrypted(key, folder / rel, shot)
    store = Store(folder / "screenmemory.db")
    store.redact_enabled = False
    store.add_copied(ts=ts, image_path=rel, dhash="777", app="WINWORD.EXE", window_title=f"{WORD} plan - Demo",
                     size=(1600, 900), lines=[f"The {WORD} budget is 4,200", "Dana asked about it"], ocr_ms=300)
    store.conn.commit()
    store.close()
    h = clipboard.History(folder / "clipboard.db", key)
    h.add("chrome.exe", "text", f"{CLIP} is a clipping", ts=time.time() - 60)
    pic = io.BytesIO()
    Image.effect_noise((700, 500), 45).convert("RGB").save(pic, "PNG")
    h.add("snip", "image", "700 x 500", pic.getvalue(), ts=time.time() - 50)
    h.set_history(True, False)
    h.db.close()
    (folder / "clipboard.enabled").write_text("1")
    look = {"the screenshot": shot[len(shot) // 2:len(shot) // 2 + 48], "the clipping's picture": pic.getvalue()[20000:20048]}
    for name, w in (("the screenshot's words", WORD), ("the clipping", CLIP), ("typed", "Typedwortzebra"), ("a search", "Searchwortzebra"),
                    ("kept by the page", "Storedwortzebra"), ("kept for the window", "Sessionwortzebra")):
        look[name] = w.encode()
        look[name + " (utf-16)"] = w.encode("utf-16-le")
    return look


def private(app, secrets):
    """Search, open the screenshot, look at the clipboard, type something. Then look through the browser engine's folder."""
    app.ring()
    at = until(wide, 10)
    got = pages(app, lambda p: main_page(p, """async () => {
        const r = await api("/api/search?q=%s"); await api("/api/search?q=Searchwortzebra");
        const hit = (r.hits || r.results || [])[0];
        const el = document.createElement("textarea"); el.value = "Typedwortzebra"; document.body.appendChild(el);
        try { localStorage.setItem("x", "Storedwortzebra"); sessionStorage.setItem("y", "Sessionwortzebra"); } catch (e) {}
        const sizes = [];
        for (const w of hit ? [1600, 480] : []) { const pic = new Image(); pic.src = img(hit.id) + (w === 480 ? "&w=480" : "");
          document.body.appendChild(pic); await pic.decode().catch(() => {}); sizes.push(pic.naturalWidth); }
        return "keys " + Object.keys(r) + "; hit " + JSON.stringify(hit || null).slice(0, 200) + "; pictures " + sizes; }""" % WORD))
    say("  ", got)
    press(ord("V"), 0x12)
    panel = until(narrow, 6)
    clip = pages(app, lambda p: p.evaluate("document.body.innerText.includes('%s') + ', pictures: ' + document.images.length" % CLIP) if "clipboard" in p.url else None)
    say("   the clipboard's panel after", panel and panel[0], "ms, the clipping is on it:", clip)
    say("   while everything is open:")
    scan(app, secrets)
    press(ord("V"), 0x12)
    shut(at[1], at[2])
    time.sleep(3)
    say("   window closed:")
    scan(app, secrets)


def together(app):
    """The window and the clipboard share one browser engine. Neither may take the other one down."""
    def panel():
        press(ord("V"), 0x12)
        at = until(narrow, 6)
        ok = pages(app, lambda p: p.evaluate("document.visibilityState + ' ' + document.body.innerText.includes('%s')" % CLIP) if "clipboard" in p.url else None, 8)
        press(ord("V"), 0x12)
        time.sleep(.8)
        return at and at[0], ok
    app.ring()
    at = until(wide, 10)
    say("   => clipboard while the window is open:", panel())
    shut(at[1], at[2])
    time.sleep(1)
    say("   => clipboard after the window was closed:", panel())
    app.ring()
    at = until(wide, 10)
    pages(app, lambda p: main_page(p, "true"))
    others = [p for p in app.helpers() if p.pid != at[2]]
    say("   programs besides the tray and the window:", [(p.pid, p.name()) for p in others], "browser engine:", len(app.engines()))
    for p in others:
        p.kill()
    time.sleep(1.5)
    say("   => the window after the clipboard's program was ended:",
        pages(app, lambda p: main_page(p, "async () => { const r = await api('/api/settings'); return document.visibilityState + ', answers: ' + !!r; }"), 8))
    shut(at[1], at[2])
    time.sleep(2)


def look_at(app, why):
    """Something didn't come up: what is every program doing?"""
    say(f"   !! {why}")
    pids = {p.pid: p for p in app.helpers()}
    rows = []

    def one(h, _):
        pid = win32process.GetWindowThreadProcessId(h)[1]
        if pid in pids and win32gui.GetClassName(h).startswith("WindowsForms"):
            rows.append((pid, hex(h), win32gui.GetClassName(h)[:24], "visible" if win32gui.IsWindowVisible(h) else "hidden",
                         win32gui.GetWindowRect(h), hex(win32gui.GetWindowLong(h, -20) & 0xffffffff)))
        return True
    win32gui.EnumWindows(one, None)
    say("      its windows:", rows, "| engine:", [(p.pid, p.ppid()) for p in app.engines()])
    for pid in pids:
        out = subprocess.run([sys.executable, "-m", "py_spy", "dump", "--pid", str(pid)], capture_output=True, text=True, errors="replace")
        say("      " + "\n      ".join((out.stdout or out.stderr).splitlines()[:60]))
    say("      pages:", pages(app, lambda p: p.evaluate("location.pathname + ' ' + document.readyState + ' ' + document.visibilityState + ' ' + document.body.className"), 2))
    log = app.temp.parent / f"{app.temp.name}.log"
    say("      its own notes:", re.sub(r"t=[\w-]+", "t=...", log.read_text(encoding="utf-8", errors="replace")[-1200:]))


def starts(label, base, separate, times):
    """Many starts in a row. The window and the clipboard get ready at the same moment. Then: closed, opened again a moment later."""
    folder, temp = TEMP / f"{label}-data", TEMP / f"{label}-temp"
    shutil.copytree(base, folder)
    words(folder)
    r, rows, bad = random.Random(11), [], []
    for n in range(times):
        app = App(folder, temp, separate)
        t = time.perf_counter()
        app.start()
        at = until(wide, 15, t)
        if not at:
            look_at(app, f"start {n + 1}: no window")
            bad.append(("no window", n + 1))
            app.leave()
            continue
        full = pages(app, lambda p: main_page(p, "document.body.innerText.length > 100 || null"), 20)
        time.sleep(r.choice((0, .3, 1, 2)))
        press(ord("V"), 0x12)
        panel = until(narrow, 8)
        if not panel:
            look_at(app, f"start {n + 1}: no clipboard")
            bad.append(("no clipboard", n + 1))
        press(ord("V"), 0x12)
        time.sleep(.3)
        gone = shut(at[1], at[2])
        gap = r.uniform(.03, 2.5)
        time.sleep(gap)
        app.ring()
        again = until(wide, 8)
        if not again:
            look_at(app, f"start {n + 1}: not opened again {gap:.2f} s after closing")
            bad.append(("not again", n + 1, round(gap, 2)))
        more = bool(again) and pages(app, lambda p: main_page(p, "document.body.innerText.length > 100 || null"), 20)
        rows.append((at[0], bool(full), panel and panel[0], gone, again and again[0], bool(more), app.leave()))
        if not (full and more):
            bad.append(("empty page", n + 1, full, more))
    say(f"   {label}: (window ms, has its page, clipboard ms, closed, opened again ms, has its page, quit s)")
    for row in rows:
        say("     ", row)
    mid = lambda i: statistics.median([x[i] for x in rows if x[i] is not None] or [0])      # noqa: E731
    say(f"   => {label}, {times} starts: failed {bad or 'never'}; middle values: window {mid(0)} ms, clipboard {mid(2)} ms, again {mid(4)} ms;"
        f" clipboards that had to start anew: {sum(1 for x in rows if x[2] and x[2] > 700)}; engine left: {len(app.engines())}; folders: {app.folders()}")
    log = temp.parent / f"{temp.name}.log"
    say("   its own notes:", re.sub(r"t=[\w-]+", "t=...", log.read_text(encoding="utf-8", errors="replace")[-2500:]))


def reopened(base, times):
    """Without the clipboard the browser engine ends with the window: opened again while it is ending."""
    folder, temp = TEMP / "again-data", TEMP / "again-temp"
    shutil.copytree(base, folder)
    app, r, rows, bad = App(folder, temp), random.Random(5), [], []
    app.start()
    at = until(wide, 15)
    time.sleep(3)
    for n in range(times):
        gone = shut(at[1], at[2])
        gap = r.uniform(.02, 2.5)
        time.sleep(gap)
        app.ring()
        t = time.perf_counter()
        new = until(wide, 10, t)
        ok = bool(new) and pages(app, lambda p: main_page(p, "document.body.innerText.length > 100 || null"), 20)
        rows.append((round(gap, 2), new and new[0], bool(ok), gone[1]))
        if not new or not ok:
            look_at(app, f"round {n + 1}, {gap:.2f} s after closing: window {new}, page {ok}")
            bad.append((n + 1, round(gap, 2), new and new[0], ok))
            if not new:
                break
        at = new
    say("   (seconds between, window ms, has its page, program ended ms):", rows)
    say(f"   => opened again without the clipboard, {len(rows)} times: failed {bad or 'never'}; quit {app.leave()} s")
    time.sleep(3)
    say("   engine left after Quit:", len(app.engines()), "folders:", app.folders())


def features(base):
    folder, temp = TEMP / "after-data", TEMP / "after-temp"
    shutil.copytree(base, folder)
    secrets = words(folder)
    app = App(folder, temp)
    app.start()
    at = until(wide, 16)
    say("   first window after", at and at[0], "ms")
    pages(app, lambda p: main_page(p, "true"))
    shut(at[1], at[2])
    time.sleep(8)
    session("typed text at closing", lambda: typed(app))
    session("nothing of the page in the folder", lambda: private(app, secrets))
    session("one browser engine for both", lambda: together(app))
    say("   quit:", app.leave(), "s")
    time.sleep(3)
    say("   => after Quit: engine programs left", len(app.engines()), "folders", app.folders())
    scan(app, secrets)
    log = folder / "window.log"
    say("   window.log:", log.read_text(encoding="utf-8", errors="replace")[-700:] if log.exists() else "none")


def main():
    import win32api
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "py-spy"], check=False)
    mode = win32api.EnumDisplaySettings(None, -1)
    mode.PelsWidth, mode.PelsHeight = 1920, 1080
    say("1920x1080:", win32api.ChangeDisplaySettings(mode, 0), os.environ.get("GITHUB_JOB"))
    from deskmemory import config
    from urllib.parse import urlsplit
    hosts = Path(os.environ["SystemRoot"]) / "System32/drivers/etc/hosts"
    with hosts.open("a") as f:
        f.write(f"\n127.0.0.1 {urlsplit(config.DEFAULT_RELAY).hostname}\n")
    server = ThreadingHTTPServer(("127.0.0.1", 0), kit.Relay)
    RELAY["port"] = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = TEMP / "base"
    kit.history(base, 300)
    (base / "ui").mkdir(exist_ok=True)
    if os.environ.get("GITHUB_JOB") == "tests":
        session("features", lambda: features(base))
        session("opened again, no clipboard", lambda: reopened(base, 40))
        session("many starts, one folder", lambda: starts("shared", base, False, 40))
    else:
        session("many starts, two folders", lambda: starts("separate", base, True, 40))
        session("many starts, one folder", lambda: starts("shared", base, False, 30))


if __name__ == "__main__":
    main()
