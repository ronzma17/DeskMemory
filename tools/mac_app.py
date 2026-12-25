"""Temporary, never merged: the packaged app shows its page and asks the real servers, with sign-ins that can't work.
Everything in here is made up."""
import json
import os
import pty
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

WHO = "this-address-does-not-exist-example"
us, theirs = pty.openpty()           # a packaged app keeps what it prints to itself for a while, unless it is a terminal
home = tempfile.mkdtemp()
app = subprocess.Popen([*sys.argv[1:], "ui", "--no-browser"], stdin=subprocess.DEVNULL, stdout=theirs, stderr=theirs, env={**os.environ, "DESKMEMORY_HOME": home})
os.close(theirs)
said, found, begin = [], threading.Event(), time.time()


def listen():
    with open(us, encoding="utf8", errors="replace") as lines:
        try:
            for line in lines:
                if m := re.search(r"(http://127\.0\.0\.1:\d+)/\?t=([\w-]+)", line):
                    said.extend(m.groups())
                    found.set()
                else:
                    print("  it said:", line.rstrip()[:200], flush=True)
        except OSError:                                    # it has ended
            pass


threading.Thread(target=listen, daemon=True).start()
if not found.wait(90):
    print("no address after 90 s. Ended:", app.poll(), "| its folder:", *sorted(os.listdir(home)))
    subprocess.run(["sample", str(app.pid), "2", "-mayDie"], timeout=30)
    app.kill()
    sys.exit(1)
at, token = said
print(f"there after {time.time() - begin:.1f} s", flush=True)


def ask(**body):
    begin = time.time()
    request = urllib.request.Request(at + "/api/connect", json.dumps(body).encode(), {"Content-Type": "application/json", "X-Token": token})
    with urllib.request.urlopen(request, timeout=90) as r:
        return json.load(r), f"{time.time() - begin:.1f} s"


try:
    print("offered:", *ask(action="list")[0]["offer"], flush=True)
    for source, more in (("gmail", {"address": WHO + "@gmail.com", "password": "abcdefghijklmnop"}), ("icloud", {"address": WHO + "@icloud.com", "password": "abcd-efgh-ijkl-mnop"}),
                         ("icloudcal", {"address": WHO + "@icloud.com", "password": "abcd-efgh-ijkl-mnop"}),
                         ("gcal", {"password": f"https://calendar.google.com/calendar/ical/{WHO}%40example.com/private-{'0' * 32}/basic.ics"}),
                         ("github", {"password": "github_pat_" + "0" * 60})):
        got, took = ask(action="add", source=source, **more)
        print(source, "=>", got.get("error"), "|", took, "|", "connected:", len(got["connected"]), flush=True)          # "password": the server has answered
finally:
    app.terminate()
