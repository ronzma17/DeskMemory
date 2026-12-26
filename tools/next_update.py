"""Temporary, never merged: opens the installed Mac app like a person, lets it update itself, and looks what is there
afterwards (ios/next-update-once.sh).   next_update.py restart|quit"""
import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

WAY, OLD, NEXT, TMP = sys.argv[1], os.environ["FROM"], os.environ["NEXT"], Path(os.environ["TMP"])
APP = Path("/Applications/DeskMemory.app")
EXE = f"{APP}/Contents/MacOS/DeskMemory"
DATA = Path.home() / "Library/Application Support/DeskMemory"
problems, begin = [], time.time()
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


def say(*words):
    print(f"{time.time() - begin:6.1f} s ", *words, flush=True)


def check(what, ok, extra=""):
    say("PASS" if ok else "FAIL", "", what, "" if ok else extra)
    if not ok:
        problems.append(what)
    return ok


def run(*args, seconds=30):
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", str(seconds), *args], capture_output=True, text=True)
    return (done.stdout + done.stderr).strip()


def programs():
    """(the ones in the menu bar, the windows): their numbers."""
    tray, window = [], []
    for line in run("ps", "-axww", "-o", "pid=,command=").splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.startswith(EXE):
            (window if command[len(EXE):].strip().startswith("window") else tray).append(int(pid))
    return tray, window


def wait(what, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if got := what():
            return got
        time.sleep(.2)
    return None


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


def picture(name):
    big, small = TMP / f"{name}.jpg", TMP / f"{name}.small.jpg"
    run("screencapture", "-x", "-t", "jpg", str(big))
    run("sips", "-s", "format", "jpeg", "-s", "formatOptions", "55", "--resampleWidth", "1100", str(big), "--out", str(small))
    if small.is_file():
        data = base64.b64encode(small.read_bytes()).decode()
        for n, at in enumerate(range(0, len(data), 4000)):
            print("PHOTO", name, n, data[at:at + 4000], flush=True)


def start(what):
    say(what, run("open", str(APP)) or "")
    where = wait(address, 120)
    if not check("the app is open and its window has an address", bool(where), programs()):
        for pid in sum(programs(), []):
            print(run("ps", "-E", "-ww", "-o", "command=", "-p", str(pid))[:400])
        picture("no-window")
        sys.exit(1)
    check("a window is on the screen", bool(wait(windows, 60)), programs())
    return where


where = start("double-click")
log = ask(where, "/api/changelog")
check(f"it is the public {OLD}", log["version"] == OLD, log["version"])
check("it can update itself", bool(log.get("can_download")), {k: log.get(k) for k in ("can_download", "update_block")})
ask(where, "/api/notes", {"kind": "site", "domain": "example.com", "text": "Two tickets for Saturday"})
picture("1-before")

got = ask(where, "/api/update?force=1")
say("Check for updates:", {k: got.get(k) for k in ("error", "latest", "newer", "self_update", "update_block")})
if not check(f"it finds {NEXT} and offers to install it itself", got.get("latest") == NEXT and got.get("newer") and got.get("self_update"), got):
    sys.exit(1)
time.sleep(1)
now = ask(where, "/api/update/progress")
check("it downloads by itself", now["phase"] not in ("idle", "error"), now)
if now["phase"] == "idle":
    ask(where, "/api/update/start", {})
last = ""


def ready():
    global last
    now = ask(where, "/api/update/progress")
    if now["phase"] != last:
        last = now["phase"]
        say("  ", last, now.get("error", ""), now.get("waiting", ""), f"{now.get('total', 0) / 1048576:.0f} MB")
    return last in ("ready", "error")


wait(ready, 240)
if not check("downloaded, checksum and signature checked", last == "ready"):
    sys.exit(1)

before, (old, _) = APP.stat().st_ino, programs()
if WAY == "restart":
    began = time.time()
    say("Install and restart:", ask(where, "/api/update/install", {}))
    check("the old one ends", bool(wait(lambda: not set(old) & set(programs()[0]), 60)), programs())
    say(f"   after {time.time() - began:.1f} s")
    fresh = wait(lambda: set(programs()[0]) - set(old), 90)
    check("the new one opens by itself", bool(fresh), programs())
    say(f"   after {time.time() - began:.1f} s")
    where = wait(address, 90)
    check("with its window", bool(where and wait(windows, 60)), programs())
    say(f"   after {time.time() - began:.1f} s")
else:
    say("Quit in the menu bar:", run("osascript", "-e", QUIT, str(old[0])))
    check("it ends", bool(wait(lambda: not any(programs()), 60)), programs())
    check("the new version is put in place", bool(wait(lambda: APP.exists() and APP.stat().st_ino != before, 60)))
    time.sleep(15)
    check("it stays closed", not any(programs()), programs())
    where = start("double-click on the new one")
check("the app in Applications is another one than before", APP.exists() and APP.stat().st_ino != before)
if where:
    log = ask(where, "/api/changelog")
    say("it says it is", log["version"], "(the stand-in's newer version is the same app under another name)")
    notes = ask(where, "/api/notes")["notes"]
    check("the note is still there", "Two tickets for Saturday" in json.dumps(notes), notes)
    check("it can update itself again", bool(log.get("can_download")), log.get("update_block"))
    say("Check for updates:", {k: v for k, v in ask(where, "/api/update?force=1").items() if k in ("error", "latest", "newer", "self_update")})
check("its signature holds", subprocess.run(["codesign", "--verify", "--deep", "--strict", str(APP)]).returncode == 0)
say("Gatekeeper:", run("spctl", "--assess", "--type", "execute", "-v", str(APP)))
left = [p.name for p in APP.parent.iterdir() if "previous" in p.name or p.name.startswith(".deskmemory")]
check("nothing is left beside it", not left, left)
time.sleep(5)
picture("2-after")
print("RESULT", WAY, "ALL GOOD" if not problems else "PROBLEMS: " + "; ".join(problems), flush=True)
sys.exit(1 if problems else 0)
