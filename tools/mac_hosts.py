"""Temporary, never merged: which addresses are asked when somebody connects an app? Reads only the public descriptions, signs in nowhere."""
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

sys.path.insert(0, os.getcwd())
from deskmemory.__main__ import ask_the_system_about_certificates  # noqa: E402

ask_the_system_about_certificates()
from deskmemory import calendars, connect  # noqa: E402

seen = []
sys.addaudithook(lambda event, args: seen.append(args[0]) if event == "urllib.Request" else None)
for app, login in connect.LOGINS.items():
    seen.clear()
    try:
        at = login.addresses()
        ends = [at.get(f"{k}_endpoint", "") for k in ("registration", "token", "revocation")]
        print(app, sorted({urlsplit(x).netloc for x in [*seen, *ends, at["resource"]] if x}), "| asked:", len(seen))
    except Exception as e:
        print(app, type(e).__name__, str(e)[:200], sorted({urlsplit(x).netloc for x in seen}))
for name, method, url in (("github", "POST", connect.TOOLS["github"]["at"]), ("gcal", "GET", calendars.GOOGLE + "nobody%40example.com/private-0000000000000000000000000000000a/basic.ics"),
                          ("icloudcal", "PROPFIND", getattr(calendars, "ICLOUD", "https://caldav.icloud.com/"))):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, b"{}" if method == "POST" else None, {"User-Agent": "DeskMemory", "Content-Type": "application/json"}, method=method), timeout=20) as r:
            print(name, urlsplit(url).netloc, r.status)
    except urllib.error.HTTPError as e:
        print(name, urlsplit(url).netloc, "HTTP", e.code, "| WWW-Authenticate:", (e.headers.get("WWW-Authenticate") or "")[:120])
    except Exception as e:
        print(name, type(e).__name__, str(e)[:200])
