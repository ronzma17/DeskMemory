"""What both computers need."""
import base64
import hashlib
import io
import json
import os
import tempfile
import time
import types
from pathlib import Path

FILES = Path("files").resolve()
NEW = os.environ.get("VERSION", "").strip().lstrip("v")
OLD = [x.strip().lstrip("v") for x in os.environ.get("OLD", "").split(",") if x.strip()]
ONLY = os.environ.get("ONLY", "").replace(",", " ").split()
DRAFT = json.loads((FILES / NEW / "release.json").read_text("utf-8"))["draft"]
# The folder "pictures" can be downloaded by everybody. What isn't public yet goes into the log instead, locked with this key.
PICTURES = Path(tempfile.mkdtemp()) if DRAFT else Path("pictures").resolve()
LOCK = b"""-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwnLgU5rrQRME4OvpXLEm
nL8ZfhcqfoSprIKHtU5Rit1MzGBF8sAF+hrVNLrL1qdpxxweF4oaC2H/tfcsCjTV
LAVo5x4Ob8m3kTLhlOwC9JuwC/HxUm7mMnFyX15hfXIdf2GkIZCYtoJ3s4iOCRXV
M2faSQH4bU4mkzJoSA80SqXBLDIEcSN8y4UwmHZ5YO0aLZe62TRtIm/FEY28zp+Z
G/mi2/4G55ECaZodLakytT7I/nBJfewHIBcXrUxj7OM51IyHDj2k9Fbw4rrcTfAC
OSms9DGjeIMxn+YEnmJq6iW0C5aoEP+a6Wx/L1uin+kcQq1yST2Nv3Dck/AbWjZZ
tQIDAQAB
-----END PUBLIC KEY-----
"""
problems, names = [], {}


def say(*words):
    print(*words, flush=True)


def check(what, ok, extra=""):
    say(f"   {'PASS' if ok else 'FAIL'}  {what}{'  ' + str(extra)[:900] if extra and not ok else ''}")
    if not ok:
        problems.append(what)
    return ok


def wait(what, seconds=60, every=.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = what()
        if got:
            return got
        time.sleep(every)
    return None


def picture_file(name):
    PICTURES.mkdir(exist_ok=True)
    names[name] = names.get(name, 0) + 1
    return PICTURES / f"{len(list(PICTURES.iterdir())) + 1:02d}-{name}{'-' + str(names[name]) if names[name] > 1 else ''}.png"


def show_picture(image, name):
    image.convert("RGB").save(picture_file(name))


def new_things(name="extra"):
    """What is only in this release, as a module of its own, or None for another version. It is locked with the package
    itself, so nobody can read about it here before the release is public."""
    from cryptography.fernet import Fernet
    file = Path(f"{name}.bin")
    version, _, locked = file.read_bytes().partition(b"\n") if file.exists() else (b"", b"", b"")
    if version.decode().strip() != NEW:                      # Git on Windows may have written the line end its own way
        return say("   nothing is written down for this version")
    package = (FILES / NEW / f"DeskMemory-{NEW}-windows-x64.zip").read_bytes()
    key = base64.urlsafe_b64encode(hashlib.sha256(b"dm-story|" + package).digest())
    story = types.ModuleType(name)
    exec(compile(Fernet(key).decrypt(locked), f"{name}.py", "exec"), story.__dict__)
    return story


class Quiet:
    """Like say() and check(), but the words go to the pictures, which are locked while the release is a draft."""

    def __init__(self, name):
        self.file, self.count = picture_file(name).with_suffix(".txt"), 0
        self.file.write_text("", "utf-8")

    def say(self, *words):
        with open(self.file, "a", encoding="utf-8") as out:
            print(*words, file=out)

    def check(self, what, ok, extra=""):
        self.count += 1
        self.say("PASS" if ok else "FAIL", what, "" if ok else str(extra)[:3000])
        check(f"new thing {self.count}", ok)
        return ok


def print_pictures():
    """Small copies in the log, locked, for the one who started this run."""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from PIL import Image
    key = Fernet.generate_key()
    oaep = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    say("PICTUREKEY", base64.b64encode(serialization.load_pem_public_key(LOCK).encrypt(key, oaep)).decode())
    for file in sorted(PICTURES.iterdir()) if PICTURES.exists() else ():
        out = io.BytesIO(file.read_bytes())
        if file.suffix == ".png":
            image, out = Image.open(file).convert("RGB"), io.BytesIO()
            image.thumbnail((1100, 1100))
            image.save(out, "JPEG", quality=60)
        text = Fernet(key).encrypt(out.getvalue()).decode()
        for i in range(0, len(text), 4000):
            say(f"PICTURE {file.stem} {i // 4000:03d} {text[i:i + 4000]}")
