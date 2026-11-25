"""Recovery code + export / import (week 4, step 4). Decided 11-24: no login, no server.

The problem: key.dpapi can only be opened by YOUR Windows account on THIS PC.
New computer, reinstalled Windows, dead disk -> the key is gone -> all data is
unreadable. So:

    recovery code   20 random characters, shown ONCE, e.g. 7KQM-2WXP-H9DC-T4RB-MN3F.
                    A second copy of the key is locked with it (key.recovery).
                    Keep the code in a password manager or on paper.
    export          one file with everything: database, screenshots (both already
                    encrypted), settings (encrypted here), key.recovery.
                    NOT key.dpapi: that one only works on this PC anyway.
    import          on the new PC: the file + the code -> everything back.

Why the code is strong enough: 20 characters from a 32-letter alphabet is
100 bits of randomness; guessing it is like guessing a random AES-100 key.
scrypt on top makes every single guess cost ~50 ms of CPU and 32 MB of memory.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import zipfile
from pathlib import Path

from .crypto import KEY_FILE, _protect, decrypt_bytes, encrypt_bytes

RECOVERY_FILE = "key.recovery"
_MAGIC = b"SMr1"   # "ScreenMemory recovery, version 1"
# Crockford's base32: no I, L, O, U, so nothing can be misread (0/O, 1/I/l).
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
GROUPS, GROUP_LEN = 5, 4
SCRYPT = dict(n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)


# ---- recovery code ----------------------------------------------------------------------
def new_code() -> str:
    """secrets, not random: random is predictable (fine for games, not for keys)."""
    chars = "".join(secrets.choice(ALPHABET) for _ in range(GROUPS * GROUP_LEN))
    return "-".join(chars[i:i + GROUP_LEN] for i in range(0, len(chars), GROUP_LEN))


def normalize_code(code: str) -> str:
    """Forgive how people type it: lower case, spaces or no dashes, O for 0, I/L for 1."""
    c = code.upper().replace("-", "").replace(" ", "")
    return c.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))


def _code_key(code: str, salt: bytes) -> bytes:
    return hashlib.scrypt(normalize_code(code).encode(), salt=salt, **SCRYPT)


def wrap_key(master: bytes, code: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, nonce = os.urandom(16), os.urandom(12)
    return _MAGIC + salt + nonce + AESGCM(_code_key(code, salt)).encrypt(nonce, master, _MAGIC)


def unwrap_key(blob: bytes, code: str) -> bytes:
    """Raises ValueError if the code is wrong."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(_MAGIC):
        raise ValueError("not a ScreenMemory recovery file")
    salt, nonce, ct = blob[4:20], blob[20:32], blob[32:]
    try:
        return AESGCM(_code_key(code, salt)).decrypt(nonce, ct, _MAGIC)
    except InvalidTag:
        raise ValueError("wrong recovery code") from None


def has_recovery(data_dir: Path) -> bool:
    return (Path(data_dir) / RECOVERY_FILE).exists()


def save_recovery(data_dir: Path, master: bytes, code: str) -> None:
    path = Path(data_dir) / RECOVERY_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(wrap_key(master, code))
    tmp.replace(path)


def check_code(data_dir: Path, code: str, master: bytes) -> bool:
    try:
        return unwrap_key((Path(data_dir) / RECOVERY_FILE).read_bytes(), code) == master
    except ValueError:
        return False


# ---- export / import ----------------------------------------------------------------------
def snapshot_db(db_path: Path, master: bytes, target: Path) -> None:
    """A consistent copy of the database, even while the recorder keeps writing.

    SQLite's online BACKUP copies page by page and starts over if someone writes
    in between, so the copy is always one moment in time, never half old / half
    new. The copy is encrypted with the same key (it's keyed before the copy).
    """
    import sqlcipher3
    from .crypto import db_key_pragma
    target.unlink(missing_ok=True)
    src = sqlcipher3.connect(str(db_path), timeout=30)
    src.execute(db_key_pragma(master))
    dst = sqlcipher3.connect(str(target))
    dst.execute(db_key_pragma(master))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def export_all(data_dir: Path, db_path: Path, master: bytes, out: Path) -> dict:
    """Everything into one .smbak file (a zip). Works while recording (see snapshot_db)."""
    if not has_recovery(data_dir):
        raise RuntimeError("Set up a recovery code first: python -m screenmemory recovery")
    snap = data_dir / "export-snapshot.db.tmp"
    snapshot_db(db_path, master, snap)
    shots = sorted((data_dir / "shots").rglob("*.enc")) if (data_dir / "shots").exists() else []
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    # ZIP_STORED: no compression. Encrypted data looks random, so it can't shrink anyway.
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
        z.writestr("FORMAT", "ScreenMemory export v1\n")
        z.write(data_dir / RECOVERY_FILE, RECOVERY_FILE)
        z.write(snap, "screenmemory.db")
        settings = data_dir / "settings.json"
        if settings.exists():  # your exclusions can be private too: encrypt them
            z.writestr("settings.json.enc", encrypt_bytes(master, settings.read_bytes()))
        for f in shots:
            z.write(f, f.relative_to(data_dir).as_posix())
    tmp.replace(out)
    snap.unlink(missing_ok=True)
    return {"screenshots": len(shots), "bytes": out.stat().st_size}


# ---- automatic backups -------------------------------------------------------------------
AUTO_PREFIX = "ScreenMemory-auto-"
LAST_BACKUP = "last_auto_backup"   # meta key: unix time of the last automatic backup


def backup_due(store, s, now: float) -> bool:
    if not s.backup_folder or not s.backup_every_days:
        return False
    last = float(store.get_meta(LAST_BACKUP) or 0)
    return now - last >= s.backup_every_days * 86400


def auto_backup(store, data_dir: Path, db_path: Path, s, now: float | None = None) -> dict:
    """Write a new automatic backup into s.backup_folder, keep only the newest
    s.backup_keep of them (only OUR auto files are ever deleted there)."""
    import time
    from datetime import datetime
    now = now or time.time()
    folder = Path(s.backup_folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{AUTO_PREFIX}{datetime.fromtimestamp(now):%Y-%m-%d_%H%M}.smbak"
    r = export_all(data_dir, db_path, store.key, out)
    store.set_meta(LAST_BACKUP, str(now))
    # Names sort by date (YYYY-MM-DD_HHMM), so the last ones are the newest.
    olds = sorted(folder.glob(f"{AUTO_PREFIX}*.smbak"))[:-max(1, s.backup_keep)]
    for f in olds:
        f.unlink()
    r.update(path=out, removed=len(olds))
    return r


def read_export_key(archive: Path, code: str) -> bytes:
    with zipfile.ZipFile(archive) as z:
        if not z.read("FORMAT").startswith(b"ScreenMemory export v1"):
            raise ValueError("not a ScreenMemory export file")
        return unwrap_key(z.read(RECOVERY_FILE), code)


def import_all(archive: Path, data_dir: Path, code: str) -> dict:
    """Unpack an export into an EMPTY data folder and make the key work on this PC."""
    data_dir = Path(data_dir)
    if (data_dir / "screenmemory.db").exists():
        raise RuntimeError(f"{data_dir} already has data. Move it away first"
                           " (import never overwrites).")
    master = read_export_key(archive, code)      # wrong code -> ValueError, nothing written
    data_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        n = 0
        for name in z.namelist():
            if name == "FORMAT":
                continue
            target = (data_dir / name).resolve()
            if data_dir.resolve() not in target.parents:  # a crafted zip can't write elsewhere
                raise ValueError(f"bad path in archive: {name}")
            if name == "settings.json.enc":
                (data_dir / "settings.json").write_bytes(decrypt_bytes(master, z.read(name)))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            n += name.startswith("shots/")
    # The key, locked to THIS Windows account (DPAPI) like a fresh install.
    tmp = data_dir / (KEY_FILE + ".tmp")
    tmp.write_bytes(_protect(master))
    tmp.replace(data_dir / KEY_FILE)
    return {"screenshots": n}
