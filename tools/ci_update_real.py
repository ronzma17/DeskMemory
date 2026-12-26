"""Update DeskMemory from inside the app, in the real window, with the real release on GitHub, on a disposable GitHub
Windows machine. How long does each part take, and what is on the screen meanwhile? Invented settings only, no account,
recording off, the real server blocked. Never in main.

How to run it (temporary commits on your own branch, never merged):
 1. Copy this file to tools/ci_update_real.py. Put the newest public version in NEWEST below.
 2. tools/ci_stories.txt: one story per line, "<story> <version>".
      default 1.0.6       nothing touched: the app downloads by itself, then "Install and restart"
      click 1.0.6         automatic download off, every step is a click
      latest 1.0.7        the newest version: what "Check for updates" shows
      swapexplorer 1.0.6  only the restart, with every program and folder that changes meanwhile
      helper x            the small script that swaps the folders, started with different flags
      byhand 1.0.7        0.3.2 to 1.0.7 with a public version that has no SHA256SUMS.txt: do they offer the installer,
                          download nothing by themselves, and does the link give the checked file?
      over 1.0.7          the whole way of somebody on an old version: its real installer, the link on its update page,
                          and the newest installer opened while the app is still running
      overignore 1.0.7    the same by somebody who doesn't quit the app: "ignore and go on", then "cancel", then once more
 3. Public old versions: in tools/check_windows.py, make main() run this file and exit with its code,
    and make packaging/build.ps1 throw at the top. About 3 minutes per story.
    Code that isn't out yet: set the version to 1.0.5 in deskmemory/__init__.py and pyproject.toml (lower than the newest
    public one), empty make_msix.ps1 and build_installer.ps1, and let tools/check_windows_bundle.py run this file
    at the end instead of its own checks. It then uses the build in dist/. About 5 minutes.
 4. gh api -X POST repos/ronzma17/deskmemory/actions/workflows/windows-preflight.yml/dispatches -f ref=<branch>
 5. Read the job's log. Photos are in it as lines "PHOTO <name> <part> <base64>".
"""
import base64
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME = LOCAL / "Programs" / "DeskMemory"          # where DeskMemory-Setup.exe puts it
APP = HOME / "program"
DATA = LOCAL / "DeskMemory"
WORK = Path("C:/dmupd")
PORT = 9333
NEWEST = "1.0.9"
problems, table = [], []


def say(*words):
    print(*words, flush=True)


def check(what, ok, extra=""):
    say(f"   {'PASS' if ok else 'FAIL'}  {what}{'  ' + str(extra)[:900] if extra and not ok else ''}")
    if not ok:
        problems.append(what)
    return ok


def wait(what, seconds=60, every=.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


# ---- the installed app -----------------------------------------------------------------------------
def package(version):
    f = WORK / f"DeskMemory-{version}-windows-x64.zip"
    built = ROOT / "dist" / "DeskMemory"
    if not f.exists() and built.is_dir() and version == json.loads((ROOT / "build/msix-build.json").read_text())["version"]:
        with zipfile.ZipFile(f, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as out:      # what this branch just built
            for path in sorted(built.rglob("*")):
                if path.is_file():
                    out.write(path, path.relative_to(built.parent))
        say(f"   {version} is the build of this branch")
    if not f.exists():
        base = f"https://github.com/ronzma17/DeskMemory/releases/download/v{version}/"
        with urllib.request.urlopen(base + "SHA256SUMS.txt", timeout=60) as r:
            sums = r.read().decode()
        with urllib.request.urlopen(base + f.name, timeout=120) as r, open(f, "wb") as out:
            shutil.copyfileobj(r, out)
        want = [x.split()[0] for x in sums.splitlines() if x.split()[-1].lstrip("*") == f.name][0]
        if hashlib.sha256(f.read_bytes()).hexdigest() != want:
            raise RuntimeError("bad package")
    return f


def install(version):
    """The same files in the same place as DeskMemory-Setup.exe leaves them."""
    HOME.mkdir(parents=True)
    with zipfile.ZipFile(package(version)) as z:
        z.extractall(HOME)
        files, size = len(z.namelist()), sum(x.file_size for x in z.infolist())
    (HOME / "DeskMemory").rename(APP)
    (HOME / "DeskMemory.setup").write_text("en")
    say(f"   installed {version}: {files} files, {size / 1048576:.0f} MB")


def settings():
    DATA.mkdir(parents=True)
    (DATA / "settings.json").write_text(json.dumps({"version": 2, "skip_login": True, "ui_lang": "zh-Hans", "theme": "light"}), "utf-8")
    from deskmemory import consent
    consent.configure(DATA, False)


def programs():
    import psutil
    return [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "deskmemory.exe"]


def pids():
    return [p.pid for p in programs()]


def call(url, path, body=None):
    base, token = url.split("/?t=")
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


def address(before=()):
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


def page_from_outside():
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments") as k:
        winreg.SetValueEx(k, "DeskMemory.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={PORT} --remote-allow-origins=*")


def by_explorer(program, folder, words=""):
    """Explorer itself starts it, with the person's own environment and not this job's."""
    script = f"""
$w = [Activator]::CreateInstance([Type]::GetTypeFromCLSID('9BA05972-F6A8-11CF-A442-00A0C90A8F39'))
$h = 0
$d = $w.FindWindowSW(0, 0, 8, [ref]$h, 1)
$d.Document.Application.ShellExecute('{program}', '{words}', '{folder}', 'open', 1)
"""
    r = subprocess.run(["powershell", "-NoProfile", "-EncodedCommand", base64.b64encode(script.encode("utf-16-le")).decode()],
                       capture_output=True, text=True, timeout=60)
    if r.returncode or "Exception" in r.stderr:
        say("   Explorer said:", r.returncode, r.stderr[-600:])


def start():
    began = time.monotonic()
    by_explorer(APP / "DeskMemory.exe", APP)
    url = wait(address(), 90)
    if not url:
        raise RuntimeError("no window opened")
    say(f"   the window is open after {time.monotonic() - began:.1f} s")
    return url


def stop():
    import psutil
    for p in programs() + installing():
        try:
            p.kill()
        except psutil.Error:
            pass
    wait(lambda: not programs(), 20)
    time.sleep(1)


def page(pw, seconds=60):
    why = []

    def look():
        try:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
        except Exception as e:
            why[:] = [str(e)[:300]]
            return None
        for context in browser.contexts:
            for p in context.pages:
                if p.url.startswith("http://127.0.0.1:"):
                    p.set_default_timeout(30000)
                    return p
        browser.close()
    p = wait(look, seconds, .3)
    if not p:
        raise RuntimeError(f"the window's page can't be reached: {why}")
    return p


def windows():
    """Every window of ours a person can see now."""
    import win32gui
    import win32process
    mine, found = set(pids()), []

    def look(h, _):
        if (win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine and win32gui.GetWindowText(h)
                and not win32gui.IsIconic(h)):
            l, t, r, b = win32gui.GetWindowRect(h)
            if r - l > 200 and b - t > 200:
                found.append((win32gui.GetWindowText(h), r - l, b - t))
        return True
    win32gui.EnumWindows(look, None)
    return found


def send(im, name):
    im.thumbnail((1280, 1280))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=78)
    text = base64.b64encode(buf.getvalue()).decode()
    for i in range(0, len(text), 4000):
        say(f"PHOTO {name} {i // 4000:03d} {text[i:i + 4000]}")


def screen(name):
    try:
        from PIL import ImageGrab
        send(ImageGrab.grab(), name)
    except Exception as exc:
        say("   no photo:", exc)


WATCH = """() => {
    window.dmSeen = []; const t0 = performance.now();
    const note = () => { const box = document.querySelector('.updbox') || document.querySelector('#updRes')?.parentElement; if (!box) return;
        const x = box.innerText.replace(/\\s*\\n+\\s*/g, ' / ').slice(0, 260);
        if (!dmSeen.length || dmSeen.at(-1)[1] !== x) dmSeen.push([Math.round(performance.now() - t0), x]); };
    window.dmNote = setInterval(note, 25); note();
}"""


def seen(p, what):
    say(f"   {what}, over time:")
    last = ""
    rows = p.evaluate("() => dmSeen")
    import re
    for i, (t, x) in enumerate(rows):
        kind = re.sub(r"[\d.]+ ?(%|/|MB)[\d. /MB%]*", "#", x)
        nxt = re.sub(r"[\d.]+ ?(%|/|MB)[\d. /MB%]*", "#", rows[i + 1][1]) if i + 1 < len(rows) else None
        if kind != last or kind != nxt:
            say(f"     {t:>6} ms  {x}")
        last = kind
    return rows


def quiet_flags(url, download, version):
    for name, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("boot_ask", "off"),
                        ("signin_ask", "1"), ("nudge", f"{int(time.time())}:signin"), ("upd_download", download), ("seen", version)):
        try:
            call(url, "/api/flag", {"name": name, "value": value})
        except Exception as e:
            say("   flag", name, type(e).__name__)


def ready(p):
    p.wait_for_function("() => !document.body.matches('.boot,.prewel') && !!document.querySelector('#gearBtn')", timeout=40000)
    p.wait_for_timeout(400)
    if p.query_selector(".auth-page"):
        raise RuntimeError("the sign-in page is up")


def bell(p, name):
    """The red dot on the speaker, and what is behind it."""
    p.wait_for_timeout(1500)
    p.evaluate("() => { const m = document.querySelector('#modal'); m.classList.remove('on', 'top'); }")
    p.wait_for_timeout(1500)
    dot = p.evaluate("() => document.querySelector('#bellBtn').classList.contains('hasnew')")
    gear = p.evaluate("() => document.querySelector('#gearBtn').classList.contains('hasnew')")
    say(f"   {name}: dot on the speaker {dot}, dot on the gear {gear}, notes {p.evaluate('() => JSON.stringify(notices.items.map(x => [x.kind, x.args, x.read]))')}")
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), name.replace(" ", "-"))
    p.evaluate("() => document.querySelector('#bellBtn').click()")
    p.wait_for_timeout(800)
    say("      opened:", repr(p.evaluate("() => (document.querySelector('#npanel')?.innerText || '').replace(/\\s*\\n+\\s*/g, ' / ').slice(0, 400)")))
    p.screenshot(path=str(WORK / "x.png"))
    send(Image.open(WORK / "x.png"), name.replace(" ", "-") + "-open")
    p.evaluate("() => { closeNotices(); }")
    p.wait_for_timeout(800)
    say("      dot after opening it:", p.evaluate("() => document.querySelector('#bellBtn').classList.contains('hasnew')"))


def swap(pw, version, press):
    """From the click on "install" to the new version on the screen."""
    before = pids()
    began = time.monotonic()
    press()
    gone = None
    url = None
    look = address(before)
    end = time.monotonic() + 150
    while time.monotonic() < end and not url:
        if gone is None and not windows():
            gone = time.monotonic() - began
            screen(f"{version}-nothing-to-see")
        url = look()
        time.sleep(.15)
    if not url:
        raise RuntimeError("the app did not come back")
    p = page(pw)
    ready(p)
    back = time.monotonic() - began
    say(f"   window gone after {gone if gone is None else round(gone, 1)} s, the new version is on the screen after {back:.1f} s")
    now = call(url, "/api/changelog")["version"]
    check(f"{version} is now {NEWEST}", now == NEWEST, now)
    left = [x.name for x in HOME.iterdir()]
    check("nothing is left behind in the program folder", sorted(left) == ["DeskMemory.setup", "program"], left)
    p.wait_for_timeout(2500)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-after")
    return url, p, gone, back


# ---- the stories -----------------------------------------------------------------------------------
def begin(version, download):
    install(version)
    settings()
    url = start()
    quiet_flags(url, download, version)
    stop()
    return start()


def click(pw, version):
    """Automatic download off: every step is a click of the user."""
    begin(version, "0")
    p = page(pw)
    ready(p)
    if version == "1.0.6" and wait(lambda: p.query_selector("#updToast.on"), 12):
        p.screenshot(path=str(WORK / "x.png"))
        from PIL import Image
        send(Image.open(WORK / "x.png"), f"{version}-toast")
        p.wait_for_selector("#updToast", state="detached", timeout=30000)      # nobody clicked it
        say("   the corner note 'is out' faded away unclicked")
        bell(p, f"{version} knows about {NEWEST}, note not clicked")
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.wait_for_timeout(2500)
    p.evaluate("() => { document.querySelector('#updToast button')?.click(); }")
    p.wait_for_timeout(500)
    p.evaluate(WATCH)
    p.click("#updGo")
    p.wait_for_timeout(400)
    p.wait_for_function("() => !document.querySelector('#updGo').disabled", timeout=60000)
    rows = seen(p, "Check for updates")
    checked = rows[-1][0]
    text = p.inner_text("#updRes")
    for _ in range(4):
        if NEWEST in text:
            break
        say("   GitHub didn't answer, once more:", repr(text[:200]))        # these machines share their address with many
        time.sleep(30)
        p.click("#updGo")
        p.wait_for_timeout(8000)
        text = p.inner_text("#updRes")
    check(f"{version} finds {NEWEST}", NEWEST in text and bool(p.query_selector("#updOne")), text)
    p.evaluate("() => { clearInterval(dmNote); }")
    p.evaluate(WATCH)
    p.click("#updOne")
    shot = False
    end = time.monotonic() + 180
    while time.monotonic() < end:
        state = p.evaluate("() => releaseState.phase")
        if not shot and state in ("downloading", "checking"):
            p.screenshot(path=str(WORK / "x.png"))
            from PIL import Image
            send(Image.open(WORK / "x.png"), f"{version}-downloading")
            shot = True
        if state in ("ready", "error"):
            break
        time.sleep(.1)
    p.wait_for_timeout(700)
    rows = seen(p, "Download update")
    check("downloaded and verified", p.evaluate("() => releaseState.phase") == "ready", p.evaluate("() => JSON.stringify(releaseState)"))
    first = next((t for t, x in rows if "校验" in x or "检查下载" in x), None)
    done = rows[-1][0]
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-ready")
    url, p, gone, back = swap(pw, version, lambda: p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelector('#updOne').click(); }"))
    table.append((version, "click", checked, first, done, gone, back))
    bell(p, f"{version} updated by clicking")


def default(pw, version):
    """Nothing touched: the app downloads by itself."""
    url = begin(version, "1")
    opened = time.monotonic()
    p = page(pw)
    ready(p)
    shown = wait(lambda: p.evaluate("() => releaseState.phase === 'ready' && !!document.querySelector('#updToast.releaseCard')"), 150)
    check(f"{version}: downloaded by itself, the corner card shows", bool(shown), p.evaluate("() => JSON.stringify(releaseState)"))
    took = time.monotonic() - opened
    say(f"   {took:.0f} s after the window opened")
    p.wait_for_timeout(600)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-card")
    p.evaluate("() => document.querySelector('#updToast [data-later]')?.click()")
    bell(p, f"{version} waiting to be installed")
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updOne")
    p.wait_for_timeout(1000)
    url, p, gone, back = swap(pw, version, lambda: p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelector('#updOne').click(); }"))
    table.append((version, "default", None, None, round(took * 1000), gone, back))
    bell(p, f"{version} updated by itself")


def latest(pw, version):
    begin(version, "1")
    p = page(pw)
    ready(p)
    p.wait_for_timeout(3000)
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.wait_for_timeout(2500)
    for _ in range(3):
        p.evaluate(WATCH)
        p.click("#updGo")
        p.wait_for_timeout(300)
        p.wait_for_function("() => !document.querySelector('#updGo').disabled", timeout=60000)
        seen(p, "Check for updates")
        p.evaluate("() => { clearInterval(dmNote); }")
        time.sleep(2)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-latest")
    bell(p, f"{version} nothing newer")


def byhand(pw, version):
    """The old version must not fetch the update by itself any more (it would close for good). It links to the installer."""
    begin(version, "1")
    p = page(pw)
    ready(p)
    time.sleep(40)                                              # the tray looks 20 s after the start
    state = p.evaluate("async () => JSON.stringify(await api('/api/update/progress'))")
    check(f"{version} downloads nothing by itself", json.loads(state)["phase"] == "idle", state)
    check("nothing waits in the update folder", not list((DATA / "update").glob("*")) if (DATA / "update").exists() else True)
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.wait_for_timeout(1500)
    for _ in range(4):
        p.click("#updGo")
        p.wait_for_timeout(8000)
        if NEWEST in p.inner_text("#updRes"):
            break
        time.sleep(30)                                          # these machines share their address with many
    say("   shows:", repr(p.inner_text("#updRes")[:700]))
    check(f"{version} finds {NEWEST}", NEWEST in p.inner_text("#updRes"))
    check("no button that updates in the app", not p.query_selector("#updOne"))
    link = p.evaluate("() => [...document.querySelectorAll('#updRes a')].map(a => a.href)")
    say("   links:", link)
    setup = [x for x in link if x.endswith("Setup.exe")]
    if setup:
        base = f"https://github.com/ronzma17/DeskMemory/releases/download/v{NEWEST}/"
        with urllib.request.urlopen(base + f"DeskMemory-{NEWEST}-windows-x64.zip.sha256", timeout=60) as r:
            sums = {x.split()[1]: x.split()[0] for x in r.read().decode().splitlines()}
        with urllib.request.urlopen(setup[0], timeout=120) as r:
            got = hashlib.sha256(r.read()).hexdigest()
        check("the link gives the checked installer", sums.get(setup[0].rsplit("/", 1)[1]) == got, got)
    else:
        check("it sends people to the website", any("mydeskmemory.com" in x for x in link), link)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-byhand")


def text_of(hwnd):
    """Also of another program's button, where GetWindowText only knows its own."""
    n = ctypes.windll.user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0E, None, None)                      # WM_GETTEXTLENGTH
    if not 0 < n < 3000:
        return ""
    buffer = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0D, ctypes.c_void_p(n + 1), buffer)      # WM_GETTEXT
    return buffer.value


def installing():
    import psutil
    return [q for q in psutil.process_iter(["name"]) if (q.info["name"] or "").lower().startswith("deskmemory-") and "setup" in q.info["name"].lower()]


def dialogs():
    """The installer's windows, the front one first: (window, title, [(child, class, text)])."""
    import win32gui
    import win32process
    mine, found = {q.pid for q in installing()}, []

    def look(h, _):
        if not win32gui.IsWindowVisible(h) or win32process.GetWindowThreadProcessId(h)[1] not in mine:
            return True
        kids = []
        try:
            win32gui.EnumChildWindows(h, lambda c, _: kids.append((c, win32gui.GetClassName(c), text_of(c)))
                                      if win32gui.IsWindowVisible(c) and win32gui.IsWindowEnabled(c) else None, None)
        except Exception:
            pass
        if kids:
            found.append((h, win32gui.GetWindowText(h), kids))
        return True
    win32gui.EnumWindows(look, None)
    return found


def quit_from_tray():
    """A right click on the brain, then the last line of its menu: Quit DeskMemory."""
    import win32gui
    icons = []
    win32gui.EnumWindows(lambda h, _: icons.append(h) if win32gui.GetClassName(h).endswith("SystemTrayIcon") else None, None)
    for icon in icons:                                         # one of them is only there for the menu
        win32gui.PostMessage(icon, 0x400 + 11, 0, 0x205)
    menu = wait(lambda: win32gui.FindWindow("#32768", None), 10)
    time.sleep(1)
    screen(f"tray-menu-{int(time.monotonic())}")
    for key in (0x26, 0x0D) if menu else ():                   # up: the last one, Enter
        win32gui.PostMessage(menu, 0x100, key, 0)
        time.sleep(.4)
    began = time.monotonic()
    gone = wait(lambda: not programs(), 40)
    say(f"   quit from the tray: menu {bool(menu)}, everything ended: {bool(gone)}, after {time.monotonic() - began:.0f} s")
    return bool(gone)


def wizard(setup, name, ignore=False):
    """Through the installer, the way somebody at the computer does. Returns True when it could not close the app.
    ignore: this person doesn't quit the app. They press "ignore and go on", and "cancel" at the third problem."""
    import win32gui
    by_explorer(setup, setup.parent, f"/LANG=zh /LOG={WORK / (name + '.txt')}")
    if not wait(installing, 40):
        raise RuntimeError("the installer did not start")
    began, last, troubles, photos = time.monotonic(), None, 0, 0
    while installing() and time.monotonic() - began < 200:
        time.sleep(1.2)
        shown = dialogs()
        if not shown:
            continue
        for w in reversed(shown):                                               # in front, where a person has it
            win32gui.SetWindowPos(w[0], -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        window, title, kids = shown[0]
        words = [t.replace("\r\n", " / ")[:240] for _, _, t in kids if t]
        if words != last and not any("正在提取文件" in w for w in words):
            say(f"     {time.monotonic() - began:5.0f} s  [{title}]", words)
            if photos < 16:
                photos += 1
                time.sleep(.5)
                screen(f"{name}-wizard-{photos:02d}")
        last = words

        def press(*starts):
            for start_of in starts:
                go = [c for c, k, t in kids if "Button" in k and "Radio" not in k and "Check" not in k and t.lstrip("&").startswith(start_of)]
                if go:
                    win32gui.PostMessage(go[0], 0xF5, 0, 0)
                    return True
            return False
        if any(t.startswith("忽略错误并继续") or t.startswith("跳过此文件") for t in words):
            troubles += 1
            say(f"   problem {troubles}: it can't replace the running app:", [(q.pid, q.name()) for q in programs()])
            if ignore:
                press("取消安装") if troubles >= 3 else press("忽略错误并继续", "跳过此文件")
                time.sleep(1)
                continue
            if troubles == 1:
                quit_from_tray()
            press("重试")
            time.sleep(1)
            continue
        agree = [c for c, k, t in kids if "CheckBox" in k and "我同意" in t]
        if agree and win32gui.SendMessage(agree[0], 0xF0, 0, 0) != 1:           # BM_GETCHECK
            win32gui.PostMessage(agree[0], 0xF5, 0, 0)                          # BM_CLICK
            time.sleep(.5)
        press("完成", "安装", "下一步", "确定", "是", "OK")
    if installing():
        screen(f"{name}-stuck")
        raise RuntimeError(f"the installer of {name} is stuck")
    say(f"   the installer of {name} is done after {time.monotonic() - began:.0f} s, problems with the running app: {troubles}")
    f = WORK / (name + ".txt")
    if f.is_file():
        lines = f.read_text("utf-8-sig", "replace").splitlines()
        for x in [x for x in lines if any(w in x for w in ("RestartManager", "shut down", "essage box", "ask dialog", "DeleteFile", "MoveFile", "failed", "User chose", "Rolling", "canceled", "aborted", "exit code"))][:60]:
            say("       ", x[:300])
    return troubles > 0


def overignore(pw, version):
    over(pw, version, ignore=True)


def over(pw, version, ignore=False):
    """The way people on an old version have to go now."""
    base = "https://github.com/ronzma17/DeskMemory/releases/download"
    old = WORK / "DeskMemory-old-Setup.exe"
    urllib.request.urlretrieve(f"{base}/v{version}/DeskMemory-Setup.exe", old)
    settings()
    say(f"   the installer of {version}")
    wizard(old, version)
    url = wait(address(), 90)
    if not url:
        raise RuntimeError(f"{version} did not open")
    quiet_flags(url, "1", version)
    call(url, "/api/notes", {"kind": "site", "domain": "example.com", "text": "周六的两张票"})
    stop()
    url = start()
    p = page(pw)
    ready(p)
    check(f"{version} runs", call(url, "/api/changelog")["version"] == version)
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    for _ in range(5):
        p.click("#updGo")
        p.wait_for_timeout(8000)
        if NEWEST in p.inner_text("#updRes"):
            break
        time.sleep(30)
    links = p.evaluate("() => [...document.querySelectorAll('#updRes a')].map(a => a.href)")
    say("   its update page:", repr(p.inner_text("#updRes")[:500]), links)
    setup = [x for x in links if x.endswith("Setup.exe")]
    if not check("it links to the installer", bool(setup), links):
        return
    new = WORK / "DeskMemory-new-Setup.exe"
    urllib.request.urlretrieve(setup[0], new)
    before = pids()
    say(f"   the installer of {NEWEST}, opened while the app runs:", before, windows())
    if ignore:
        wizard(new, "first-try", ignore=True)
        say("   still running:", windows(), "folder:", sorted(x.name for x in HOME.iterdir()), sorted(x.name for x in APP.iterdir()))
        stop()
        try:
            again = start()
            say("   the old app after the cancelled installation says it is", call(again, "/api/changelog")["version"])
        except Exception as e:
            check("the old app still opens after a cancelled installation", False, e)
            screen("old-app-broken")
        before = pids()
    began = time.monotonic()
    wizard(new, NEWEST)
    url = wait(address(before), 90)
    if not check("the new version opens at the end", bool(url), [(q.pid, q.cmdline()) for q in programs()]):
        screen("not-open")
        return
    say(f"   on the screen {time.monotonic() - began:.0f} s after opening the installer")
    p = page(pw)
    ready(p)
    now = call(url, "/api/changelog")["version"]
    check(f"{version} is now {NEWEST}", now == NEWEST, now)
    notes = call(url, "/api/notes")["notes"]
    check("the note written before is still there", "周六的两张票" in json.dumps(notes, ensure_ascii=False), notes)
    kept = json.loads((DATA / "settings.json").read_text("utf-8"))
    check("the settings too", (kept.get("ui_lang"), kept.get("theme")) == ("zh-Hans", "light"), kept)
    say("   folder:", sorted(x.name for x in HOME.iterdir()))
    p.wait_for_timeout(2500)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), f"{version}-over-after")
    bell(p, f"{version} replaced by the installer")
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
    p.wait_for_selector("#updGo")
    p.click("#updGo")
    p.wait_for_timeout(9000)
    say("   check for updates in the new version:", repr(p.evaluate("() => (document.querySelector('.updbox') || document.querySelector('#updRes')).innerText.replace(/\\s*\\n+\\s*/g, ' / ').slice(0, 300)")))
    p.screenshot(path=str(WORK / "x.png"))
    send(Image.open(WORK / "x.png"), f"{version}-over-check")


def look_around(seconds, done=lambda: False):
    """Everything that changes while the new version moves in: programs, folders."""
    import psutil
    began, last, end = time.monotonic(), None, time.monotonic() + seconds
    while time.monotonic() < end:
        now = []
        for q in psutil.process_iter(["name", "pid", "ppid"]):
            n = (q.info["name"] or "").lower()
            if n in ("deskmemory.exe", "powershell.exe", "deskmemory-cli.exe") or n == "msedgewebview2.exe":
                try:
                    line, cwd = " ".join(q.cmdline()), q.cwd()
                except (psutil.Error, OSError):
                    line, cwd = "?", "?"
                if n == "msedgewebview2.exe" and "--type=" in line:
                    continue
                if n == "powershell.exe" and "apply.ps1" not in line:
                    continue
                now.append(f"{n[:12]} {q.info['pid']}<{q.info['ppid']} [{line.split('.exe', 1)[-1][:60]}] cwd {str(cwd)[-32:]}")
        try:
            folders = [x.name for x in HOME.iterdir()] + ["|"] + [x.name + "/" + ",".join(y.name for y in x.iterdir())[:80] if x.is_dir() else x.name for x in (DATA / "update").iterdir()]
        except OSError as e:
            folders = [str(e)[:80]]
        state = (sorted(now), folders)
        if state != last:
            say(f"     {time.monotonic() - began:6.1f} s  {folders}")
            for x in state[0]:
                say("               ", x)
            last = state
        if done():
            say(f"     {time.monotonic() - began:6.1f} s  done")
            return True
        time.sleep(.3)
    return False


def moved(pw, version, how):
    install(version)
    settings()
    global start
    plain = start
    if how == "child":
        def start():
            subprocess.Popen([str(APP / "DeskMemory.exe")], cwd=APP, env={k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"})
            url = wait(address(), 90)
            if not url:
                raise RuntimeError("no window opened")
            return url
    if how == "shell":
        def start():
            subprocess.run(["powershell", "-NoProfile", "-Command", f"Start-Process -FilePath '{APP / 'DeskMemory.exe'}' -WorkingDirectory '{APP}'"], check=True)
            url = wait(address(), 90)
            if not url:
                raise RuntimeError("no window opened")
            return url
    try:
        url = start()
        quiet_flags(url, "1", version)
        got = wait(lambda: (lambda x: x if x.get("phase") in ("ready", "error") else None)(call(url, "/api/update/progress")), 90)
        say("   progress:", got, "check:", {k: v for k, v in call(url, "/api/update").items() if k in ("latest", "newer", "error", "self_update", "update_block")})
        if not got or got["phase"] != "ready":
            call(url, "/api/update?force=1")
            got = wait(lambda: (lambda x: x if x.get("phase") in ("ready", "error") else None)(call(url, "/api/update/progress")), 60)
            say("   again:", got)
        before = pids()
        say("   install:", call(url, "/api/update/install", {}))
        look = address(before)
        back = look_around(120, lambda: bool(look()))
        check(f"{version} {how}: the app came back", back)
        if back:
            now = call(look(), "/api/changelog")["version"]
            check(f"{version} {how}: it is {NEWEST}", now == NEWEST, now)
        for name in ("deskmemory.log", "window.log"):
            f = DATA / name
            if f.is_file():
                say(name, "\n   " + "\n   ".join(f.read_text("utf-8", "replace").splitlines()[-14:]))
    finally:
        start = plain


def helper(pw, version):
    """Why does the little program that swaps the folders end at once here? The same call, with and without this job's own settings."""
    say("   PSModulePath of this job:", os.environ.get("PSModulePath", "")[:600])
    folder = WORK / "helper"
    folder.mkdir(exist_ok=True)
    f = folder / "try.ps1"
    f.write_text("""param([string]$mark, [int]$parentId)
$ErrorActionPreference = "Stop"
"began" | Out-File "$mark.txt"
$deadline = (Get-Date).AddSeconds(90)
$x = (Get-Process -Id $parentId -ErrorAction SilentlyContinue)
"found parent: $([bool]$x)" | Out-File "$mark.txt" -Append
Start-Sleep -Milliseconds 1500
if (Test-Path -LiteralPath $mark) { exit 3 }
"ended" | Out-File "$mark.txt" -Append
""", encoding="utf-8-sig")
    clean = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    for name, env in (("job", dict(os.environ)), ("clean", clean)):
        for flags in (0x08000208, 0x08000200, 0x00000208, 0):
            mark = folder / f"{name}-{flags:x}"
            began = time.monotonic()
            q = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(f), str(mark), str(os.getpid())],
                                 creationflags=flags, close_fds=True, cwd=folder, env=env)
            code = q.wait(60)
            note = Path(f"{mark}.txt")
            say(f"   {name:5} flags {flags:#010x}: ended with {code} after {time.monotonic() - began:.1f} s:",
                note.read_text("utf-16").split("\n") if note.exists() else "nothing written")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(f), str(folder / (name + "-said")), str(os.getpid())],
                           capture_output=True, text=True, env=env, cwd=folder, timeout=60)
        say(f"   {name:5} said:", r.returncode, r.stdout[-300:], r.stderr[-900:])


def swapapi(pw, version):
    moved(pw, version, "child")


def swapexplorer(pw, version):
    moved(pw, version, "explorer")


def swapshell(pw, version):
    moved(pw, version, "shell")


def public_setup(version):
    f = WORK / f"DeskMemory-{version}-old-Setup.exe"
    if not f.exists():
        urllib.request.urlretrieve(f"https://github.com/ronzma17/DeskMemory/releases/download/v{version}/DeskMemory-Setup.exe", f)
    return f


def lived_in(version, download):
    """The public version, installed by its own installer, taking screenshots, with a note."""
    settings()
    from deskmemory import consent
    consent.configure(DATA, True)
    say(f"   the installer of {version}")
    wizard(public_setup(version), version)
    url = wait(address(), 90)
    if not url:
        raise RuntimeError(f"{version} did not open")
    quiet_flags(url, download, version)
    check(f"{version} runs", call(url, "/api/changelog")["version"] == version)
    call(url, "/api/notes", {"kind": "site", "domain": "example.com", "text": "周六的两张票"})
    for n in range(3):                                                     # something new on the screen each time
        subprocess.Popen(["notepad.exe"])
        time.sleep(12)
    taken = wait(lambda: call(url, "/api/stats")["captures"], 60)
    check("it takes screenshots", bool(taken), call(url, "/api/stats"))
    return url, taken or 0


def still_there(p, url, version, taken, name):
    now = call(url, "/api/changelog")["version"]
    check(f"{version} is now {NEWEST}", now == NEWEST, now)
    check("the note written before is still there", "周六的两张票" in json.dumps(call(url, "/api/notes")["notes"], ensure_ascii=False))
    after = call(url, "/api/stats")["captures"]
    say(f"   screenshots: {taken} before, {after} now")
    check("the screenshots too", after >= taken)
    kept = json.loads((DATA / "settings.json").read_text("utf-8"))
    check("the settings too", (kept.get("ui_lang"), kept.get("theme")) == ("zh-Hans", "light"), kept)
    left = sorted(x.name for x in HOME.iterdir())
    say("   folder:", left)
    check("nothing is left behind in the program folder", not [x for x in left if x.startswith(".deskmemory") or x.endswith(".old")], left)
    p.wait_for_timeout(2500)
    p.screenshot(path=str(WORK / "x.png"))
    from PIL import Image
    send(Image.open(WORK / "x.png"), name)


def mine(pw, version):
    """The installer that this branch built, opened while the public version runs and takes screenshots."""
    url, taken = lived_in(version, "0")
    new = WORK / "DeskMemory-new-Setup.exe"
    shutil.copyfile(ROOT / "dist" / f"DeskMemory-{NEWEST}-windows-x64-Setup.exe", new)
    before = pids()
    say("   the new installer, opened while the app runs:", before, windows())
    began = time.monotonic()
    check("the installer closes the running app by itself", not wizard(new, f"new-over-{version}"))
    url = wait(address(before), 90)
    if not check("the new version opens at the end", bool(url), [(q.pid, q.cmdline()) for q in programs()]):
        return screen("not-open")
    say(f"   on the screen {time.monotonic() - began:.0f} s after opening the installer")
    p = page(pw)
    ready(p)
    still_there(p, url, version, taken, f"{version}-new-installer")


def stand_in():
    """This machine is GitHub for the app from now on, and has this branch's packages as the newest version."""
    import datetime
    import ssl
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    names = ["api.github.com", "github.com", "release-assets.githubusercontent.com"]
    now = datetime.datetime.now(datetime.timezone.utc)
    root_key, key = (rsa.generate_private_key(65537, 2048) for _ in range(2))
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test root of this run")])

    def certificate(subject, public):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(root_name).public_key(public).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30)))
    root = (certificate(root_name, root_key.public_key()).add_extension(x509.BasicConstraints(True, None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), False).sign(root_key, hashes.SHA256()))
    site = (certificate(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "github.com")]), key.public_key()).add_extension(x509.BasicConstraints(False, None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), False).sign(root_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (WORK / "root.cer").write_bytes(root.public_bytes(pem))
    (WORK / "site.pem").write_bytes(site.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    say(subprocess.run(["certutil", "-addstore", "-f", "Root", str(WORK / "root.cer")], capture_output=True, text=True).stdout.strip()[-160:])
    dist, web = ROOT / "dist", "https://github.com/ronzma17/DeskMemory/releases"
    files = [f"DeskMemory-{NEWEST}-windows-x64-Setup.exe", f"DeskMemory-{NEWEST}-windows-x64.zip", f"DeskMemory-{NEWEST}-windows-x64.zip.sha256", "DeskMemory-Setup.exe"]
    release = [{"tag_name": f"v{NEWEST}", "draft": False, "prerelease": False, "html_url": f"{web}/tag/v{NEWEST}", "body": "- A test", "published_at": "2026-12-27T08:00:00Z",
                "assets": [{"name": n, "size": (dist / n).stat().st_size, "browser_download_url": f"{web}/download/v{NEWEST}/{n}"} for n in files]}]

    class GitHub(BaseHTTPRequestHandler):
        def do_GET(self):                                                  # noqa: N802
            host, name = self.headers.get("Host", ""), self.path.rsplit("/", 1)[-1]
            code, body, more = 404, b"{}", {}
            if host == names[0] and self.path.startswith("/repos/ronzma17/DeskMemory/releases?"):
                code, body = 200, json.dumps(release).encode()
            elif host == names[1] and name in files:
                code, more = 302, {"Location": f"https://{names[2]}/{name}"}
            elif host == names[2] and name in files:
                code, body = 200, (dist / name).read_bytes()
            self.send_response(code)
            for k, v in {**more, "Content-Length": str(len(body))}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
            say("      asked for:", code, host, self.path, "|", self.headers.get("User-Agent", ""))

        def log_message(self, *a):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 443), GitHub)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(WORK / "site.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with open(r"C:\Windows\System32\drivers\etc\hosts", "a", encoding="ascii") as f:
        f.write("\n127.0.0.1 " + " ".join(names) + "\n")
    subprocess.run(["ipconfig", "/flushdns"], capture_output=True)


def inapp(pw, version):
    """The public version finds this branch's build, downloads it and installs it by itself. The last story: GitHub is gone after it."""
    url, taken = lived_in(version, "1")
    stand_in()
    got = call(url, "/api/update?force=1")
    say("   check for updates:", {k: got.get(k) for k in ("latest", "newer", "error", "self_update", "update_block")})
    check(f"it finds {NEWEST} and can install it", got.get("latest") == NEWEST and got.get("newer") and got.get("self_update"), got)
    done = wait(lambda: (lambda x: x if x.get("phase") in ("ready", "error") else None)(call(url, "/api/update/progress")), 40)
    if not done:
        say("   not by itself yet:", call(url, "/api/update/progress"), "-> a click on Download")
        call(url, "/api/update/start", {})
        done = wait(lambda: (lambda x: x if x.get("phase") in ("ready", "error") else None)(call(url, "/api/update/progress")), 120)
    if not check("downloaded and checked", bool(done) and done["phase"] == "ready", done):
        return
    before, began = pids(), time.monotonic()
    say("   install and restart:", call(url, "/api/update/install", {}))
    url = wait(address(before), 150)
    if not check("the new version opens by itself", bool(url), [(q.pid, q.cmdline()) for q in programs()]):
        return screen("not-open")
    p = page(pw)
    ready(p)
    say(f"   on the screen {time.monotonic() - began:.1f} s after the click")
    still_there(p, url, version, taken, f"{version}-in-app")


def clean():
    stop()
    subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
    for p in (HOME, DATA):
        shutil.rmtree(p, ignore_errors=True)
    if HOME.exists() or DATA.exists():
        say("   not removed:", HOME.exists(), DATA.exists())


def main():
    if os.environ.get("DM_AGAIN") != "1":        # a fresh Python, so it finds what was just installed
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright", "pywin32", "psutil", "Pillow", "cryptography"], check=True)
        sys.exit(subprocess.run([sys.executable, "-X", "utf8", __file__], env={**os.environ, "DM_AGAIN": "1"}).returncode)
    with open(r"C:\Windows\System32\drivers\etc\hosts", "a", encoding="ascii") as f:
        f.write("\n127.0.0.1 screenmemory-relay-652175643972.us-west1.run.app\n")
    page_from_outside()
    WORK.mkdir(exist_ok=True)
    if (ROOT / "tools" / "ci_defender.txt").exists():        # like a real computer: every new file is looked at
        got = subprocess.run(["powershell", "-NoProfile", "-Command",
            "Set-MpPreference -DisableRealtimeMonitoring $false; Set-MpPreference -DisableIOAVProtection $false; "
            "(Get-MpPreference).ExclusionPath | ForEach-Object { Remove-MpPreference -ExclusionPath $_ }; Start-Sleep 5; "
            "(Get-MpPreference).ExclusionPath"], capture_output=True, text=True)
        say("Defender:", got.stdout.strip()[:300], got.stderr.strip()[:500])
    say(subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-MpComputerStatus).RealTimeProtectionEnabled"],
                       capture_output=True, text=True).stdout.strip(), "= Windows Defender looks at every file")
    from playwright.sync_api import sync_playwright
    for line in (ROOT / "tools" / "ci_stories.txt").read_text().split("\n"):
        if not line.strip():
            continue
        name, version = line.split()
        clean()
        say(f"\n################ {name} {version}")
        began = time.monotonic()
        try:
            with sync_playwright() as pw:
                globals()[name](pw, version)
        except Exception:
            traceback.print_exc()
            sys.stderr.flush()
            problems.append(f"{name} {version} stopped early")
            screen(f"trouble-{name}-{version}")
            f = DATA / "deskmemory.log"
            if f.is_file():
                say("\n".join(f.read_text("utf-8", "replace").splitlines()[-30:]))
        say(f"   {time.monotonic() - began:.0f} s")
    clean()
    say("\nversion | way | check ms | verifying from ms | ready after ms | window gone s | new version s")
    for row in table:
        say(" | ".join(str(round(x, 1) if isinstance(x, float) else x) for x in row))
    say("\n################", "EVERYTHING PASSED" if not problems else f"{len(problems)} PROBLEMS: {problems}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    if sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("Only on a disposable GitHub machine: this deletes data folders.")
    main()
