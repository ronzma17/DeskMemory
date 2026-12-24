"""Temporary, never merged: every program file in the app must have Intel code and accept the oldest macOS we promise."""
import re
import subprocess
import sys
from pathlib import Path

app, oldest = Path(sys.argv[1]), tuple(int(x) for x in sys.argv[2].split("."))
MAGIC = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbf"}
seen, bad, needs, both = 0, [], {}, 0
for f in sorted(app.rglob("*")):
    if f.is_symlink() or not f.is_file():
        continue
    with open(f, "rb") as h:
        if h.read(4) not in MAGIC:
            continue
    seen += 1
    archs = subprocess.run(["lipo", "-archs", str(f)], capture_output=True, text=True).stdout.split()
    if "x86_64" not in archs:
        bad.append(f"{f.relative_to(app)}: {archs}")
    both += len(archs) > 1
    build = subprocess.run(["vtool", "-arch", "x86_64", "-show-build", str(f)], capture_output=True, text=True).stdout
    found = re.search(r"(?:minos|version) (\d+(?:\.\d+)*)", build)
    if not found:
        bad.append(f"{f.relative_to(app)}: no macOS version: {build[:200]!r}")
        continue
    needs.setdefault(found[1], []).append(str(f.relative_to(app)))
    if tuple(int(x) for x in found[1].split("."))[:2] > oldest:
        bad.append(f"{f.relative_to(app)}: needs macOS {found[1]}")
print(f"{seen} program files, {both} of them for both chips; the macOS they ask for:",
      {v: len(fs) for v, fs in sorted(needs.items(), key=lambda x: [int(n) for n in x[0].split(".")])})
print("main program:", subprocess.run(["lipo", "-archs", str(app / "Contents/MacOS/DeskMemory")], capture_output=True, text=True).stdout.strip())
for line in bad:
    print("BAD", line)
sys.exit(bool(bad))
