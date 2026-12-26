"""Damage a memory on a disposable GitHub machine, open it with the real packaged app (dist/DeskMemory) and go on
from there like a person would, in the real window. Everything is read back from outside. Invented text only.
Never in main.

How to run it (about 10 minutes):
1. In a temporary commit on your own branch, copy this file to tools/ci_rescue_real.py.
2. At the end of tools/check_windows_bundle.py (after assemble(...)), inside __main__:
       subprocess.run([sys.executable, "-X", "utf8", "tools/ci_rescue_real.py"], cwd=ROOT, timeout=1000)
   and `return` at the top of main() in tools/check_windows.py, so the other job ends at once.
3. Push, start windows-preflight.yml on your branch, read the log of the job "packages":
   PASS / FAIL lines, "EVERYTHING PASSED" at the end, PHOTO lines = base64 JPEG in pieces (photos.py puts them together).
4. Take the temporary commit off the branch again.
"""
import base64
import ctypes
import io
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL = Path(os.environ["LOCALAPPDATA"])
WORK = Path("C:/dmreal")
APP = ROOT / "dist" / "DeskMemory"
DATA = LOCAL / "DeskMemory"
DB = DATA / "screenmemory.db"
PORT = 9333                       # the window's page can be used from here (WebView2's own switch)
NOISE = random.Random(7).randbytes
problems = []


def say(*words):
    print(*words, flush=True)


def check(what, ok, extra=""):
    say(f"   {'PASS' if ok else 'FAIL'}  {what}{'  ' + str(extra)[:600] if extra and not ok else ''}")
    if not ok:
        problems.append(what)
    return ok


def wait(what, seconds=60, every=.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


# ---- the memory ------------------------------------------------------------------------------------
def memory(word="oldzebra", folder=DATA, n=40):
    from deskmemory import __version__, consent, privacy
    from deskmemory.store import Store
    folder.mkdir(parents=True)
    s = privacy.load_settings(folder)
    s.ui_lang, s.skip_login, s.theme, s.exclude_apps = "zh-Hans", True, "light", ["bank.exe"]
    privacy.save_settings(folder, s)
    consent.configure(folder, True)
    st = Store(folder / "screenmemory.db")
    now = time.time()
    for i in range(n):
        st.add(ts=now - 3 * 86400 + i * 600, image_path="", dhash=str(i), app="Notes", window_title="Shopping",
               size=(10, 10), text=f"{word} number {i}")
    for flag, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("seen", __version__)):
        st.set_meta("ui:" + flag, value)
    root = st.conn.execute("SELECT rootpage FROM sqlite_master WHERE name='lines_fts_data'").fetchone()[0]
    key = st.key
    st.close()
    return key, root


def backup_file():
    from deskmemory import backup
    folder = WORK / "donor"
    key, _ = memory("backupzebra", folder)
    code = backup.new_code()
    backup.save_recovery(folder, key, code)
    say("   a backup file:", backup.export_all(folder, folder / "screenmemory.db", key, WORK / "demo.smbak"))
    (WORK / "demo.code").write_text(code)


def zeros(*names):
    for name in names:
        (DATA / name).write_bytes(b"\0" * (DATA / name).stat().st_size)


def noise(page=1, pages=3):
    from deskmemory.store import Store
    Store(DB).close()                       # what the killed app left in the -wal file goes into the database first
    with open(DB, "r+b") as f:
        f.seek((page - 1) * 4096)
        f.write(NOISE(4096 * pages))


def olds():
    return sorted(LOCAL.glob("DeskMemory.before-restore-*"))


# ---- the running app -------------------------------------------------------------------------------
def programs():
    import psutil
    out = []
    for p in psutil.process_iter(["name", "exe"]):
        if (p.info["name"] or "").lower() == "deskmemory.exe":
            out.append(p)
    return out


def call(url, path, body=None):
    base, token = url.split("/?t=")
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def address(before=()):
    """The page address the tray gave its window (only this user's programs can read it)."""
    import psutil

    def look():
        for p in programs():
            try:
                if p.pid not in before and p.cmdline()[1:2] == ["window"]:
                    url = p.environ().get("DESKMEMORY_UI_URL")
                    if url:
                        call(url, "/api/lock")
                        return url
            except (psutil.Error, OSError):
                pass
    return look


def pids():
    return [p.pid for p in programs()]


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("DESKMEMORY_", "SCREENMEMORY_"))}


def page_from_outside():
    """WebView2 opens its page to other programs with this switch. The programs here run as an administrator, and
    then it reads its switches only from the part of the registry that administrators write."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments") as k:
        winreg.SetValueEx(k, "DeskMemory.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={PORT} --remote-allow-origins=*")


def start():
    began = time.monotonic()
    subprocess.Popen([str(APP / "DeskMemory.exe")], cwd=APP, env=clean_env())
    url = wait(address(), 90)
    if not url:
        raise RuntimeError("no window opened")
    say(f"   the window is open after {time.monotonic() - began:.0f} s")
    return url


def again(before, seconds=90):
    """The app starts itself again."""
    began = time.monotonic()
    url = wait(address(before), seconds)
    if not url:
        raise RuntimeError("the app did not come back")
    left = [p for p in before if p in pids()]
    say(f"   it came back by itself after {time.monotonic() - began:.0f} s" + (f", still there: {left}" if left else ""))
    return url


def stop():
    import psutil
    for p in programs():
        try:
            p.kill()
        except psutil.Error:
            pass
    wait(lambda: not programs(), 20)
    time.sleep(1)


def state(url):
    return call(url, "/api/lock").get("rescue")


def finds(url, word):
    try:
        return bool(call(url, f"/api/search?q={word}")["hits"])
    except (urllib.error.HTTPError, KeyError):
        return False


def page(pw, seconds=60):
    """The page in the real window."""
    why = []

    def look():
        try:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        except Exception as e:
            why[:] = [str(e)[:300]]
            return None
        why[:] = [str([x.url for c in browser.contexts for x in c.pages])]
        for context in browser.contexts:
            for p in context.pages:
                if p.url.startswith("http://127.0.0.1:"):
                    p.set_default_timeout(20000)
                    return p
        browser.close()
    p = wait(look, seconds, 1)
    if not p:
        import psutil
        for x in psutil.process_iter(["name", "cmdline"]):
            if x.info["name"] == "msedgewebview2.exe" and "--type=" not in " ".join(x.info["cmdline"] or []):
                say("   ", " ".join(x.info["cmdline"])[:1200])
        raise RuntimeError(f"the window's page can't be reached: {why}")
    return p


def log(n=40):
    f = DATA / "deskmemory.log"
    if f.is_file():
        return f.read_text("utf-8", "replace").splitlines()[-n:]
    return []


def said(words):
    return any(words in line for line in log(400))


def folders():
    for p in sorted(LOCAL.glob("DeskMemory*")):
        say(f"      {p.name}:", ", ".join(q.name for q in sorted(p.iterdir()))[:700] if p.is_dir() else "")


def photo(name):
    """The app's window as Windows draws it."""
    import win32gui
    import win32process
    import win32ui
    from PIL import Image
    mine, found = set(pids()), []

    def look(h, _):
        if (win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine
                and win32gui.GetClassName(h).startswith("WindowsForms")):
            found.append(h)
        return True
    win32gui.EnumWindows(look, None)
    if not found:
        return say("   no window to photograph")
    left, top, right, bottom = win32gui.GetWindowRect(found[0])
    src = win32ui.CreateDCFromHandle(win32gui.GetWindowDC(found[0]))
    mem, bmp = src.CreateCompatibleDC(), win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, right - left, bottom - top)
    mem.SelectObject(bmp)
    ctypes.windll.user32.PrintWindow(found[0], mem.GetSafeHdc(), 2)
    im = Image.frombuffer("RGB", (right - left, bottom - top), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    say(f"   window {im.size}, {len(im.getcolors(1 << 24) or [])} colours")
    send(im, name)


def send(im, name):
    im.thumbnail((1200, 1200))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=80)
    text = base64.b64encode(buf.getvalue()).decode()
    for i in range(0, len(text), 4000):
        say(f"PHOTO {name} {i // 4000:03d} {text[i:i + 4000]}")


def screen(name):
    try:
        from PIL import ImageGrab
        send(ImageGrab.grab(), name)
    except Exception as exc:
        say("   no photo:", exc)


CHANGING = """
import tkinter as tk, random
t = tk.Tk(); t.title("Quagga notes"); t.geometry("900x560+40+40")
w = tk.Label(t, font=("Consolas", 22), justify="left"); w.pack(expand=True)
def go():
    w["text"] = "\\n".join("Quaggaword " + " ".join(random.choice(("lunch","river","planet","window","garden","coffee")) + str(random.randint(100, 999)) for _ in range(3)) for _ in range(9))
    t.after(4000, go)
go(); t.mainloop()
"""


def in_front():
    import win32gui
    return win32gui.GetWindowText(win32gui.GetForegroundWindow())


def out_of_the_way():
    """The user works in another program. (The app doesn't record its own window.)"""
    import win32con
    import win32gui
    import win32process
    mine = set(pids())

    def look(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine and win32gui.GetWindowText(h):
            win32gui.ShowWindow(h, win32con.SW_MINIMIZE)
        return True
    win32gui.EnumWindows(look, None)


class changing:
    """Something new on the screen every four seconds."""
    def __enter__(self):
        time.sleep(3)
        out_of_the_way()
        (WORK / "changing.py").write_text(CHANGING)
        self.p = subprocess.Popen([sys.executable, str(WORK / "changing.py")])
        time.sleep(2)
        say(f"   in front: {in_front()!r}")

    def __exit__(self, *_):
        self.p.kill()


# ---- the stories -----------------------------------------------------------------------------------
def nothing_wrong(pw):
    memory()
    url = start()
    check("no recovery page", state(url) is None)
    check("the records are there", finds(url, "oldzebra"))
    check("the key has its copy", (DATA / "key.copy.dpapi").read_bytes() == (DATA / "key.dpapi").read_bytes())
    check("so have the settings", (DATA / "settings.copy.json").read_bytes() == (DATA / "settings.json").read_bytes())
    with changing():
        check("it records", bool(wait(lambda: finds(url, "Quaggaword"), 90, 2)), log(12))


def key_damaged(pw):
    memory()
    start(), stop()
    good = (DATA / "key.dpapi").read_bytes()
    zeros("key.dpapi")
    url = start()
    check("it opens as always", state(url) is None and finds(url, "oldzebra"))
    check("the key is mended", (DATA / "key.dpapi").read_bytes() == good and said("key mended"), log(10))


def both_keys_damaged(pw):
    memory()
    start(), stop()
    good = (DATA / "key.dpapi").read_bytes()
    zeros("key.dpapi", "key.copy.dpapi")
    url = start()
    now = state(url)
    check("the recovery page, and why", bool(now) and now["kind"] == "damaged" and now["ways"], now)
    p = page(pw)
    p.wait_for_selector("#rcCloud")
    time.sleep(2)
    photo("damaged")
    words = p.inner_text(".rcbox")
    check("in the user's language", "打不开你的记忆" in words and "从备份文件恢复" in words, words)
    p.click("#rcAgain")
    check("trying again says it still can't", bool(wait(lambda: "还是打不开" in p.inner_text(".rcbox"), 30)))
    check("nothing was changed", (DATA / "key.dpapi").read_bytes().strip(b"\0") == b"" and not olds())
    (DATA / "key.dpapi").write_bytes(good)                       # the user has found the right file
    before = pids()
    p.click("#rcAgain")
    url = again(before)
    check("with the right key it goes on", state(url) is None and finds(url, "oldzebra"), state(url))


def start_over(pw):
    memory()
    start(), stop()
    noise()
    url = start()
    check("the recovery page", (state(url) or {}).get("kind") == "damaged", state(url))
    p = page(pw)
    p.click("#rcNew")
    p.wait_for_selector("#modal.on")
    time.sleep(1)
    photo("ask")
    before, size = pids(), DB.stat().st_size
    p.click("#cbYes")
    url = again(before)
    folders()
    check("a new memory is open", state(url) is None and not finds(url, "oldzebra"))
    kept = olds()
    check("the old one is kept beside it", len(kept) == 1 and (kept[0] / "screenmemory.db").stat().st_size == size, kept)
    from deskmemory import privacy
    s = privacy.load_settings(DATA)
    check("with the settings", s.ui_lang == "zh-Hans" and s.exclude_apps == ["bank.exe"], (s.ui_lang, s.exclude_apps))
    p = page(pw)
    wait(lambda: p.evaluate("() => typeof popReady !== 'undefined' && popReady"), 40)
    p.evaluate("async () => { document.querySelector('#wkPop')?.remove(); await loadNotices(); toggleNotices(); }")
    time.sleep(1.5)
    photo("kept")
    check("the speaker says where the old files are", kept[0].name in p.inner_text("#npanel"), p.inner_text("#npanel"))
    with changing():
        check("it records again", bool(wait(lambda: finds(url, "Quaggaword"), 90, 2)), log(12))


def from_a_file(pw):
    memory()
    start(), stop()
    noise()
    url = start()
    p = page(pw)
    before = pids()
    p.click("#rcFile")
    url = again(before)
    p = page(pw)
    check("it goes on at the backup file", bool(wait(lambda: p.evaluate("() => page") == "set:backup", 40)))
    time.sleep(2)
    photo("file")
    call(url, "/api/restore/start", {"file": str(WORK / "demo.smbak"), "code": (WORK / "demo.code").read_text()})
    ready = wait(lambda: (lambda s: s if not s["busy"] else None)(call(url, "/api/restore/state")), 90)
    check("the backup is unpacked", bool(ready and ready["ready"]), ready)
    before = pids()
    say("   'Restart now':", call(url, "/api/restore/apply", {}))
    url = again(before)
    folders()
    check("the records of the backup are there", finds(url, "backupzebra") and not finds(url, "oldzebra"))
    check("both old folders are kept", len(olds()) == 2, olds())


def in_use(pw, name="screenmemory.db"):
    import win32con
    import win32file
    memory()
    start(), stop()
    held = win32file.CreateFile(str(DATA / name), win32con.GENERIC_READ, 0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        url = start()
        now = state(url)
        check(f"{name} in use by another program: the page asks for patience", bool(now) and now["kind"] == "busy" and not now["ways"], now)
        if name == "screenmemory.db":
            page(pw).wait_for_selector("#rcAgain")
            time.sleep(1)
            photo("busy")
        before = pids()
    finally:
        held.Close()
    url = again(before)
    check("it goes on by itself", state(url) is None and finds(url, "oldzebra"), state(url))
    check("nothing was replaced", not olds() and not list(DATA.glob("*damaged*")), olds())


def key_in_use(pw):
    in_use(pw, "key.dpapi")


def folder_in_use(pw):
    """A new memory is picked, and another program still has a file of the old folder open."""
    memory()
    start(), stop()
    noise()
    url = start()
    p = page(pw)
    held = open(DATA / "settings.json", "rb")
    before = pids()
    p.click("#rcNew")
    p.click("#cbYes")
    url = again(before)
    now = state(url)
    check("the page says the old files are in use", bool(now) and now["stuck"], now)
    p = page(pw)
    p.wait_for_selector("#rcAgain")
    time.sleep(1)
    photo("stuck")
    held.close()
    before = pids()
    p.click("#rcAgain")
    url = again(before)
    check("then it goes on", state(url) is None and len(olds()) == 1, (state(url), olds()))


def damage_further_on(pw):
    """The memory opens, and the damage shows only when the recorder saves something."""
    _, root = memory(n=300)
    start(), stop()
    noise(root, 1)
    url = start()
    check("it opens at first", state(url) is None, state(url))
    before = pids()
    began = time.monotonic()
    old, url = url, None
    with changing():
        while not url and time.monotonic() - began < 200:
            url = wait(address(before), 20)
            if not url:
                try:
                    say(f"   {time.monotonic() - began:.0f} s, in front: {in_front()!r},", call(old, "/api/system")["recorder"])
                except Exception as e:
                    say("   no answer:", type(e).__name__)
    if not url:
        raise RuntimeError("the app did not come back")
    say(f"   {time.monotonic() - began:.0f} s after the window opened")
    check("the app shows the recovery page by itself", (state(url) or {}).get("kind") == "damaged", state(url))
    p = page(pw)
    before = pids()
    p.click("#rcNew")
    p.click("#cbYes")
    url = again(before)
    check("a new memory is open", state(url) is None and len(olds()) == 1, state(url))
    with changing():
        check("it records again", bool(wait(lambda: finds(url, "Quaggaword"), 90, 2)), log(12))


def damage_further_on_in_words(pw):
    """The same from the source: the packaged app writes no details into its log."""
    _, root = memory(n=300)
    start(), stop()
    noise(root, 1)
    said = open(WORK / "source.txt", "w+b")
    subprocess.Popen([sys.executable, "-X", "utf8", "-u", "-m", "deskmemory", "tray"], cwd=ROOT, env=clean_env(), stdout=said, stderr=said)
    try:
        time.sleep(5)
        import win32con, win32gui
        win32gui.EnumWindows(lambda h, _: (win32gui.ShowWindow(h, win32con.SW_MINIMIZE)
                                           if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h) == "DeskMemory" else None) or True, None)
        with changing():
            time.sleep(45)
    finally:
        import psutil
        for x in psutil.process_iter(["cmdline"]):
            if "deskmemory" in (x.info["cmdline"] or []):
                x.kill()
        said.seek(0)
        for line in said.read().decode("utf-8", "replace").splitlines()[:120]:
            say("   |", line[:300])
        said.close()


def settings_damaged(pw):
    memory()
    start(), stop()
    zeros("settings.json")
    url = start()
    s = call(url, "/api/settings")
    check("the settings are back", s["lang"] == "zh-Hans" and s["capture_enabled"] is True and not s["settings_lost"], s)
    check("the speaker says so", any(x["kind"] == "settings" and x["args"] == ["copy"] for x in call(url, "/api/notices")["items"]))


def settings_lost(pw):
    memory()
    start(), stop()
    zeros("settings.json", "settings.copy.json")
    url = start()
    s = call(url, "/api/settings")
    check("it opens, and records nothing", s["settings_lost"] and s["capture_enabled"] is None, s)
    say("   language now:", s["lang"], "| sign-in window:", not s["skip_login"])
    time.sleep(3)
    screen("settings-lost")


STORIES = (nothing_wrong, key_damaged, both_keys_damaged, start_over, from_a_file, in_use, key_in_use, folder_in_use,
           damage_further_on, damage_further_on_in_words, settings_damaged, settings_lost)


def clean():
    stop()
    for p in list(LOCAL.glob("DeskMemory*")):
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()
    left = list(LOCAL.glob("DeskMemory*"))
    if left:
        say("   not removed:", left)


def main():
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright", "pywin32", "psutil"], check=True)
    # Nothing here may reach the real server.
    with open(r"C:\Windows\System32\drivers\etc\hosts", "a", encoding="ascii") as f:
        f.write("\n127.0.0.1 screenmemory-relay-652175643972.us-west1.run.app\n")
    page_from_outside()
    WORK.mkdir(exist_ok=True)
    backup_file()
    from playwright.sync_api import sync_playwright
    only = sys.argv[1:]
    for story in STORIES:
        if only and story.__name__ not in only:
            continue
        clean()
        say(f"\n################ {story.__name__}")
        began = time.monotonic()
        try:
            with sync_playwright() as pw:
                story(pw)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            problems.append(f"{story.__name__} stopped early")
            folders()
            say("\n".join(log()))
            screen("trouble-" + story.__name__)
        say(f"   {time.monotonic() - began:.0f} s")
    clean()
    say("\n################", "EVERYTHING PASSED" if not problems else f"{len(problems)} PROBLEMS: {problems}")


if __name__ == "__main__":
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Only on a disposable GitHub machine: this deletes data folders.")
    try:
        main()
    except Exception:
        traceback.print_exc()
