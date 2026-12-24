"""Temporary, never merged: the app's real window with a made-up empty profile, started from its code. pywebview's
functions are held back on their way to the page, like on a very busy computer.
late_window.py CODE SECONDS PICTURE.jpg        what does the first page show then?"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

if os.environ.get("GITHUB_ACTIONS") != "true":
    sys.exit("Only for GitHub's own machines.")
code, late, picture = Path(sys.argv[1]).resolve(), float(sys.argv[2]), Path(sys.argv[3]).resolve()
sys.path.insert(0, str(code))
os.chdir(code)
os.environ["DESKMEMORY_HOME"] = tempfile.mkdtemp()

import webview                               # noqa: E402
from webview.window import Window            # noqa: E402
from deskmemory import appwindow, web        # noqa: E402
from deskmemory.config import Config         # noqa: E402

began, said, send, asked, me = time.time(), [], Window.run_js, threading.Event(), web.Api.me


def say(*words):
    print(f"{time.time() - began:5.1f} s", *words, flush=True)


def slowly(self, script, *args, **kwargs):
    if "pywebview._createApi(JSON.parse(" in script and late:
        say("the window's functions are held back")
        asked.wait(30)                       # the last thing the page asks for before the sign-in card
        time.sleep(late)
        say(f"now they go to the page, {late} s after it wanted to show the sign-in card")
    return send(self, script, *args, **kwargs)


def who(self, **kwargs):
    asked.set()
    return me(self, **kwargs)


def photo():
    if sys.platform == "darwin":
        subprocess.run(["screencapture", "-x", "-t", "jpg", str(picture)], timeout=30)
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "60", str(picture)], timeout=30, capture_output=True)
    else:
        from PIL import ImageGrab
        ImageGrab.grab().convert("RGB").save(picture, "JPEG", quality=60)


def watch():
    while not webview.windows:
        time.sleep(.2)
    window = webview.windows[0]
    window.events.loaded.wait(60)
    say("the window is loaded")
    time.sleep(8)
    photo()
    send(window, """pywebview.api.said(JSON.stringify({card: !!document.querySelector("#lgSkip"),
        error: document.body.innerText.includes("Something went wrong"), text: document.body.innerText.slice(0, 700)}))""")
    for _ in range(50):
        if said:
            break
        time.sleep(.1)
    page = json.loads(said[0]) if said else {}
    say("the page says:", json.dumps(page.get("text"), ensure_ascii=False))
    say("RESULT", "sign-in card:", page.get("card"), "- Something went wrong:", page.get("error"))
    os._exit(0)


Window.run_js, web.Api.me = slowly, who
appwindow.Bridge.said = lambda self, text: said.append(text)
threading.Thread(target=watch, daemon=True).start()
threading.Timer(80, lambda: (say("RESULT it took too long"), os._exit(1))).start()
appwindow.run_app(Config())
