"""The finished DeskMemory for Windows, used the way people use it: real installers, real windows, real clicks.
Only on a disposable GitHub machine, because it deletes the app's folders. Invented data only. Started by try_packages.py."""
import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import winreg
import zipfile
from datetime import date
from pathlib import Path

import psutil
import win32api
import win32event
import win32gui
import win32process
from PIL import ImageGrab

import stand_in
from speech_pack import speech_dism, speech_gb, speech_pack
from common import FILES, NEW, Quiet, check, new_things, picture_file, say, show_picture, wait

LOCAL, USER = Path(os.environ["LOCALAPPDATA"]), Path(os.environ["USERPROFILE"])
HOME = LOCAL / "Programs" / "DeskMemory"          # where the installer puts it
APP = HOME / "program"
DATA = LOCAL / "DeskMemory"
DOWNLOADS = USER / "Downloads"
WORK = Path("C:/dmtry")
HOSTS = Path(r"C:\Windows\System32\drivers\etc\hosts")
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DeskMemory.Desktop.User_is1"
LINKS = [USER / "Desktop/DeskMemory.lnk", Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/DeskMemory.lnk"]
SETUP = DOWNLOADS / f"DeskMemory-{NEW}-windows-x64-Setup.exe"
PORT = 9333
NOTE = "周六的两张票"


# ---- programs and windows --------------------------------------------------------------------------
def named(*names):
    found = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in names:
            found.append(p)
    return found


def programs():
    return named("deskmemory.exe")


def pids():
    return [p.pid for p in programs()]


def installing():
    return [q for q in psutil.process_iter(["name"]) if (q.info["name"] or "").lower().startswith("deskmemory") and "setup" in q.info["name"].lower()]


def call(url, path, body=None):
    base, token = url.split("/?t=")
    request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as r:
        return json.loads(r.read())


def address(before=()):
    """Where the window finds the app: the app tells it in its environment."""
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
    for p in programs() + installing():
        try:
            p.kill()
        except psutil.Error:
            pass
    wait(lambda: not programs(), 20)
    time.sleep(1)


def app_windows():
    """Every window of ours a person can see now."""
    mine, found = set(pids()), []

    def look(h, _):
        if (win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine and win32gui.GetWindowText(h)
                and not win32gui.IsIconic(h)):
            left, top, right, bottom = win32gui.GetWindowRect(h)
            if right - left > 200 and bottom - top > 200:
                found.append(win32gui.GetWindowText(h))
        return True
    win32gui.EnumWindows(look, None)
    return sorted(set(found))


def front():
    h = win32gui.GetForegroundWindow()
    return (win32gui.GetClassName(h), win32gui.GetWindowText(h)) if h else ("", "")


def children(h):
    kids = []
    try:
        win32gui.EnumChildWindows(h, lambda c, _: kids.append(c) or True, None)
    except win32gui.error:
        pass
    return kids


def text_of(hwnd):
    """Also of another program's button, where GetWindowText only knows its own."""
    n = ctypes.windll.user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0E, None, None)                      # WM_GETTEXTLENGTH
    if not 0 < n < 3000:
        return ""
    buffer = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.SendMessageW(ctypes.c_void_p(hwnd), 0x0D, ctypes.c_void_p(n + 1), buffer)      # WM_GETTEXT
    return buffer.value


def shown():
    """The installer's windows a person sees: title and words, buttons in brackets, grey ones with a minus."""
    mine, found = {q.pid for q in installing()}, []

    def look(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] in mine:
            left, top, right, bottom = win32gui.GetWindowRect(h)
            if right - left > 50 and bottom - top > 50:
                words = []
                for c in children(h):
                    x = text_of(c).replace("\r\n", " / ").strip()
                    if x and win32gui.IsWindowVisible(c):
                        words.append((f"[{x}]" if win32gui.IsWindowEnabled(c) else f"[-{x}]") if "Button" in win32gui.GetClassName(c) else x)
                found.append((h, win32gui.GetWindowText(h), words))
        return True
    win32gui.EnumWindows(look, None)
    return found


def press(h, *starts):
    for c in children(h):
        if "Button" in win32gui.GetClassName(c) and win32gui.IsWindowVisible(c) and win32gui.IsWindowEnabled(c) and text_of(c).replace("&", "").startswith(starts):
            win32gui.PostMessage(c, 0xF5, 0, 0)                                                         # BM_CLICK
            return True
    return False


def screen(name):
    try:
        show_picture(ImageGrab.grab(), name)
    except Exception as exc:
        say("   no photo:", exc)


# ---- the mouse -------------------------------------------------------------------------------------
WHERE = """Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$w = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]%d)
$c = New-Object Windows.Automation.PropertyCondition ([Windows.Automation.AutomationElement]::ControlTypeProperty, [Windows.Automation.ControlType]::ListItem)
foreach ($e in $w.FindAll('Descendants', $c)) { $r = $e.Current.BoundingRectangle; "$([int]$r.X) $([int]$r.Y) $([int]$r.Width) $([int]$r.Height) $($e.Current.Name)" }"""


def press_mouse(x, y, times=1):
    win32api.SetCursorPos((x, y))
    time.sleep(.3)
    for _ in range(times):
        win32api.mouse_event(2, 0, 0)
        time.sleep(.04)
        win32api.mouse_event(4, 0, 0)
        time.sleep(.08)


def click(c):
    """With the real mouse: Windows lets a program come to the front only after that."""
    left, top, right, bottom = win32gui.GetWindowRect(c)
    press_mouse((left + right) // 2, (top + bottom) // 2)


def close_folders():
    for _ in range(9):
        h = win32gui.FindWindow("CabinetWClass", None)
        if not h:
            break
        win32gui.PostMessage(h, 0x10, 0, 0)
        time.sleep(.5)


def double_click(file):
    """Its folder in Explorer, then a real double-click on it. True when the double-click went to the file."""
    close_folders()
    subprocess.Popen(f'explorer.exe /select,"{file}"')
    folder = wait(lambda: win32gui.FindWindow("CabinetWClass", None), 20)
    if not folder:
        say("   no folder window")
        return False
    time.sleep(1)
    rows, mine = [], []
    for _ in range(4):
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8\n" + WHERE % folder],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        rows = [x.split(" ", 4) for x in r.stdout.splitlines() if x.count(" ") >= 4]
        mine = [x for x in rows if x[4] in (file.name, file.stem)]
        if mine:
            break
        time.sleep(1)
    if not mine:
        say("   the file isn't in the folder window:", rows)
        return False
    x, y, _, h, _ = mine[0]
    x, y = int(x) + 40, int(y) + int(h) // 2
    on_top = lambda: win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), 2) == folder
    for _ in range(5):
        if win32gui.GetForegroundWindow() == folder and on_top():
            break
        win32api.keybd_event(0x12, 0, 0, 0)                     # Alt: after a key of ours Windows lets us choose the window
        win32api.keybd_event(0x12, 0, 2, 0)
        try:
            win32gui.SetForegroundWindow(folder)
        except win32gui.error as e:
            say("   ", e)
        time.sleep(.6)
    if not on_top():
        say("   the folder is behind:", front())
        return False
    press_mouse(x, y, 2)
    return True


def open_setup(setup):
    """Somebody opens it from its folder, with the mouse. Once more when a window came up in between and took the click."""
    for _ in range(3):
        if double_click(setup) and wait(installing, 8, .05):
            return
        say("   the double-click went somewhere else:", front())
    check("the installer was started", False)


# ---- the app ---------------------------------------------------------------------------------------
def settings(record=False):
    """Somebody who answered the first questions already."""
    DATA.mkdir(parents=True)
    (DATA / "settings.json").write_text(json.dumps({"version": 2, "skip_login": True, "ui_lang": "zh-Hans", "theme": "light"}), "utf-8")
    now = time.time() if record else 0.0
    (DATA / "capture-consent-v1.json").write_text(json.dumps({"enabled": record, "since": now, "first": now}), "utf-8")


def quiet_flags(url, download, version):
    for name, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("boot_ask", "off"),
                        ("signin_ask", "1"), ("nudge", f"{int(time.time())}:signin"), ("upd_download", download), ("seen", version)):
        try:
            call(url, "/api/flag", {"name": name, "value": value})
        except Exception as e:
            say("   flag", name, type(e).__name__)


def page_from_outside():
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments") as k:
        winreg.SetValueEx(k, "DeskMemory.exe", 0, winreg.REG_SZ, f"--remote-debugging-port={PORT} --remote-allow-origins=*")


def page(pw, seconds=60):
    """The page in the app's own window."""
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


def ready(p):
    p.wait_for_function("() => !document.body.matches('.boot,.prewel') && !!document.querySelector('#gearBtn')", timeout=40000)
    p.wait_for_timeout(400)
    if p.query_selector(".auth-page"):
        raise RuntimeError("the sign-in page is up")


def shot(p, name):
    try:
        p.screenshot(path=str(picture_file(name)))
    except Exception as exc:
        say("   no photo:", str(exc)[:200])


def no_popup(p):
    """What a page says on the first visit, out of the way."""
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelectorAll('dialog[open]').forEach(d => d.close()); }")


# ---- a life before the update ----------------------------------------------------------------------
def live(url, record):
    """A note, two to-dos, and with recording on a few screenshots, one of them a favorite."""
    call(url, "/api/notes", {"kind": "site", "domain": "example.com", "text": NOTE})
    today = date.today().isoformat()
    call(url, "/api/loops", {"day": today, "items": [{"text": "给 Lena 回电话", "done": False}, {"text": "已经做完的事", "done": True}]})
    had = {"captures": 0, "favs": 0}
    if record:
        words = WORK / "invented.txt"
        words.write_text("Flat rack booking approved\nInvented words for a test", "utf-8")
        for _ in range(3):                                                 # something new on the screen each time
            subprocess.Popen(["notepad.exe", str(words)])
            time.sleep(8)
        had["captures"] = wait(lambda: call(url, "/api/stats")["captures"], 60) or 0
        check("it takes screenshots", had["captures"] > 0, had)
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
        found = call(url, "/api/gallery")
        ids = [x["id"] for x in next((v for v in found.values() if isinstance(v, list) and v and isinstance(v[0], dict) and "id" in v[0]), [])]
        if ids:
            call(url, "/api/favs", {"id": ids[0], "on": True, "note": "重要"})
            had["favs"] = 1
    return had


def kept(url, old, had):
    """Is it the new version, and is everything from before there?"""
    now = call(url, "/api/changelog")["version"]
    check(f"{old} is now {NEW}", now == NEW, now)
    words = lambda path: json.dumps(call(url, path), ensure_ascii=False)
    check("the note written before is still there", NOTE in words("/api/notes"))
    loops = words("/api/loops")
    check("the to-dos too", "给 Lena 回电话" in loops, loops[:300])
    saved = json.loads((DATA / "settings.json").read_text("utf-8"))
    check("the settings too", (saved.get("ui_lang"), saved.get("theme")) == ("zh-Hans", "light"), saved)
    if had["favs"]:
        check("the favorite too", "重要" in words("/api/favs"))
    if had["captures"]:
        after = call(url, "/api/stats")["captures"]
        check("the screenshots too", after >= had["captures"], (had, after))
        more = False
        for _ in range(4):                                                 # it never records its own window, and that is the one in front
            subprocess.Popen(["notepad.exe"])
            more = more or wait(lambda: call(url, "/api/stats")["captures"] > after, 20, 2)
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
        check("it goes on taking screenshots", bool(more), (after, call(url, "/api/stats")["captures"]))
    log = (DATA / "deskmemory.log").read_text("utf-8", "replace").splitlines() if (DATA / "deskmemory.log").is_file() else []
    check("nothing had to be repaired", not any(w in x.lower() for x in log for w in ("malformed", "damaged", "corrupt", "repair")), log[-20:])
    say("   exceptions in its log:", sum("Traceback" in x for x in log))


def registry(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def facts():
    return {"language note": (HOME / "DeskMemory.setup").read_text() if (HOME / "DeskMemory.setup").exists() else None,
            "shortcuts": [x.exists() for x in LINKS], "Windows lists it as": registry("DisplayVersion"), "tasks": registry("Inno Setup: Selected Tasks"),
            "language": registry("Inno Setup: Language"), "folder": registry("Inno Setup: App Path"),
            "in the folder": sorted(x.name for x in HOME.iterdir()) if HOME.exists() else None}


def old_setup(version):
    """The installer of a public version, under a name of its own."""
    f = WORK / f"DeskMemory-{version}-old-Setup.exe"
    if not f.exists():
        shutil.copy2(FILES / version / "DeskMemory-Setup.exe", f)
    return f


def wizard(setup, name):
    """Through the installer, page by page, the way somebody at the computer does."""
    by_explorer(setup, setup.parent, f"/LANG=zh /LOG={WORK / (name + '.txt')}")
    if not wait(installing, 40):
        raise RuntimeError("the installer did not start")
    began, last = time.monotonic(), None
    while installing() and time.monotonic() - began < 200:
        time.sleep(1)
        there = shown()
        if not there:
            continue
        window, title, words = there[0]
        if words != last and not any("%" in w or ":\\" in w for w in words):
            say(f"     {time.monotonic() - began:5.0f} s  [{title}]", [w[:80] for w in words])
        last = words
        for c in children(window):
            if "CheckBox" in win32gui.GetClassName(c) and text_of(c).startswith(("我同意", "I a")) and win32gui.SendMessage(c, 0xF0, 0, 0) != 1:
                win32gui.PostMessage(c, 0xF5, 0, 0)
                time.sleep(.5)
        press(window, "完成", "安装", "下一步", "确定", "是", "OK", "Next", "Install", "Finish")
    if installing():
        screen(f"{name}-stuck")
        raise RuntimeError(f"the installer of {name} is stuck")
    say(f"   the installer of {name} is done after {time.monotonic() - began:.0f} s")


def lived_in(version, record):
    """Somebody who installed that version with its installer, and has been using it."""
    settings(record)
    wizard(old_setup(version), version)
    url = wait(address(), 90)
    if not url:
        raise RuntimeError(f"{version} did not open")
    quiet_flags(url, "0", version)
    check(f"{version} runs", call(url, "/api/changelog")["version"] == version)
    return url, live(url, record)


# ---- the stories -----------------------------------------------------------------------------------
def version_of(program):
    said = win32api.GetFileVersionInfo(str(program), "\\")
    return f"{said['FileVersionMS'] >> 16}.{said['FileVersionMS'] & 0xFFFF}.{said['FileVersionLS'] >> 16}"


def files(_):
    """Names and checksums of everything in the release."""
    folder = FILES / NEW
    release = json.loads((folder / "release.json").read_text("utf-8"))
    there = {a["name"]: a for a in release["assets"]}
    archive, setup = f"DeskMemory-{NEW}-windows-x64.zip", f"DeskMemory-{NEW}-windows-x64-Setup.exe"
    windows = {archive, archive + ".sha256", setup, "DeskMemory-Setup.exe", f"DeskMemory-{NEW}.msix"}
    mac = {f"DeskMemory-{NEW}-macos-arm64.dmg", f"DeskMemory-{NEW}-macos-arm64.dmg.sha256"}
    check("the five Windows files are there", windows <= set(there), sorted(there))
    check("there is nothing that doesn't belong", set(there) <= windows | mac, sorted(set(there) - windows - mac))
    say("   the two Mac files", "are there too" if mac <= set(there) else "are not there yet")
    check("GitHub has all of them whole", all(a["state"] == "uploaded" for a in there.values()))
    sums = dict(reversed(x.split()) for x in (folder / (archive + ".sha256")).read_text("ascii").splitlines())
    for name in sorted(windows - {archive + ".sha256"}):
        check(f"checksum of {name}", sums.get(name) == hashlib.sha256((folder / name).read_bytes()).hexdigest(), sums.get(name))
    check("both installers are the same file", sums.get(setup) == sums.get("DeskMemory-Setup.exe"))
    check("there are notes that go with it", len(release.get("body") or "") > 20)


def unpack(version, to):
    with zipfile.ZipFile(FILES / version / f"DeskMemory-{version}-windows-x64.zip") as z:
        check(f"the package of {version} holds one folder", {n.split("/")[0] for n in z.namelist()} == {"DeskMemory"})
        z.extractall(to)
    return to / "DeskMemory"


def alone(folder):
    """An environment with a memory of its own."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("DESKMEMORY_", "SCREENMEMORY_", "PYTHON"))}
    home = folder / "profile"
    home.mkdir(parents=True)
    env.update(DESKMEMORY_HOME=str(home), SCREENMEMORY_HOME=str(home), LOCALAPPDATA=str(folder), DESKMEMORY_PAIR_TEST="1")
    return env, home


def programs_alone(_):
    """Both programs from the package, without an installation: an encrypted memory, and the right version numbers."""
    scratch = WORK / "DM test"
    bundle = unpack(NEW, scratch)
    for name in ("DeskMemory.exe", "deskmemory-cli.exe"):
        check(f"{name} says it is {NEW}", version_of(bundle / name) == NEW, version_of(bundle / name))
    env, home = alone(scratch)

    def run(*words):
        r = subprocess.run([str(x) for x in words], cwd=scratch, env=env, timeout=60, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace")
        check(f"{Path(words[0]).name} {' '.join(words[1:])} ends well", r.returncode == 0, (r.returncode, r.stderr[-600:]))
        return r.stdout
    stats = run(bundle / "deskmemory-cli.exe", "stats")
    check("a new memory is empty", all(re.search(rf"^{x}:[ \t]+0$", stats, re.M) for x in ("Captures", "File events", "Web visits")), stats)
    run(bundle / "DeskMemory.exe", "game", "darts")
    for db in home.glob("*.db"):
        check(f"{db.name} is encrypted", db.stat().st_size > 0 and not db.read_bytes().startswith(b"SQLite format 3"))
    check("there is a memory", any(home.glob("*.db")), list(home.iterdir()))
    run(bundle / "deskmemory-cli.exe", "search", "nothing")


def two(old):
    """Two versions with one memory: the newer one closes the older one, and the older one leaves the newer one alone."""
    folder = WORK / f"two {old}"
    both = {old: unpack(old, folder / "old"), NEW: unpack(NEW, folder / "new")}
    env, home = alone(folder)
    bell = "Local\\DeskMemoryShow-" + hashlib.sha1(str(home.resolve()).lower().encode("utf-8")).hexdigest()[:12]

    def in_the_tray():
        try:
            win32api.CloseHandle(win32event.OpenEvent(0x00100000, False, bell))                         # SYNCHRONIZE
            return True
        except win32api.error:
            return False
    for first, second in ((old, NEW), (NEW, old)):
        trays = {}
        try:
            for version in (first, second):
                trays[version] = subprocess.Popen([str(both[version] / "DeskMemory.exe"), "--login"], cwd=folder, env=env, stdin=subprocess.DEVNULL)
                wait(in_the_tray, 45)
                time.sleep(4)
            wait(lambda: sum(p.poll() is None for p in trays.values()) == 1, 45)
            time.sleep(3)
            left = [v for v, p in trays.items() if p.poll() is None]
            check(f"first {first}, then {second}: {NEW} stays", left == [NEW], left)
        finally:
            for p in trays.values():
                p.kill()
                p.wait()
            time.sleep(1)


def fresh(lang):
    """A computer without DeskMemory: every page of the installer, and the app opens at the end."""
    index = {"en": 0, "zh": 1, "zht": 2}[lang]
    place = DOWNLOADS / "小明 & co (2)"
    place.mkdir(parents=True, exist_ok=True)
    mine = place / SETUP.name.replace(".exe", " (1).exe")
    shutil.copy2(SETUP, mine)
    open_setup(mine)
    asked = wait(shown, 30)
    if not check("the language question comes first", bool(asked) and any("ComboBox" in win32gui.GetClassName(c) for c in children(asked[0][0])), asked):
        screen("fresh-trouble")
        return
    time.sleep(1)
    h = asked[0][0]
    check("the question is in front", win32gui.GetForegroundWindow() == h, front())
    combo = next(c for c in children(h) if "ComboBox" in win32gui.GetClassName(c))
    win32gui.SendMessage(combo, 0x014E, index, 0)                                                       # CB_SETCURSEL
    win32gui.SendMessage(h, 0x0111, (1 << 16) | win32gui.GetDlgCtrlID(combo), combo)                    # CBN_SELCHANGE
    time.sleep(.5)
    click(next(c for c in children(h) if text_of(c) in ("OK", "确定", "確定")))
    pages, heads, end = [], [], time.monotonic() + 180
    while time.monotonic() < end:
        now = [x for x in shown() if x[0] != h]
        if now:
            w, title, words = now[0]
            head = next((x for x in words if x[0] != "[" and len(x) < 60), "")
            if head and head not in heads:
                heads.append(head)
                screen(f"fresh-{lang}-{len(heads)}")
            if words != (pages[-1] if pages else None) and not any("%" in x or ":\\" in x for x in words):
                say(f"     [{title}]", [x[:110] for x in words])
                pages.append(words)
            for c in children(w):
                if "CheckBox" in win32gui.GetClassName(c) and text_of(c).startswith(("我同意", "I a")) and win32gui.SendMessage(c, 0xF0, 0, 0) != 1:
                    win32gui.PostMessage(c, 0xF5, 0, 0)
                    time.sleep(.4)
            press(w, "Next", "Install", "Finish", "下一步", "安装", "安裝", "完成")
        elif pages and not installing():
            break
        time.sleep(.6)
    url = wait(address(), 90)
    close_folders()
    if not check("the app opens at the end", bool(url)):
        screen("fresh-not-open")
        return
    check("it is the new version", call(url, "/api/changelog")["version"] == NEW)
    now, want = facts(), {"en": "en", "zh": "zh-Hans", "zht": "zh-Hant"}[lang]
    say("   after:", now)
    check(f"the language is {want}", now["language note"] == want)
    check("both shortcuts are there", now["shortcuts"] == [True, True])
    check("Windows lists this version", now["Windows lists it as"] == NEW)
    said = " ".join(" ".join(p) for p in pages)
    check("the pages were in that language", {"en": "I agree", "zh": "我同意用户协议", "zht": "我同意使用條款"}[lang] in said, said[:600])
    check("every page was there", len(heads) >= 6, heads)
    time.sleep(6)
    screen(f"fresh-{lang}-open")


def pages(_):
    """Every page of the installed app, in its own window. No error on any of them."""
    from playwright.sync_api import sync_playwright
    stop()
    if DATA.exists():
        shutil.rmtree(DATA)
    settings()
    url = start()
    quiet_flags(url, "0", NEW)
    live(url, False)
    stop()
    start()
    with sync_playwright() as pw:
        p = page(pw)
        ready(p)
        wrong, noted = [], []
        p.on("pageerror", lambda e: wrong.append(str(e)[:300]))
        p.on("console", lambda m: noted.append(m.text[:200]) if m.type == "error" else None)
        no_popup(p)
        rooms = p.evaluate("() => [...document.querySelectorAll('button[id]')].filter(b => /^n[A-Z]/.test(b.id) && b.offsetWidth).map(b => b.id)")
        check("the pages are there", len(rooms) >= 6, rooms)
        for room in rooms:
            p.click("#" + room)
            p.wait_for_timeout(1500)
            no_popup(p)
            words = p.inner_text("#main").strip() if p.query_selector("#main") else ""
            check(f"{room} shows something", bool(words), words)
            shot(p, f"page-{room}")
        say("   the browser's own notes:", noted[:12])
        check("no error on any page", not wrong, wrong)


def extra(when):
    """What is new in this release, in the window that the story before left open. "later" is after the update, with recording on."""
    from playwright.sync_api import sync_playwright
    story = new_things()
    if not story:
        return
    quiet, url = Quiet("new-things"), wait(address(), 3) or start()

    def ask(path, body=None):
        return call(url, path, body)
    if not when:
        story.run(ask, DOWNLOADS, quiet.check, quiet.say)
    with sync_playwright() as pw:
        p = page(pw)
        ready(p)
        no_popup(p)
        if when == "really":
            story.really(p, ask, shot, quiet.check, no_popup, quiet.say, screen, wait)
        elif when:
            story.later(p, ask, shot, quiet.check, quiet.say, wait)
        else:
            story.look(p, ask, shot, quiet.check, no_popup, quiet.say, screen=screen, wait=wait)


def pack(_):
    """Windows gets a new part of its own while the app is open. What is looked at is in the locked file."""
    story = new_things()
    if not story:
        return
    settings()
    done = subprocess.run([str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=180)
    check("installed", done.returncode == 0, done.returncode)
    url, quiet = wait(address(), 5) or start(), Quiet("pack")
    time.sleep(4)
    say("   in front:", front())
    story.pack(lambda path, body=None: call(url, path, body), quiet.check, quiet.say)


def mouse(_):
    """With a real mouse, in a window of its own."""
    settings()
    done = subprocess.run([str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=180)
    check("installed", done.returncode == 0, done.returncode)
    url = wait(address(), 5) or start()
    quiet_flags(url, "0", NEW)
    live(url, False)
    stop()
    start()
    extra("really")


def inside(old):
    """Updated inside the app, by clicks: it finds the new version, downloads and checks it, and comes back by itself."""
    from playwright.sync_api import sync_playwright
    url, had = lived_in(old, True)
    with sync_playwright() as pw:
        p = page(pw)
        ready(p)
        p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); openSettings('upd'); }")
        p.wait_for_selector("#updGo")
        p.wait_for_timeout(2500)
        text = ""
        for _ in range(5):
            p.click("#updGo")
            p.wait_for_timeout(600)
            p.wait_for_function("() => !document.querySelector('#updGo').disabled", timeout=60000)
            p.wait_for_timeout(1500)
            text = p.inner_text("#updRes")
            if NEW in text:
                break
            say("   not found yet:", repr(text[:200]))
            time.sleep(20)
        shot(p, f"inside-{old}-1-found")
        if not check(f"{old} finds {NEW} and offers to install it", NEW in text and bool(p.query_selector("#updOne")), text):
            return
        p.click("#updOne")
        end = time.monotonic() + 240
        while time.monotonic() < end and p.evaluate("() => releaseState.phase") not in ("ready", "error"):
            time.sleep(.3)
        check("downloaded and checked", p.evaluate("() => releaseState.phase") == "ready", p.evaluate("() => JSON.stringify(releaseState)"))
        p.wait_for_timeout(700)
        shot(p, f"inside-{old}-2-ready")
        before, began = pids(), time.monotonic()
        p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelector('#updOne').click(); }")
        url = wait(address(before), 150)
        if not check("it comes back by itself", bool(url)):
            screen(f"inside-{old}-gone")
            for f in (DATA / "update").rglob("*.log") if (DATA / "update").exists() else ():
                say("   ", f.name, f.read_text("utf-8", "replace")[-1500:])
            return
        say(f"   the new version is open {time.monotonic() - began:.1f} s after the click")
        p = page(pw)
        ready(p)
        p.wait_for_timeout(2500)
        shot(p, f"inside-{old}-3-after")
        left = [x.name for x in HOME.iterdir() if not x.name.startswith("unins")]
        check("nothing is left behind in the program folder", sorted(left) == ["DeskMemory.setup", "program"], left)
        news(p)
    kept(url, old, had)


def news(p):
    """What's new, the window after an update: everything in it can be reached, and its button is in the window."""
    if not wait(lambda: p.evaluate("() => document.querySelector('#modal').classList.contains('on') && !!document.querySelector('#wnOk')"), 15):
        return check("the window with what's new comes up", False)
    look = """() => { const l = document.querySelector('#modalBody .vlist'), end = x => Math.round(x.getBoundingClientRect().bottom);
        return {lines: l.children.length, last: end(l.lastElementChild), list: end(l), button: end(document.querySelector('#wnOk')), window: innerHeight}; }"""
    p.evaluate("() => { const l = document.querySelector('#modalBody .vlist'); l.scrollTop = l.scrollHeight; }")
    p.wait_for_timeout(500)
    after = p.evaluate(look)
    check("the last line of what's new can be read", after["last"] <= after["list"] + 1 <= after["window"], after)
    check("its button is in the window", after["button"] <= after["window"], after)


def watch(name, before, seconds=150):
    """Nobody touches anything. What is on the screen, and when does the new version open?"""
    began, last, url, seen, gone = time.monotonic(), None, None, False, None
    look = address(before)
    while time.monotonic() - began < seconds:
        t = time.monotonic() - began
        now = ([(title, [w for w in words if ":\\" not in w]) for _, title, words in shown()], app_windows())
        if now != last:
            say(f"     {t:5.1f} s  installer {now[0]}  app {now[1]}")
            if last is None or len(now[0]) != len(last[0]):
                screen(f"{name}-{t:.0f}s")
            last = now
        if installing():
            seen = True
        elif seen and gone is None:
            gone = t
        url = url or look()
        if url and gone is not None:
            say(f"   the new version is open {time.monotonic() - began:.1f} s after the installer was opened")
            close_folders()
            return url
        if gone is not None and t - gone > 40:
            break
        time.sleep(.1)
    say("   still there:", [(q.pid, q.name()) for q in installing() + programs()])
    return None


def over(old):
    """The new installer opened while the old version runs. Nobody presses anything after that."""
    _, had = lived_in(old, True)
    was, before = facts(), pids()
    say("   before:", was)
    open_setup(SETUP)
    url = watch(f"over-{old}", before)
    if not check("the new version opened by itself, nobody pressed anything", bool(url)):
        return
    time.sleep(2)
    kept(url, old, had)
    now = facts()
    say("   after: ", now)
    check("the language, the folder, the shortcuts and the tasks are the same", all(was[k] == now[k] for k in ("language note", "shortcuts", "tasks", "language", "folder")), (was, now))
    check("Windows lists the new version", now["Windows lists it as"] == NEW, now)
    check("no installer is left running", not installing())
    screen(f"over-{old}-done")


def again(_):
    """The new installer over the version it is itself."""
    wait(address(), 3) or start()
    before = pids()
    open_setup(SETUP)
    url = watch("again", before)
    if check("it opened by itself", bool(url)):
        check(f"it is {NEW}", call(url, "/api/changelog")["version"] == NEW)


def silent(_):
    """The same without any window, as administrators do."""
    wait(address(), 3) or start()
    log, seen, began = WORK / "silent.txt", [], time.monotonic()
    p = subprocess.Popen([str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES", f"/LOG={log}"])
    while p.poll() is None and time.monotonic() - began < 120:
        seen += [x for x in shown() if x not in seen]
        time.sleep(.2)
    check("it ends well", p.poll() == 0, (p.poll(), log.read_text("utf-8-sig", "replace")[-900:] if log.exists() else "no log"))
    check("no window", not seen, seen)
    say(f"   {time.monotonic() - began:.1f} s")
    check(f"it is {NEW}", call(wait(address(), 3) or start(), "/api/changelog")["version"] == NEW)


def older(old):
    """An old installer that somebody finds in Downloads, opened after the update: the new version stays."""
    stop()
    stamp = (APP / "DeskMemory.exe").stat().st_mtime_ns
    setup = old_setup(old)
    by_explorer(setup, setup.parent)
    url = wait(address(), 90)
    if check("the app opens", bool(url)):
        check(f"it is still {NEW}", call(url, "/api/changelog")["version"] == NEW)
    check("no installer is left", bool(wait(lambda: not installing(), 20)), shown())
    check("nothing was replaced", (APP / "DeskMemory.exe").stat().st_mtime_ns == stamp)


def remove(_):
    """The uninstaller, while the app runs."""
    wait(address(), 3) or start()
    subprocess.Popen([str(next(HOME.glob("unins*.exe")))])
    end, words = time.monotonic() + 60, []
    while time.monotonic() < end and APP.exists():
        boxes = []
        win32gui.EnumWindows(lambda h, _: boxes.append(h) if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770" else None, None)
        for h in boxes:
            text = " ".join(text_of(c) for c in children(h))
            if text not in words:
                words.append(text)
                say("     asks:", text[:260])
                screen(f"remove-{len(words)}")
            if "Retry" in text or "重试" in text:
                stop()
            press(h, "Yes", "是", "Retry", "重试", "OK", "确定")
        time.sleep(1)
    time.sleep(3)
    check("the program is gone", not (APP / "DeskMemory.exe").exists())
    check("the records stay", any(DATA.glob("*.db")), list(DATA.iterdir())[:9] if DATA.exists() else None)
    check("the shortcuts are gone", not any(x.exists() for x in LINKS), [x.exists() for x in LINKS])


# ---- this machine ----------------------------------------------------------------------------------
GOES_ON = ("pages", "extra", "speech_dism", "speech_gb", "speech_pack", "again", "silent", "older", "remove")                     # with what the story before left there


def clean():
    subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
    for u in HOME.glob("unins*.exe"):
        stop()
        subprocess.run([str(u), "/VERYSILENT", "/SUPPRESSMSGBOXES"], timeout=90)
        time.sleep(3)
    stop()
    for p in (HOME, DATA):
        shutil.rmtree(p, ignore_errors=True)
    for x in LINKS:
        x.unlink(missing_ok=True)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)
    except OSError:
        pass
    if HOME.exists() or DATA.exists():
        say("   not removed:", HOME.exists(), DATA.exists())


def prepare():
    WORK.mkdir(exist_ok=True)
    DOWNLOADS.mkdir(exist_ok=True)
    shutil.copy2(FILES / NEW / SETUP.name, SETUP)
    page_from_outside()
    # Like a real computer: Windows Defender looks at every new file.
    subprocess.run(["powershell", "-NoProfile", "-Command", "Set-MpPreference -DisableRealtimeMonitoring $false; Set-MpPreference -DisableIOAVProtection $false; "
                    "(Get-MpPreference).ExclusionPath | ForEach-Object { Remove-MpPreference -ExclusionPath $_ }; Start-Sleep 5"], capture_output=True, text=True)
    say(subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_OperatingSystem).Caption; (Get-MpComputerStatus).RealTimeProtectionEnabled"],
                       capture_output=True, text=True).stdout.split("\n"), "= Windows, and whether Defender looks at every file")
    # Nothing from here reaches the real server. The package itself knows its name.
    with zipfile.ZipFile(FILES / NEW / f"DeskMemory-{NEW}-windows-x64.zip") as z:
        z.extractall(WORK / "ask")
    env, _ = alone(WORK / "ask alone")
    said = subprocess.run([str(WORK / "ask/DeskMemory/deskmemory-cli.exe"), "ai"], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    server = re.search(r"via server https://([\w.-]+)", said.stdout)
    if not server:
        raise RuntimeError(f"the package doesn't say which server it uses: {said.returncode} {said.stderr[-400:]}")
    release = json.loads((FILES / NEW / "release.json").read_text("utf-8"))
    names = stand_in.ALL if release["draft"] else (stand_in.API,)              # a public release comes from the real GitHub
    stand_in.certificates(WORK, names)
    done = subprocess.run(["certutil", "-addstore", "-f", "Root", str(WORK / "root.cer")], capture_output=True, text=True)
    say("the certificate of this run is trusted" if not done.returncode else done.stdout[-400:])
    log = open(WORK / "stand-in.txt", "w", encoding="utf-8")
    subprocess.Popen([sys.executable, "-X", "utf8", "stand_in.py", str(WORK), ",".join(names), str(FILES / NEW)], stdout=log, stderr=log)
    time.sleep(2)
    with open(HOSTS, "a", encoding="ascii") as f:
        f.write(f"\n127.0.0.1 {server[1]}\n127.0.0.1 {' '.join(names)}\n")
    subprocess.run(["ipconfig", "/flushdns"], capture_output=True)
    say("the newest version for the app from here on:", NEW, "(a draft, this machine stands in for GitHub)" if release["draft"] else "(public)")


def finish():
    say("\nWhat the app asked GitHub for:")
    say((WORK / "stand-in.txt").read_text("utf-8", "replace")[-4000:])
