"""The finished DeskMemory for the Mac, used the way people use it: from the disk image into Applications, opened, updated.
Only on a disposable GitHub Mac, because it replaces the app and its folder. Invented data only. Started by try_packages.py."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import date
from pathlib import Path

import stand_in
from common import FILES, NEW, Quiet, check, new_things, picture_file, say, wait
from mac_boxes import boxes                                                  # noqa: F401, one of the stories

APP = Path("/Applications/DeskMemory.app")
EXE = f"{APP}/Contents/MacOS/DeskMemory"
DATA = Path.home() / "Library/Application Support/DeskMemory"
DOWNLOADS = Path.home() / "Downloads"
WORK = Path("/tmp/dmtry")
NOTE = "周六的两张票"
QUIT = """on run argv
    tell application "System Events" to tell (first process whose unix id is ((item 1 of argv) as integer))
        set icon to menu bar item 1 of menu bar (count of menu bars)
        click icon
        delay 1
        set said to name of last menu item of menu 1 of icon
        click (last menu item of menu 1 of icon)
        return said
    end tell
end run"""

ALLOW = """tell application "System Events"
    set said to ""
    repeat with p in (processes whose name is "UserNotificationCenter")
        repeat with w in windows of p
            set said to said & (value of static texts of w as text) & " [" & (name of buttons of w as text) & "] "
            repeat with b in buttons of w
                if (name of b) starts with "Allow" or (name of b) is "OK" then
                    click b
                    exit repeat
                end if
            end repeat
        end repeat
    end repeat
    return said
end tell"""


def run(*args, seconds=60):
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", str(seconds), *map(str, args)], capture_output=True, text=True)
    return (done.stdout + done.stderr).strip()


def works(*args):
    return subprocess.run([str(a) for a in args], capture_output=True).returncode == 0


def programs():
    """(the ones in the menu bar, the windows): their numbers."""
    tray, window = [], []
    for line in run("ps", "-axww", "-o", "pid=,command=").splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.startswith(EXE):
            (window if command[len(EXE):].strip().startswith("window") else tray).append(int(pid))
    return tray, window


def address():
    """Where the window finds the app: the app tells it in its environment."""
    for pid in programs()[1]:
        if found := re.search(r"DESKMEMORY_UI_URL=(http://127\.0\.0\.1:\d+)/\?t=([\w-]+)", run("ps", "-E", "-ww", "-o", "command=", "-p", str(pid))):
            return found.groups()
    return None


def ask(where, path, body=None):
    request = urllib.request.Request(where[0] + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", "X-Token": where[1]})
    with urllib.request.urlopen(request, timeout=120) as r:
        return json.load(r)


def windows():
    """How many windows of the app are on the screen."""
    count = 0
    for pid in programs()[1]:
        said = run("osascript", "-e", f'tell application "System Events" to count (windows of (first process whose unix id is {pid}))')
        count += int(said) if said.isdigit() else 0
    return count


def screen(name):
    run("screencapture", "-x", "-t", "png", picture_file(name))


def start(what):
    say(f"   {what}", run("open", APP))
    where = wait(address, 120)
    if not check("the app is open and its window has an address", bool(where), programs()):
        screen("no-window")
        raise RuntimeError("the app did not open")
    check("a window is on the screen", bool(wait(windows, 60)), programs())
    return where


def put(version):
    """From the disk image into Applications, like a person."""
    image, volume = FILES / version / f"DeskMemory-{version}-macos-arm64.dmg", WORK / "volume"
    volume.mkdir(exist_ok=True)
    shutil.rmtree(APP, ignore_errors=True)
    done = works("hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-mountpoint", volume, image) and works("ditto", volume / APP.name, APP)
    works("hdiutil", "detach", "-quiet", volume)
    return check(f"{version} is in Applications", done and APP.exists())


def team():
    found = re.search(r"^TeamIdentifier=(\w+)$", run("codesign", "-dv", APP), re.M)
    return found[1] if found else ""


def files(_):
    """Names, checksums, signature and Apple's approval."""
    folder = FILES / NEW
    there = {a["name"] for a in json.loads((folder / "release.json").read_text("utf-8"))["assets"]}
    image = folder / f"DeskMemory-{NEW}-macos-arm64.dmg"
    check("there is nothing that doesn't belong", "SHA256SUMS.txt" not in there, sorted(there))
    said = (folder / (image.name + ".sha256")).read_text("ascii").split()
    check("checksum of the disk image", said[:1] == [hashlib.sha256(image.read_bytes()).hexdigest()] and said[-1].lstrip("*") == image.name, said)
    check("the disk image is whole", works("hdiutil", "verify", "-quiet", image))
    check("Apple's approval is on the disk image", works("xcrun", "stapler", "validate", image), run("xcrun", "stapler", "validate", image))
    put(NEW)
    check("the signature holds", works("codesign", "--verify", "--deep", "--strict", APP))
    said = run("spctl", "--assess", "--type", "execute", "-v", APP)
    check("Gatekeeper lets it open: signed and approved by Apple", "accepted" in said and "Notarized Developer ID" in said, said)
    say("   version in the app:", run("defaults", "read", f"{APP}/Contents/Info", "CFBundleShortVersionString"), "| made for:", run("lipo", "-archs", EXE))
    check(f"it says it is {NEW}", run("defaults", "read", f"{APP}/Contents/Info", "CFBundleShortVersionString") == NEW)


def opens(_):
    """A Mac without DeskMemory: into Applications, and a double-click."""
    put(NEW)
    where = start("double-click")
    check("it is the new version", ask(where, "/api/changelog")["version"] == NEW)
    time.sleep(6)
    screen("opens")


def allowing(work):
    """Do that, while the Mac's questions are answered with Allow, like a person would. What it asked."""
    asked, done = [], threading.Event()

    def answer():
        while not done.wait(1):
            if words := run("osascript", "-e", ALLOW, seconds=20):
                asked.append(words)

    helper = threading.Thread(target=answer, daemon=True)
    helper.start()
    try:
        work()
    finally:
        done.set()
        helper.join(30)
    say("   the Mac asked:", asked)


def saves(_):
    """A file into Downloads. The Mac asks about that folder the first time."""
    where = address()
    name = "试一下 " + NEW
    allowing(lambda: ask(where, "/api/export", {"name": name, "text": NOTE}))
    file = DOWNLOADS / f"{name}.md"
    check("a file is saved in Downloads", file.exists() and file.read_text("utf-8") == NOTE, sorted(x.name for x in DOWNLOADS.glob("*"))[:20])
    screen("saves")


def extra(_):
    """What is new in this release. The page in the Mac's own kind of browser (WebKit)."""
    story = new_things()
    if not story:
        return
    quiet, where = Quiet("new-things"), address()
    call = lambda path, body=None: ask(where, path, body)
    allowing(lambda: story.run(call, DOWNLOADS, quiet.check, quiet.say))
    for name, value in (("welcomed", "1"), ("cloud_ask", "1"), ("week_told", "9999-01-01"), ("boot_ask", "off"), ("signin_ask", "1"),
                        ("nudge", f"{int(time.time())}:signin"), ("upd_download", "0"), ("seen", NEW)):      # not the first visit: without the sign-in page
        call("/api/flag", {"name": name, "value": value})
    call("/api/settings", {"skip_login": True})                             # "Use without an account", and no recording
    call("/api/capture/consent", {"enabled": False})
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "playwright"], check=True)
    subprocess.run([sys.executable, "-m", "playwright", "install", "webkit"], check=True, stdout=subprocess.DEVNULL)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.webkit.launch()
        p = browser.new_page(viewport={"width": 1200, "height": 820})
        p.goto(f"{where[0]}/?t={where[1]}")
        p.wait_for_function("() => !document.body.matches('.boot,.prewel,.auth,.fading,.arriving') && !!document.querySelector('#gearBtn')", timeout=60000)
        p.wait_for_timeout(2500)
        no_popup(p)
        story.look(p, call, lambda q, name: q.screenshot(path=picture_file(name)), quiet.check, no_popup, quiet.say)
        browser.close()


def no_popup(p):
    p.evaluate("() => { document.querySelector('#modal').classList.remove('on', 'top'); document.querySelectorAll('dialog[open]').forEach(d => d.close()); }")


def inside(words):
    """The old version updates itself: with "Install and restart", or after Quit in the menu bar."""
    old, way = words.split("/")
    put(old)
    mine = team()
    where = start(f"{old}: double-click")
    check(f"it is {old}", ask(where, "/api/changelog")["version"] == old)
    ask(where, "/api/notes", {"kind": "site", "domain": "example.com", "text": NOTE})
    ask(where, "/api/loops", {"day": date.today().isoformat(), "items": [{"text": "给 Lena 回电话", "done": False}]})
    got = ask(where, "/api/update?force=1")
    if not check(f"it finds {NEW} and offers to install it itself", got.get("latest") == NEW and got.get("newer") and got.get("self_update"), got):
        return
    time.sleep(1)
    if ask(where, "/api/update/progress")["phase"] == "idle":
        ask(where, "/api/update/start", {})
    state = wait(lambda: (lambda s: s if s["phase"] in ("ready", "error") else None)(ask(where, "/api/update/progress")), 300, .5) or {}
    if not check("downloaded, checksum and signature checked", state.get("phase") == "ready", state):
        return
    before, (tray, _) = APP.stat().st_ino, programs()
    if way == "restart":
        began = time.monotonic()
        say("   Install and restart:", ask(where, "/api/update/install", {}))
        check("the old one ends", bool(wait(lambda: not set(tray) & set(programs()[0]), 60)), programs())
        check("the new one opens by itself", bool(wait(lambda: set(programs()[0]) - set(tray), 90)), programs())
        where = wait(address, 90)
        check("with its window", bool(where and wait(windows, 60)), programs())
        say(f"   after {time.monotonic() - began:.1f} s")
    else:
        say("   Quit in the menu bar:", run("osascript", "-e", QUIT, tray[0]))
        check("it ends", bool(wait(lambda: not any(programs()), 60)), programs())
        check("the new version is put in place", bool(wait(lambda: APP.exists() and APP.stat().st_ino != before, 60)))
        time.sleep(15)
        check("it stays closed", not any(programs()), programs())
        where = start("double-click on the new one")
    check("the app in Applications is another one than before", APP.exists() and APP.stat().st_ino != before)
    if where:
        now = ask(where, "/api/changelog")["version"]
        check(f"it is {NEW} now", now == NEW, now)
        check("the note is still there", NOTE in json.dumps(ask(where, "/api/notes"), ensure_ascii=False))
        check("the to-do too", "给 Lena 回电话" in json.dumps(ask(where, "/api/loops"), ensure_ascii=False))
    check("its signature holds", works("codesign", "--verify", "--deep", "--strict", APP))
    check("signed by the same developer", bool(mine) and team() == mine, (mine, team()))
    left = [p.name for p in APP.parent.iterdir() if "previous" in p.name or p.name.startswith(".deskmemory")]
    check("nothing is left beside it", not left, left)
    log = (DATA / "deskmemory.log").read_text("utf-8", "replace").splitlines() if (DATA / "deskmemory.log").is_file() else []
    check("nothing had to be repaired", not any(w in x.lower() for x in log for w in ("malformed", "damaged", "corrupt", "repair")), log[-20:])
    say("   exceptions in its log:", sum("Traceback" in x for x in log))
    time.sleep(4)
    screen(f"inside-{old}-{way}")


GOES_ON = ("saves", "extra")                                                 # with the app the story before opened


def clean():
    for pid in sum(programs(), []):
        works("kill", "-9", str(pid))
    time.sleep(1)
    shutil.rmtree(DATA, ignore_errors=True)
    shutil.rmtree(APP, ignore_errors=True)


def prepare():
    WORK.mkdir(exist_ok=True)
    say(run("sw_vers").replace("\n", " "), run("uname", "-m"), "|", run("spctl", "--status"))
    # A Mac like most people's: without the certificates of Homebrew and python.org.
    for pattern in ("opt/homebrew/etc/openssl*/cert.pem", "opt/homebrew/etc/ca-certificates/cert.pem", "usr/local/etc/openssl*/cert.pem",
                    "usr/local/etc/ca-certificates/cert.pem", "Library/Frameworks/Python.framework/Versions/*/etc/openssl/cert.pem"):
        for f in Path("/").glob(pattern):
            works("sudo", "mv", f, f"{f}.away")
    # Nothing from here reaches the real server. The app itself knows its name.
    put(NEW)
    said = subprocess.run([EXE, "ai"], env={**os.environ, "DESKMEMORY_HOME": str(WORK / "alone")}, capture_output=True, text=True, timeout=90)
    server = re.search(r"via server https://([\w.-]+)", said.stdout)
    if not server:
        raise RuntimeError(f"the app doesn't say which server it uses: {said.returncode} {said.stderr[-400:]}")
    release = json.loads((FILES / NEW / "release.json").read_text("utf-8"))
    names = stand_in.ALL if release["draft"] else (stand_in.API,)
    stand_in.certificates(WORK, names)
    works("sudo", "security", "authorizationdb", "write", "com.apple.trust-settings.admin", "allow")
    say("the certificate of this run:", run("sudo", "security", "add-trusted-cert", "-d", "-r", "trustRoot", "-k", "/Library/Keychains/System.keychain", WORK / "root.cer") or "trusted")
    log = open(WORK / "stand-in.txt", "w", encoding="utf-8")
    subprocess.Popen(["sudo", sys.executable, "-X", "utf8", "stand_in.py", str(WORK), ",".join(names), str(FILES / NEW)], stdout=log, stderr=log)
    time.sleep(3)
    subprocess.run(["sudo", "tee", "-a", "/etc/hosts"], input=f"\n0.0.0.0 {server[1]}\n:: {server[1]}\n127.0.0.1 {' '.join(names)}\n", text=True, stdout=subprocess.DEVNULL)
    works("sudo", "dscacheutil", "-flushcache")
    works("sudo", "killall", "-HUP", "mDNSResponder")
    say("the newest version for the app from here on:", NEW, "(a draft, this Mac stands in for GitHub)" if release["draft"] else "(public)")


def finish():
    say("\nWhat the app asked GitHub for:")
    say((WORK / "stand-in.txt").read_text("utf-8", "replace")[-4000:])
