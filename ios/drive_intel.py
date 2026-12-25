"""Temporary, never merged: talks to the app that is open on GitHub's Mac, through the address its window got."""
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

APP = "/Applications/DeskMemory.app/Contents/MacOS/DeskMemory"
step, tmp = sys.argv[1], Path(sys.argv[2])


def run(*args):
    return subprocess.run(args, capture_output=True, text=True).stdout


def processes():
    """[(pid, everything after it)] of the app that is open now."""
    found = []
    for line in run("ps", "-axww", "-o", "pid=,command=").splitlines():
        pid, _, command = line.strip().partition(" ")
        if command.startswith(APP):
            found.append((int(pid), command[len(APP):].strip()))
    return found


def address(seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        for pid, args in processes():
            if args.startswith("window"):
                found = re.search(r"DESKMEMORY_UI_URL=http://127\.0\.0\.1:(\d+)/\?t=([\w-]+)", run("ps", "eww", "-o", "command=", "-p", str(pid)))
                if found:
                    return f"http://127.0.0.1:{found[1]}", found[2]
        time.sleep(1)
    print("processes:", processes())
    sys.exit("no window with an address")


def ask(path, body=None):
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as answer:
        return json.load(answer)


def usage():
    for line in run("ps", "-axww", "-o", "pid=,%cpu=,time=,rss=,command=").splitlines():
        if APP in line:
            pid, cpu, spent, rss, _ = line.split(None, 4)
            print(f"  {line.split(APP, 1)[1].strip() or 'tray'}: {cpu}% now, {spent} in all, {int(rss) // 1024} MB")


MENU = """on run argv
    tell application "System Events" to tell (first process whose unix id is ((item 1 of argv) as integer))
        set icon to menu bar item 1 of menu bar (count of menu bars)
        click icon
        delay 1
        set names to name of menu items of menu 1 of icon
        set AppleScript's text item delimiters to " | "
        if item 2 of argv is "quit" then
            click (last menu item of menu 1 of icon)
        else
            click menu item 1 of menu 1 of icon
        end if
        return names as text
    end tell
end run"""

if step == "quit":
    tray = [pid for pid, args in processes() if not args.startswith("window")]
    if not tray:
        sys.exit("it isn't open")
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", "30", "osascript", "-e", MENU, str(tray[0]), "quit"], capture_output=True, text=True)
    print("its menu:", (done.stdout + done.stderr).strip())
    began = time.time()
    while processes() and time.time() - began < 35:
        time.sleep(.5)
    left = processes()
    print(f"closed after {time.time() - began:.0f} s" if not left else f"still open: {left}")
    for pid, args in left:
        subprocess.run(["kill", "-9", str(pid)])
    sys.exit(bool(left))

if step == "show":
    tray = [pid for pid, args in processes() if not args.startswith("window")]
    if not tray:
        sys.exit("it isn't open")
    done = subprocess.run(["perl", "-e", "alarm shift; exec @ARGV", "30", "osascript", "-e", MENU, str(tray[0]), "show"], capture_output=True, text=True)
    sys.exit("its menu: " + (done.stdout + done.stderr).strip())

base, token = address()
if step == "first":
    time.sleep(3)
    system = ask("/api/system")
    print("open:", [a or "tray" for _, a in processes()])
    print("system:", json.dumps({k: system.get(k) for k in ("recorder", "mac", "autostart", "can_autostart", "data_dir")}))
    try:
        print("update check:", json.dumps(ask("/api/update?force=1")))
    except OSError as e:
        print("update check:", e)
    print("window:", run("osascript", "-e", 'tell application "System Events" to get {name, size} of windows of (processes whose name is "DeskMemory")').strip())
elif step == "agree":
    print("language:", ask("/api/settings", {"lang": "zh-Hans"}).get("lang"))
    print("agree:", ask("/api/capture/consent", {"enabled": True}))
elif step in ("record", "after"):
    wanted = {word: word for word in sys.argv[3:]} or {"Harbor": "Maple Harbor", "88231": "88231", "搬家": "搬家", "李小满": "李小满", "TW-5520": "TW-5520", "出貨": "出貨"}
    end, missing, began = time.time() + (150 if step == "record" else 20), dict(wanted), time.time()
    while missing and time.time() < end:
        time.sleep(2)
        for q in list(missing):
            hits = ask("/api/search?q=" + urllib.parse.quote(q))["hits"]
            if hits:
                print(f"found {q} after {time.time() - began:.0f} s:", json.dumps({k: hits[0].get(k) for k in ("id", "app", "title", "snippet")}, ensure_ascii=False)[:300])
                del missing[q]
                last = hits[0]
    print("recorder:", ask("/api/system")["recorder"])
    if len(missing) < len(wanted):
        shot = ask(f"/api/capture/{last['id']}")
        print("text of that screen:", json.dumps(shot.get("text"), ensure_ascii=False)[:1200])
        image = urllib.request.urlopen(urllib.request.Request(base + f"/api/image/{last['id']}", headers={"X-Token": token, "Accept": "image/*,*/*"}), timeout=60)
        print("saved picture:", image.headers["Content-Type"], len(image.read()), "bytes")
    usage()
    if step == "record" and not sys.argv[3:]:
        time.sleep(30)
        print("half a minute later:")
        usage()
    print("not found:", list(missing))
    sys.exit(bool(missing))
