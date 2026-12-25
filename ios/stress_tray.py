"""Temporary, never merged: the picture in the menu bar changes many times, as when the app pauses and goes on. Does the program in
the menu bar live through it?   stress_tray.py TIMES SECONDS..."""
import json
import re
import sys
import time
import urllib.request

import reopen_app as app


def reach():
    end = time.time() + 60
    while time.time() < end:
        for pid in app.programs()[1]:
            found = re.search(r"DESKMEMORY_UI_URL=http://127\.0\.0\.1:(\d+)/\?t=([\w-]+)", app.run("ps", "eww", "-o", "command=", "-p", str(pid)))
            if found:
                return f"http://127.0.0.1:{found[1]}", found[2]
        time.sleep(1)
    sys.exit("no window with an address")


def ask(path, body=None):
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


times = int(sys.argv[1])
if not app.programs()[0]:
    app.quit_all(False)
    app.double_click()
base, token = reach()
time.sleep(4)
print("without an account:", ask("/api/settings", {"skip_login": True}).get("skip_login"))
print("agree:", ask("/api/capture/consent", {"enabled": True}))
time.sleep(4)
for wait in map(float, sys.argv[2:]):
    tray, seen, began = app.programs()[0], set(), time.time()
    print(f"---- {times} changes, one every {wait} s. In the menu bar: {tray}", flush=True)
    done, gone = 0, None
    for n in range(times):
        try:
            state = ask("/api/system", {"paused": n % 2 == 0})["recorder"]
            seen.add((state["paused"], state["status"]))
            done = n + 1
        except OSError as e:
            gone = e
        time.sleep(wait)
        if gone or (n % 10 == 9 and app.programs()[0] != tray):
            break
    alive = app.programs()[0] == tray and not gone
    print("states:", seen)
    print(f"RESULT {wait} s: {'it lives' if alive else f'IT IS GONE ({gone})'} after {done} changes and {time.time() - began:.0f} s", flush=True)
    if not alive:
        app.quit_all(False)
        app.double_click()
        base, token = reach()
        time.sleep(6)
