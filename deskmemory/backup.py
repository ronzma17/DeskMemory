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
import time
import zipfile
from pathlib import Path

from .crypto import KEY_FILE, _protect, decrypt_bytes, encrypt_bytes

RECOVERY_FILE = "key.recovery"
_MAGIC = b"SMr1"   # "DeskMemory recovery, version 1"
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
        raise ValueError("not a DeskMemory recovery file")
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
def snapshot_db(db_path: Path, master: bytes, target: Path, *, include_paths=False) -> set[str] | None:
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
        if include_paths:
            # The recorder writes the file before committing the capture. A
            # pending picture (or one left by an interrupted cleanup) must
            # never slip into a backup of an earlier point in time.
            rows = dst.execute("SELECT image_path FROM captures WHERE image_path != ''")
            return {rel.replace("\\", "/") for (rel,) in rows}
    finally:
        dst.close()
        src.close()


def export_all(data_dir: Path, db_path: Path, master: bytes, out: Path, *,
               with_recovery: bool = True, key_shots_only: bool = False, progress=None,
               no_shots: bool = False) -> dict:
    """Everything into one .smbak file (a zip). Works while recording (see snapshot_db).

    with_recovery=False: no key inside at all (cloud backups in convenient mode:
      the key comes back from the server's key vault instead).
    key_shots_only=True: only the small key screenshots, not the last 7 days of full
      ones (keeps a daily cloud backup a few hundred MB instead of 1-2 GB).
    progress(done_bytes, total_bytes): called as files go in (12-10: the progress bar).
    no_shots=True (12-16): the database and settings only, "DeskMemory export v2 packs": the
      cloud backup, whose screenshots are already in Drive as packs (packs.py).
    """
    if with_recovery and not has_recovery(data_dir):
        raise RuntimeError("Set up a recovery code first: python -m deskmemory recovery")
    from . import jobs
    with jobs.heavy("backup"):
        return _export_all(data_dir, db_path, master, out, with_recovery, key_shots_only, progress, no_shots)


FORMAT_PACKS = "DeskMemory export v2 packs\n"   # 12-16: screenshots are in Drive packs, not inside
PACKS_PENDING = "cloud_restore_incomplete"


def media_path(rel: str) -> str:
    """Portable internal names only. Reject unsafe Windows paths even on a Mac."""
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if (len(parts) < 2 or parts[0] not in ("shots", "uploads")
            or any(not p or p.endswith((".", " ")) or ":" in p or "\0" in p for p in parts)):
        raise ValueError("bad path in backup")
    return rel


def _restore_refs(store, data_dir, packed):
    """Only compact local images retain an anchor. Rebuild from the actual
    file contents before deletion or retention can run in this profile."""
    from . import delta
    store.conn.execute("DELETE FROM shot_refs")
    if packed:  # every image in a Drive pack is standalone
        return
    children = store.conn.execute(
        "SELECT id,image_path FROM captures WHERE image_path LIKE 'shots/%.dmd.enc'").fetchall()
    if not children:
        return
    bases = {rel: cid for cid, rel in store.conn.execute(
        "SELECT id,image_path FROM captures WHERE (image_path LIKE 'shots/%.webp.enc' "
        "OR image_path LIKE 'shots/%.bands.dmr.enc') AND image_path NOT LIKE '%.thumb.%'")}
    for cid, rel in children:
        child = data_dir / rel
        if not child.is_file():
            continue  # a partial restore will clear this picture
        raw = delta._read(store.key, child)
        name = delta.base_name(raw)
        if name is None:
            continue  # already flattened
        anchor = child.with_name(name)
        base = bases.get(anchor.relative_to(data_dir).as_posix())
        if base is None or not anchor.is_file():
            raise ValueError("Missing screenshot anchor")
        delta.check_base(raw, delta._read(store.key, anchor))
        store.conn.execute("INSERT INTO shot_refs(child,base) VALUES (?,?)", (cid, base))


def _prepare_import(data_dir: Path, master: bytes, packed: bool) -> None:
    """Older Windows captures use backslashes. Migrate only the restored database,
    never browsing history, original file paths, or the live database."""
    from .store import Store
    s = Store(data_dir / "screenmemory.db", master)
    try:
        with s.conn:
            for table, fields in (("captures", ("image_path",)), ("uploads", ("rel",)),
                                  ("cloud_files", ("rel", "entry"))):
                columns = {r[1] for r in s.conn.execute(f"PRAGMA table_info({table})")}
                for field in fields:
                    if field not in columns:
                        continue
                    for (rel,) in s.conn.execute(f"SELECT {field} FROM {table} WHERE {field} != ''"):
                        media_path(rel)
                    s.conn.execute(f"UPDATE {table} SET {field} = replace({field}, ?, '/') "
                                   f"WHERE instr({field}, ?) > 0", ("\\", "\\"))
            _restore_refs(s, data_dir.resolve(), packed)
            if packed:
                # A partial download must never be treated as a user's deletion.
                s.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, '1')", (PACKS_PENDING,))
    finally:
        s.close()


def _export_files(data_dir, key_shots_only, referenced):
    from .uploads import BIG
    if referenced is None:
        return []
    # Store anchors first, even if the recording clock moved backwards.
    shots = sorted((p for p in (data_dir / "shots").rglob("*.enc")
                    if p.relative_to(data_dir).as_posix() in referenced),
                   key=lambda p: (p.name.lower().endswith(".dmd.enc"), p))
    if key_shots_only:                # 12-10: pictures you uploaded are kept whole, like key screenshots
        shots = [f for f in shots if ".thumb." in f.name or f.name.startswith(("up_", "sn_"))]   # 12-16: + screenshots you took
    ups = sorted((data_dir / "uploads").glob("*.enc"))
    if key_shots_only:                # the cloud copy: files up to 50 MB (bigger ones stay in local backups)
        ups = [f for f in ups if f.stat().st_size <= BIG + 64]
    return shots + ups


def _write_media(z, data_dir, master, path, partial):
    """A full backup can share the very same anchor. Never add the anchor to
    a partial export just to make one selected picture readable."""
    from . import delta
    rel = path.relative_to(data_dir).as_posix()
    if not rel.startswith("shots/") or not rel.lower().endswith(".dmd.enc"):
        # ZipFile.write normalizes rel with the host OS. On Windows this
        # leaves backslashes in the in-memory name, so the anchor read below
        # fails its comparison with the slash-separated ZIP header.
        with path.open("rb") as src:
            stat = os.fstat(src.fileno())
            info = zipfile.ZipInfo(rel, time.localtime(stat.st_mtime)[:6])
            info.file_size = stat.st_size  # let zipfile select ZIP64 for large uploads
            info.external_attr = (stat.st_mode & 0xFFFF) << 16
            info.compress_type = z.compression
            with z.open(info, "w") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        return
    blob = path.read_bytes()
    try:
        data = decrypt_bytes(master, blob)
    except delta.DAMAGED:
        return              # 12-24: nothing in it to save, and it must not cost the whole backup
    base = delta.base_name(data)
    if base:
        if partial:
            try:
                blob = encrypt_bytes(master, delta.resolve(master, path, data))
            except FileNotFoundError as e:
                raise ValueError("Missing screenshot anchor") from e
        else:
            # Verify the actual bytes already in the archive, not a file
            # which may have been replaced in the live directory.
            anchor = path.with_name(base).relative_to(data_dir).as_posix()
            try:
                whole = decrypt_bytes(master, z.read(anchor))
            except KeyError as e:
                raise ValueError("Missing screenshot anchor") from e
            except delta.DAMAGED:
                return      # its anchor is the damaged one
            delta.check_base(data, whole)
    z.writestr(rel, blob)


def _export_all(data_dir, db_path, master, out, with_recovery, key_shots_only, progress, no_shots=False) -> dict:
    from . import jobs
    db_size = Path(db_path).stat().st_size if Path(db_path).exists() else 0
    jobs.need_room(data_dir, db_size)
    snap = data_dir / f"export-snapshot-{out.name}.db.tmp"   # 12-10: own name: a local and a cloud backup can overlap
    tmp = out.with_name(out.name + ".tmp")
    try:
        referenced = snapshot_db(db_path, master, snap, include_paths=not no_shots)
        shots = _export_files(data_dir, key_shots_only, referenced)
        del referenced
        sizes = [f.stat().st_size for f in shots]
        total, done = snap.stat().st_size + sum(sizes), 0
        jobs.need_room(out.parent, total)
        out.parent.mkdir(parents=True, exist_ok=True)
        if progress:
            progress(0, total)
        # ZIP_STORED: no compression. Encrypted data looks random, so it can't shrink anyway.
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            z.writestr("FORMAT", FORMAT_PACKS if no_shots else "DeskMemory export v1\n")
            if with_recovery:
                z.write(data_dir / RECOVERY_FILE, RECOVERY_FILE)
            z.write(snap, "screenmemory.db")
            done += snap.stat().st_size
            if progress:                  # 12-16: a database-only snapshot reports its end too
                progress(done, total)
            settings = data_dir / "settings.json"
            if settings.exists():  # your exclusions can be private too: encrypt them
                z.writestr("settings.json.enc", encrypt_bytes(master, settings.read_bytes()))
            for f, n in zip(shots, sizes):
                try:
                    _write_media(z, data_dir, master, f, key_shots_only)
                except FileNotFoundError:     # deleted meanwhile (Delete from the viewer): it's gone anyway
                    pass
                done += n
                if progress:
                    progress(done, total)
        tmp.replace(out)
    finally:                          # a full disk or a quit half-way: no half files left behind
        tmp.unlink(missing_ok=True)
        snap.unlink(missing_ok=True)
    return {"screenshots": len(shots), "bytes": out.stat().st_size}


# ---- automatic backups -------------------------------------------------------------------
AUTO_PREFIX = "DeskMemory-auto-"
LAST_BACKUP = "last_auto_backup"   # meta key: unix time of the last automatic backup


def backup_due(store, s, now: float) -> bool:
    if not s.backup_folder or not s.backup_every_days:
        return False
    last = float(store.get_meta(LAST_BACKUP) or 0)
    return now - last >= s.backup_every_days * 86400


def auto_backup(store, data_dir: Path, db_path: Path, s, now: float | None = None) -> dict:
    """Write a new automatic backup into s.backup_folder, keep only the newest
    s.backup_keep of them (only OUR auto files are ever deleted there)."""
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
        if not z.read("FORMAT").startswith(b"DeskMemory export v1"):
            raise ValueError("not a DeskMemory export file")
        return unwrap_key(z.read(RECOVERY_FILE), code)


def _restore_links(groups):
    """ZIP stores each name independently. Only relink newly unpacked
    reuse files, and only when the entire encrypted contents match."""
    from .delta import REUSE_SUFFIXES
    for paths in groups.values():
        if len(paths) < 2:
            continue
        first = min(paths, key=lambda p: p.name.endswith(REUSE_SUFFIXES))
        for dest in paths:
            if dest == first or not dest.name.endswith(REUSE_SUFFIXES):
                continue
            try:
                with first.open("rb") as src, dest.open("rb") as dst:
                    chunks = iter(lambda: src.read(128 * 1024), b"")
                    if any(chunk != dst.read(len(chunk)) for chunk in chunks) or dst.read(1):
                        continue
                tmp = dest.with_name(".dm-link-" + secrets.token_hex(10) + ".tmp")
                os.link(first, tmp, follow_symlinks=False)
                try:
                    tmp.replace(dest)
                finally:
                    tmp.unlink(missing_ok=True)
            except (OSError, NotImplementedError):
                pass  # Target volume may not support links. Keep both copies.


def import_all(archive: Path, data_dir: Path, code: str | None = None, *,
               master: bytes | None = None, progress=None) -> dict:
    """Unpack an export into an EMPTY data folder and make the key work on this PC.
    The key comes from the recovery `code`, or is given directly (`master`, from the
    server's key vault in convenient mode). progress(done_bytes, total_bytes) as it unpacks."""
    from .delta import LOSSLESS_SUFFIXES, REUSE_SUFFIXES
    data_dir = Path(data_dir)
    if (data_dir / "screenmemory.db").exists():
        raise RuntimeError(f"{data_dir} already has data. Move it away first"
                           " (import never overwrites).")
    if master is None:
        master = read_export_key(archive, code or "")  # wrong code -> ValueError, nothing written
    else:
        _check_key(archive, master)                     # wrong key -> ValueError, nothing written
    data_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        try:
            packed = z.read("FORMAT").decode(errors="replace") == FORMAT_PACKS
        except KeyError:
            packed = False
        n = 0
        infos = z.infolist()
        # Size and CRC are only a shortlist, never a proof of equality.
        links = {(i.file_size, i.CRC): [] for i in infos if i.filename.endswith(REUSE_SUFFIXES)}
        total, done = sum(i.file_size for i in infos), 0
        for info in infos:
            name = info.filename
            if progress:
                progress(done, total)
            done += info.file_size
            if name == "FORMAT":
                continue
            if name not in ("screenmemory.db", "settings.json.enc", RECOVERY_FILE):
                name = media_path(name)
            target = (data_dir / name).resolve()
            if data_dir.resolve() not in target.parents:  # a crafted zip can't write elsewhere
                raise ValueError(f"bad path in archive: {name}")
            if name == "settings.json.enc":
                # Restoring another machine's preferences cannot authorize AI requests here.
                import json
                prefs = json.loads(decrypt_bytes(master, z.read(name)))
                if not isinstance(prefs, dict):
                    raise ValueError("invalid settings in backup")
                prefs["ai_enabled"] = prefs["ai_opt_in"] = False
                (data_dir / "settings.json").write_text(
                    json.dumps(prefs, indent=2, ensure_ascii=False), encoding="utf-8")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            group = links.get((info.file_size, info.CRC))
            if (group is not None and name.startswith("shots/") and name.endswith(LOSSLESS_SUFFIXES)
                    and not target.exists()):
                group.append(target)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            n += name.startswith("shots/")
    _prepare_import(data_dir, master, packed)
    _restore_links(links)
    # The key, locked to THIS Windows account (DPAPI) like a fresh install.
    tmp = data_dir / (KEY_FILE + ".tmp")
    tmp.write_bytes(_protect(master))
    tmp.replace(data_dir / KEY_FILE)
    if packed:          # 12-16: the screenshots come from Drive next (packs.fill), then finish_unpack
        return {"screenshots": n, "text_only": 0, "packs": True}
    missing = _forget_missing_images(data_dir, master)
    return {"screenshots": n, "text_only": missing}


def _check_key(archive: Path, master: bytes) -> None:
    """Does `master` open this archive's database? Tried BEFORE writing anything."""
    import tempfile

    import sqlcipher3
    from .crypto import db_key_pragma
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory() as d:
        db = Path(d) / "check.db"
        db.write_bytes(z.read("screenmemory.db"))
        conn = sqlcipher3.connect(str(db))
        try:
            conn.execute(db_key_pragma(master))
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except Exception:
            raise ValueError("this key doesn't open that backup") from None
        finally:
            conn.close()


def _forget_missing_images(data_dir: Path, master: bytes, *, packs_complete: bool = False) -> int:
    """A cloud backup carries only key screenshots: point the rest at '' (text only),
    the same as screenshots the keep rules removed. Returns how many."""
    from .store import Store
    s = Store(data_dir / "screenmemory.db", master)
    try:
        rows = s.conn.execute("SELECT id, image_path FROM captures WHERE image_path != ''")
        gone = [cid for cid, rel in rows if not (data_dir / media_path(rel)).is_file()]
        with s.conn:
            s.conn.executemany("UPDATE captures SET image_path = '' WHERE id = ?", [(i,) for i in gone])
            if gone:
                s.conn.execute("DELETE FROM shot_hashes WHERE cid IN (SELECT id FROM captures WHERE image_path = '')")
            if packs_complete:
                s.conn.execute("DELETE FROM meta WHERE key = ?", (PACKS_PENDING,))
        return len(gone)
    finally:
        s.close()
