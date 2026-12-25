"""Temporary, never merged: prints a file into the job's log, in numbered lines of text."""
import base64
import hashlib
import sys

path, name = sys.argv[1:]
with open(path, "rb") as f:
    data = f.read()
STEP = 3000                       # bytes a line, 4,000 letters
parts = range(0, len(data), STEP)
print(f"@@FILE {name} {len(data)} {len(parts)} {hashlib.sha256(data).hexdigest()}")
for n, at in enumerate(parts):
    print(f"@@{n} {base64.b64encode(data[at:at + STEP]).decode()}")
print(f"@@END {name}", flush=True)
