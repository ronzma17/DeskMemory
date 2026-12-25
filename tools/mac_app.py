"""Temporary, never merged: the packaged app shows its page and asks the real servers, with sign-ins that can't work.
Everything in here is made up."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

WHO = "this-address-does-not-exist-example"
app = subprocess.Popen([*sys.argv[1:], "ui", "--no-browser"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       env={**os.environ, "DESKMEMORY_HOME": tempfile.mkdtemp(), "PYTHONUNBUFFERED": "1"})
at = token = ""
for line in app.stdout:
    if m := re.search(r"(http://127\.0\.0\.1:\d+)/\?t=([\w-]+)", line):
        at, token = m[1], m[2]
        break
    print("  it said:", line.rstrip()[:200])
threading.Thread(target=lambda: [print("  it said:", x.rstrip()[:200], flush=True) for x in app.stdout], daemon=True).start()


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
