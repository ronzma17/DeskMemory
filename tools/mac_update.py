"""Temporary, never merged: an older public Mac app looks for a new version and installs it, asked the way its own page
asks. A throwaway memory, no account."""
import json
import os
import plistlib
import pty
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

APP, wanted = sys.argv[1], sys.argv[2]          # /Applications/DeskMemory.app, "check" or "update"
us, theirs = pty.openpty()
home = tempfile.mkdtemp(dir=os.path.expanduser("~"))
app = subprocess.Popen([APP + "/Contents/MacOS/DeskMemory", "ui", "--no-browser"], stdin=subprocess.DEVNULL, stdout=theirs, stderr=theirs,
                       env={**os.environ, "DESKMEMORY_HOME": home})
os.close(theirs)
said, found, begin = [], threading.Event(), time.time()


def version():
    with open(APP + "/Contents/Info.plist", "rb") as f:
        return plistlib.load(f)["CFBundleShortVersionString"]


def listen():
    with open(us, encoding="utf8", errors="replace") as lines:
        try:
            for line in lines:
                if m := re.search(r"(http://127\.0\.0\.1:\d+)/\?t=([\w-]+)", line):
                    said.extend(m.groups())
                    found.set()
        except OSError:
            pass


threading.Thread(target=listen, daemon=True).start()
if not found.wait(90):
    print("no address after 90 s. Ended:", app.poll())
    app.kill()
    sys.exit(1)
at, token = said


def ask(path, body=None):
    request = urllib.request.Request(at + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json", "X-Token": token})
    with urllib.request.urlopen(request, timeout=120) as r:
        return json.load(r)


log = ask("/api/changelog")
print(f"version {log['version']} opened after {time.time() - begin:.1f} s, can update itself: {log.get('can_download')} {log.get('update_block', '')}", flush=True)
for _ in range(4):
    begin = time.time()
    got = ask("/api/update?force=1")
    print(f"check: {time.time() - begin:.1f} s =>", {k: got.get(k) for k in ("error", "latest", "newer", "self_update", "update_block")}, flush=True)
    if wanted == "check" or got.get("newer") or "rate limit" not in str(got.get("error")):
        break
    time.sleep(40)
if wanted == "update" and got.get("newer"):
    begin, last = time.time(), ""
    ask("/api/update/start", {})
    while time.time() - begin < 240:
        s = ask("/api/update/progress")
        if s["phase"] != last:
            last = s["phase"]
            print(f"  {time.time() - begin:6.1f} s  {last} {s.get('error', '')} {s.get('total', 0) / 1048576:.0f} MB", flush=True)
        if last in ("ready", "error"):
            break
        time.sleep(.1)
    if last == "ready":
        begin = time.time()
        ask("/api/update/install", {})
        app.wait(60)
        print(f"  the old one ended after {time.time() - begin:.1f} s", flush=True)
        while time.time() - begin < 120 and not subprocess.run(["pgrep", "-f", "^" + APP + "/Contents/MacOS/DeskMemory"], capture_output=True).stdout.strip():
            time.sleep(.1)
        print(f"  the new one runs after {time.time() - begin:.1f} s, version now {version()}", flush=True)
        time.sleep(6)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", APP], check=False)
subprocess.run(["pkill", "-f", "^" + APP + "/Contents/MacOS/DeskMemory"])
app.poll() is None and app.kill()
time.sleep(1)
