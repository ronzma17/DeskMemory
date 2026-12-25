"""Encryption at rest (week 3, step 3): the database AND the screenshots.

    master key   32 random bytes, made once. Saved in key.dpapi, wrapped with
                 Windows DPAPI: only YOUR Windows account on THIS computer can
                 unwrap it (Windows ties it to your login). No password to type.
    database     SQLCipher: the whole SQLite file is AES-256 encrypted, page by
                 page, and full-text search still works (it's the same SQLite).
    screenshots  AES-256-GCM per file: <name>.<jpg|webp|avif|dmr|dmd>.enc

What this protects against: the disk / a backup / a copied folder ending up in
someone else's hands, other Windows accounts on the same PC.
What it does NOT protect against: a program running as YOU while you're logged
in (it can ask DPAPI just like DeskMemory does). Nothing at this level can.

Lose key.dpapi (or your Windows account) and the data can't be read: that is
the point. rescue.py keeps a second copy of the file, for the day a power cut
or a bad disk damages the first one.
"""
from __future__ import annotations

import hashlib
import io
import os
import sys
import tempfile
from pathlib import Path

KEY_FILE = "key.dpapi"
KEY_COPY = "key.copy.dpapi"
_MAGIC = b"SMe1"          # file starts with this: "DeskMemory encrypted, version 1"
_NONCE = 12               # AES-GCM nonce size (bytes)


# ---- master key ----------------------------------------------------------------------
def _protect(data: bytes) -> bytes:
    if sys.platform == "win32":
        import win32crypt
        return win32crypt.CryptProtectData(data, "DeskMemory key", None, None, None, 0)
    if sys.platform == "darwin":
        from .mac_native import protect
        return protect(data)
    return data  # dev/test machines without DPAPI: plain file (warned below)


def _unprotect(blob: bytes) -> bytes:
    if sys.platform == "win32":
        import win32crypt
        return win32crypt.CryptUnprotectData(blob, None, None, None, 0)[1]
    if sys.platform == "darwin":
        from .mac_native import unprotect
        return unprotect(blob)
    return blob


class KeyMissing(RuntimeError):
    """A memory is here, and the key it was made with is not."""


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def load_key(data_dir: Path | str, create: bool = True) -> bytes:
    """The master key. Made on first use; afterwards always the same one."""
    path = Path(data_dir) / KEY_FILE
    if path.exists():
        return _unprotect(path.read_bytes())
    if not create:
        raise FileNotFoundError(path)
    # 12-25: never beside a memory that is already encrypted. A new key can't open it, and would only
    # make a lost key look like a damaged memory. (The path is looked at again last: another first
    # launch may be making both right now, the key first.)
    db = path.with_name("screenmemory.db")
    if _size(db) and not is_plain_sqlite(db) and not path.exists():
        raise KeyMissing(f"{path} is gone. Only that key opens {db.name}.")
    key = os.urandom(32)  # the operating system's cryptographic random generator
    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish a complete key exactly once, even across concurrent first launches.
    # Windows rename refuses an existing destination. POSIX rename overwrites it.
    wrapped = _protect(key)
    f = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".dm-key-", delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(wrapped)
            f.flush()
            os.fsync(f.fileno())       # on the disk before it gets the name: else a power cut leaves zeros
        try:
            if sys.platform == "win32":
                tmp.rename(path)
            else:
                os.link(tmp, path)
        except FileExistsError:
            return _unprotect(path.read_bytes())
    finally:
        tmp.unlink(missing_ok=True)
    if sys.platform not in ("win32", "darwin"):
        print(f"[crypto] no DPAPI on this OS: key saved UNPROTECTED in {path}")
    return key


def save_key(data_dir: Path | str, key: bytes) -> None:
    """Put a key that comes from somewhere else in place: a backup, a copy, the account."""
    from .privacy import _put
    _put(Path(data_dir) / KEY_FILE, _protect(key))


def subkey(master: bytes, purpose: str) -> bytes:
    """A separate key per use ('db', 'images') derived from the master key.

    Good practice ("key separation"): the same key is never used for two
    different ciphers, and one can't be worked out from the other.
    """
    return hashlib.blake2b(master, digest_size=32, person=purpose.encode()[:16]).digest()


def db_key_pragma(master: bytes) -> str:
    """SQLCipher's raw-key form x'...': the key is already random, so SQLCipher
    skips its slow password-stretching step (that's only needed for passwords)."""
    return f"PRAGMA key = \"x'{subkey(master, 'db').hex()}'\""


# ---- files ---------------------------------------------------------------------------
def encrypt_bytes(master: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(_NONCE)  # never reuse a nonce with the same key; random 96 bits is safe
    return _MAGIC + nonce + AESGCM(subkey(master, "images")).encrypt(nonce, data, _MAGIC)


def decrypt_bytes(master: bytes, blob: bytes) -> bytes:
    """Raises if the file was changed or the key is wrong (GCM checks a tag)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith(_MAGIC):
        raise ValueError("not a DeskMemory encrypted file")
    nonce = blob[len(_MAGIC):len(_MAGIC) + _NONCE]
    return AESGCM(subkey(master, "images")).decrypt(nonce, blob[len(_MAGIC) + _NONCE:], _MAGIC)


def encrypt_stream(master: bytes, target, chunks) -> None:
    """Same SMe1 format as encrypt_bytes, for a private staged file only.
    The caller discards the entire file on any read, write or finalization error.
    """
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    nonce = os.urandom(_NONCE)
    enc = Cipher(algorithms.AES(subkey(master, "images")), modes.GCM(nonce)).encryptor()
    enc.authenticate_additional_data(_MAGIC)
    target.write(_MAGIC + nonce)
    for chunk in chunks:
        target.write(enc.update(chunk))
    target.write(enc.finalize())
    target.write(enc.tag)


def write_encrypted(master: bytes, path: Path, data: bytes) -> None:
    # 12-10: the day's folder may not exist yet (merging into an account backup that only
    # carried key screenshots, so it has no folder for that day): make it
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(encrypt_bytes(master, data))
    tmp.replace(path)  # never leaves a half-written file behind


def open_image(master: bytes, path: Path | str):
    """A screenshot as a PIL image, decrypted in memory (never written out plain)."""
    from PIL import Image
    from . import delta, regions
    path = Path(path)
    if path.suffix.lower() == ".enc":
        data = decrypt_bytes(master, path.read_bytes())
        if delta.is_delta(data):
            return delta.decode(master, path, data)
        return regions.decode(data) if regions.is_region(data) else Image.open(io.BytesIO(data))
    return Image.open(path)  # older, not yet encrypted screenshot


def is_plain_sqlite(path: Path | str) -> bool:
    """An unencrypted SQLite file starts with this text; an encrypted one is random bytes."""
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except FileNotFoundError:
        return False
