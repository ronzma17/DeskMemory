"""Temporary, never merged: what crashed on GitHub's Mac, in a few lines, and what the app itself wrote down.   crashes.py HOME [SECONDS]"""
import json
import subprocess
import sys
import time
from pathlib import Path

home, seconds = Path(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else 3600
images = []


def frame(f):
    image = images[f["imageIndex"]].get("name", "?") if f.get("imageIndex", -1) < len(images) else "?"
    return f"{image}  {f.get('symbol', hex(f.get('imageOffset', 0)))} + {f.get('symbolLocation', '')}"


reports = [p for folder in (home / "Library/Logs/DiagnosticReports", Path("/Library/Logs/DiagnosticReports")) if folder.exists()
           for p in folder.glob("**/*.ips") if time.time() - p.stat().st_mtime < seconds]
print(len(reports), "reports:", sorted(p.name for p in reports))
for p in sorted(reports, key=lambda p: p.stat().st_mtime):
    if not p.name.startswith(("DeskMemory", "Python", "python")):
        continue
    try:
        head, _, body = p.read_text(errors="replace").partition("\n")
        r = json.loads(body)
    except ValueError as e:
        print(p.name, "can't be read:", e)
        continue
    images = r.get("usedImages", [])
    print(f"\n== {p.name}: at {r.get('captureTime')}, started {r.get('procLaunch')}, pid {r.get('pid')}, translated {r.get('translated')}, role {r.get('procRole')}, parent {r.get('parentProc')}")
    print("exception:", json.dumps(r.get("exception")), "termination:", json.dumps(r.get("termination")))
    print("said:", json.dumps(r.get("asi")), json.dumps(r.get("exceptionReason")))
    if r.get("lastExceptionBacktrace"):
        print("the exception came from:")
        for f in r["lastExceptionBacktrace"][:30]:
            print("   ", frame(f))
    for n, t in enumerate(r.get("threads", [])):
        if t.get("triggered") or n == r.get("faultingThread"):
            print(f"thread {n}, {t.get('name', '')} {t.get('queue', '')}:")
            for f in t.get("frames", [])[:45]:
                print("   ", frame(f))

data = home / "Library/Application Support/DeskMemory"
for name in ("deskmemory.log", "window.log"):
    if (data / name).exists():
        print(f"\n== {name}:")
        print("\n".join((data / name).read_text(errors="replace").splitlines()[-40:]))
for p in sorted((data / "crashes").glob("*.json"))[-8:] if (data / "crashes").exists() else ():
    print(p.name, p.read_text(errors="replace").replace("\n", " ")[:900])

print("\n== how its programs ended:")
done = subprocess.run(["log", "show", "--last", f"{max(1, int(seconds // 60))}m", "--style", "compact", "--predicate",
                       '(process == "launchd" OR process == "runningboardd" OR process == "ReportCrash" OR process == "tccd" OR process == "kernel") AND eventMessage CONTAINS[c] "deskmemory"'],
                      capture_output=True, text=True, timeout=240)
lines = [line for line in (done.stdout + done.stderr).splitlines() if any(word in line.lower() for word in ("exited", "terminat", "crash", "kill", "sigtrap", "sigsegv", "sigabrt", "sent by"))]
print(len(lines), "lines")
print("\n".join(line[:330] for line in lines[-45:]))
