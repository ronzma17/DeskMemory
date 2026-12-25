"""Screenshots in Google Drive, uploaded once (12-16).

Before, every cloud backup was one big file: the database AND every key screenshot, uploaded
whole each time and kept twice. After a few months that is gigabytes, sent again and again,
and the 15 GB free Drive fills up. Now:

* The screenshots go up in "packs": each backup sends only the files that aren't up yet.
  An explicitly kept DMD patch becomes a standalone lossless WebP. Its
  otherwise ineligible base never needs to be sent.
  Legacy JPEG keys go as smaller WebP copies. Native WebP, AVIF and layered DMR keys,
  pictures and files you added go as they are. Everything in a pack is encrypted with
  the account key, like on the PC.
* Which pack holds which file is a table in the database itself (cloud_files), so the
  database snapshot (cloud.py, "DeskMemory export v2") says where all its screenshots are.
  Restore: the newest database, then the packs it needs (fill). Only the smaller
  copies with an extra .webp suffix are converted back to JPEG.
* Tidy: a pack that holds deleted screenshots, or one of many small packs, is rebuilt from
  the files on this PC and the old one deleted once two newer database snapshots no longer
  need it. So what you delete leaves Drive too, within about two backups, and Drive doesn't
  fill with hundreds of tiny files.

Drive names: screenmemory-pack-<computer>-<YYYYMMDD_HHMMSS>-<hex>.smpack (not listed as
backups: drive.list_backups only takes screenmemory-backup-*.smbak).
"""
from __future__ import annotations

import io
import json
import secrets
import time
import zipfile
from datetime import datetime
from pathlib import Path

from . import drive
from .backup import PACKS_PENDING, media_path
from .crypto import decrypt_bytes, encrypt_bytes, write_encrypted

PACK_PREFIX = "screenmemory-pack-"
WEBP_WIDTH = 1280            # px: the Drive copy of a key screenshot
WEBP_QUALITY = 75
PACK_MAX = 400_000_000       # bytes: a pack is closed at about this size
SMALL = 50_000_000           # a pack under this counts as small (tidied when there are many)
MANY_SMALL = 24              # this many small packs: combine them
TIDY_MAX = 2_000_000_000     # at most this much rebuilt in one backup (the rest next time)
RETIRED = "cloud_packs_retired"   # meta: [{"name", "at"}] packs to delete once no snapshot needs them
TABLE = ("CREATE TABLE IF NOT EXISTS cloud_files "
         "(rel TEXT PRIMARY KEY, pack TEXT NOT NULL, size INTEGER NOT NULL DEFAULT 0, at REAL NOT NULL DEFAULT 0,"
         " entry TEXT NOT NULL DEFAULT '')")
# entry: the file's name inside the pack when it isn't rel: a merge copied it here under a new
# name (merge.py renames on a clash, uploads get new numbers), but the bytes in Drive are the same.


def ensure_conn(conn) -> None:
    conn.execute(TABLE)
    if "entry" not in {r[1] for r in conn.execute("PRAGMA table_info(cloud_files)")}:
        conn.execute("ALTER TABLE cloud_files ADD COLUMN entry TEXT NOT NULL DEFAULT ''")


def ensure_table(store) -> None:
    with store.lock:
        ensure_conn(store.conn)
        store.conn.commit()


def carry(src, dst, moved: list[tuple[str, str]]) -> int:
    """12-16: two computers' memories merged. The pictures copied over from src are already in
    Drive (src's packs): the merged memory points at the same packs instead of uploading them a
    second time. Only when both use the same key (the packs are encrypted with it); otherwise
    they simply go up again. moved: [(rel in src, rel in dst)]."""
    if not moved or src.key != dst.key:
        return 0
    try:
        rows = {r: (p, n, a, e) for r, p, n, a, e in src.conn.execute("SELECT rel, pack, size, at, entry FROM cloud_files")}
    except Exception:
        try:
            rows = {r: (p, n, a, "") for r, p, n, a in src.conn.execute("SELECT rel, pack, size, at FROM cloud_files")}
        except Exception:                          # src never backed up to Drive
            return 0
    out = []
    for old, new in moved:
        if not old or not new:
            continue
        old, new = media_path(old), media_path(new)
        hit = rows.get(old)
        if hit:
            pack, n, at, entry = hit
            out.append((new, pack, n, at, entry or old))
    if out:
        ensure_conn(dst.conn)
        dst.conn.executemany("INSERT OR REPLACE INTO cloud_files (rel, pack, size, at, entry) VALUES (?, ?, ?, ?, ?)", out)
        dst.conn.commit()
    return len(out)


def eligible(rel: str) -> bool:
    """What goes to Drive: key screenshots, pictures you uploaded or took, files you added
    (the last 7 days' full screenshots stay on this PC, as before)."""
    name = rel.rsplit("/", 1)[-1]
    if rel.startswith("uploads/"):
        return True
    return rel.startswith("shots/") and (".thumb." in name or name.startswith(("up_", "sn_")))


def kept_images(store) -> set[str]:
    """Only explicitly kept screenshots. A favourite interval is not an upload request."""
    from . import uploads
    out = set()
    with store.lock:
        ids = list(uploads.kept_shots(store))
        for start in range(0, len(ids), 500):
            batch = ids[start:start + 500]
            marks = ",".join("?" * len(batch))
            rows = store.conn.execute(f"SELECT image_path FROM captures WHERE id IN ({marks})", batch)
            out.update(media_path(rel) for (rel,) in rows if rel)
    return out


def candidates(data_dir: Path, protected: set[str] | None = None) -> dict[str, int]:
    """rel -> size of every file that belongs in Drive."""
    from .uploads import BIG
    data_dir = Path(data_dir)
    out: dict[str, int] = {}
    for folder in ("shots", "uploads"):
        base = data_dir / folder
        if not base.exists():
            continue
        for f in base.rglob("*.enc"):
            rel = f.relative_to(data_dir).as_posix()
            if not eligible(rel) and not (protected and rel in protected):
                continue
            try:
                size = f.stat().st_size
            except FileNotFoundError:
                continue
            if folder == "uploads" and size > BIG + 64:      # files over 50 MB stay in local backups
                continue
            out[rel] = size
    return out


def uploaded(store) -> dict[str, str]:
    with store.lock:
        return dict(store.conn.execute("SELECT rel, pack FROM cloud_files"))


def missing(store, data_dir: Path) -> dict[str, int]:
    """Files that belong in Drive and aren't up yet."""
    ensure_table(store)
    have = uploaded(store)
    pending = {rel: n for rel, n in candidates(data_dir, kept_images(store)).items() if rel not in have}
    # An interrupted cleanup can leave a complete file without a committed
    # row. Never sync that orphan, even if its filename looks like a key.
    keys = {rel for rel in pending if rel.startswith("shots/") and ".thumb." in rel}
    if keys:
        with store.lock:
            keys.difference_update(media_path(rel) for (rel,) in store.conn.execute(
                "SELECT image_path FROM captures WHERE image_path LIKE '%.thumb.%'"))
        for rel in keys:
            pending.pop(rel)
    return pending


def _uses_small_copy(rel: str) -> bool:
    # Never re-encode already optimized key screenshots. The extra .webp after
    # .enc signals a JPEG restore, unlike a native .thumb.webp.enc image.
    return rel.startswith("shots/") and rel.lower().endswith((".thumb.jpg.enc", ".thumb.jpeg.enc"))


def small_copy(master: bytes, blob: bytes) -> bytes:
    """A key screenshot's Drive copy: WebP, at most WEBP_WIDTH wide, encrypted again."""
    from PIL import Image
    img = Image.open(io.BytesIO(decrypt_bytes(master, blob)))
    img = img.convert("RGB")
    if img.width > WEBP_WIDTH:
        img = img.resize((WEBP_WIDTH, max(1, round(img.height * WEBP_WIDTH / img.width))), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "WEBP", quality=WEBP_QUALITY, method=4)
    return encrypt_bytes(master, out.getvalue())


def as_jpeg(master: bytes, blob: bytes) -> bytes:
    """A WebP copy back to what the app keeps on the PC: JPEG (4:4:4, like the recorder)."""
    from PIL import Image
    img = Image.open(io.BytesIO(decrypt_bytes(master, blob))).convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80, subsampling=0)
    return out.getvalue()


def build(data_dir: Path, master: bytes, rels: list[str], out: Path, progress=None, check=None) -> dict[str, int]:
    """One pack file from these files. Returns rel -> bytes it takes in the pack (files that
    vanished meanwhile, deleted from the viewer, are left out). 12-24: so are damaged ones. 1.0.7
    and older can't restore a pack with one in it, and tidy could swap a good copy in Drive for it."""
    from . import delta
    data_dir = Path(data_dir)
    done: dict[str, int] = {}
    tmp = out.with_name(out.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            z.writestr("FORMAT", "DeskMemory pack v1\n")
            for k, rel in enumerate(rels):
                if check:
                    check()
                try:
                    blob = (data_dir / rel).read_bytes()
                except FileNotFoundError:
                    continue
                name = rel
                try:
                    raw = decrypt_bytes(master, blob)
                    if rel.startswith("shots/") and rel.lower().endswith(".dmd.enc") and delta.is_delta(raw):
                        # Keep the database path but make this image independent.
                        blob = encrypt_bytes(master, delta.resolve(master, data_dir / rel, raw))
                except delta.DAMAGED as e:
                    print(f"[cloud] a damaged file stays out of the backup: {type(e).__name__}")
                    continue
                if _uses_small_copy(rel):
                    try:
                        blob, name = small_copy(master, blob), rel + ".webp"
                    except Exception:                  # odd file: send it as it is
                        pass
                z.writestr(name, blob)
                done[rel] = len(blob)
                if progress:
                    progress(k + 1, len(rels))
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return done


def _groups(rels: dict[str, int]) -> list[list[str]]:
    """Estimate only JPEG key screenshots at 1/3 of their original size."""
    out, cur, size = [], [], 0
    for rel in sorted(rels):
        n = rels[rel] // (3 if _uses_small_copy(rel) else 1)
        if cur and size + n > PACK_MAX:
            out.append(cur)
            cur, size = [], 0
        cur.append(rel)
        size += n
    if cur:
        out.append(cur)
    return out


def _pack_sizes(data_dir: Path, master: bytes, rels: list[str]) -> dict[str, int]:
    """Estimate standalone image sizes without re-encoding twice. A tiny
    local patch can expand to a whole 4K screenshot in a partial pack."""
    from . import delta
    sizes = {}
    for rel in rels:
        path = data_dir / rel
        try:
            size = path.stat().st_size
            base = (delta.base_name(delta._read(master, path))
                    if rel.startswith("shots/") and rel.lower().endswith(".dmd.enc") else None)
            if base:
                size += path.with_name(base).stat().st_size
        except delta.DAMAGED:        # or gone meanwhile: nothing to send
            continue
        sizes[rel] = size
    return sizes


def pack_name(dev: str, now: float) -> str:
    return f"{PACK_PREFIX}{dev}-{datetime.fromtimestamp(now):%Y%m%d_%H%M%S}-{secrets.token_hex(3)}.smpack"


def send(store, data_dir: Path, token: str, dev: str, rels: list[str], now: float, *, upload_kw: dict,
         progress=None, check=None) -> dict:
    """Build packs from these files, upload them, and write down where each file now is.
    upload_kw: pace / wait / check, passed on to drive.upload."""
    from .cloud import check_room
    data_dir = Path(data_dir)
    sizes = _pack_sizes(data_dir, store.key, rels)
    sent = {"files": 0, "bytes": 0, "packs": []}
    for group in _groups(sizes):
        name = pack_name(dev, now)
        tmp = data_dir / f"cloud-{name}.tmp"
        try:
            got = build(data_dir, store.key, group, tmp, check=check,
                        progress=(lambda n, of: progress("pack", n, of)) if progress else None)
            if not got:
                continue
            check_room(store, token, tmp.stat().st_size)
            info = drive.upload(token, tmp, name, {"stream": "pack", "device": dev},
                                progress=(lambda n, of: progress("upload", n, of)) if progress else None, **upload_kw)
            with store.lock:
                store.conn.executemany("INSERT OR REPLACE INTO cloud_files (rel, pack, size, at, entry) VALUES (?, ?, ?, ?, '')",
                                       [(rel, name, n, now) for rel, n in got.items()])
                store.conn.commit()
            sent["files"] += len(got)
            sent["bytes"] += tmp.stat().st_size
            sent["packs"].append({"name": name, "id": (info or {}).get("id", "")})
        finally:
            tmp.unlink(missing_ok=True)
    return sent


# ---- tidy: deleted screenshots leave Drive, small packs are combined -------------------------
def _retired(store) -> list[dict]:
    with store.lock:
        try:
            v = json.loads(store.get_meta(RETIRED) or "[]")
        except ValueError:
            v = []
    return [x for x in v if isinstance(x, dict) and x.get("name")]


def _referenced(conn) -> set[str]:
    """Logical file references, even when the image isn't on this computer."""
    refs = {media_path(r) for (r,) in conn.execute("SELECT image_path FROM captures WHERE image_path != ''")}
    if conn.execute("PRAGMA table_info(uploads)").fetchone():
        refs.update(media_path(r) for (r,) in conn.execute("SELECT rel FROM uploads WHERE rel != ''"))
    return refs


def plan_tidy(store, data_dir: Path) -> list[str]:
    """Packs worth rebuilding: ones holding files deleted from this PC, then (when there are
    many) the small ones. Never more than TIDY_MAX at a time."""
    data_dir = Path(data_dir)
    with store.lock:
        if store.get_meta(PACKS_PENDING):
            return []
        rows = store.conn.execute("SELECT rel, pack, size FROM cloud_files").fetchall()
    per: dict[str, dict] = {}
    for rel, pack, size in rows:
        p = per.setdefault(pack, {"live": 0, "dead": 0, "bytes": 0})
        p["bytes"] += size or 0
        p["live" if (data_dir / rel).exists() else "dead"] += 1
    gone = {x["name"] for x in _retired(store)}
    dead = [p for p, v in per.items() if v["dead"] and p not in gone]
    small = [p for p, v in per.items() if not v["dead"] and v["bytes"] < SMALL and p not in gone]
    picked = dead + (small if len(small) >= MANY_SMALL else [])
    out, total = [], 0
    for p in picked:
        if total and total + per[p]["bytes"] > TIDY_MAX:
            break
        out.append(p)
        total += per[p]["bytes"]
    return out


def tidy(store, data_dir: Path, token: str, dev: str, now: float, *, upload_kw: dict, progress=None, check=None) -> dict:
    """Rebuild the planned packs from the files still on this PC; the old ones are retired
    (deleted by forget_retired once no kept database snapshot needs them)."""
    old = plan_tidy(store, data_dir)
    if not old:
        return {"rebuilt": 0}
    data_dir = Path(data_dir)
    with store.lock:
        marks = ",".join("?" * len(old))
        rows = store.conn.execute(f"SELECT rel, pack FROM cloud_files WHERE pack IN ({marks})", old).fetchall()
    live = [rel for rel, _ in rows if (data_dir / rel).is_file()]
    if len(live) != len(rows):
        missing = {rel for rel, _ in rows} - set(live)
        with store.lock:
            # A lost local copy may still be retrievable from Drive. Keep that
            # mapping (and thus its whole pack) while the database refers to it.
            deleted = missing - _referenced(store.conn)
            store.conn.executemany("DELETE FROM cloud_files WHERE rel = ?", [(rel,) for rel in deleted])
            store.conn.commit()
    sent = send(store, data_dir, token, dev, live, now, upload_kw=upload_kw, progress=progress, check=check) if live else {"files": 0}
    with store.lock:
        left = {p for (p,) in store.conn.execute(f"SELECT DISTINCT pack FROM cloud_files WHERE pack IN ({marks})", old)}
        retired = _retired(store) + [{"name": p, "at": now} for p in old if p not in left]
        store.set_meta(RETIRED, json.dumps(retired))
    return {"rebuilt": len(old), "files": sent.get("files", 0)}


def forget_retired(store, token: str, snapshots: list[dict]) -> int:
    """Delete retired packs that no kept database snapshot points to any more: both kept
    snapshots were made after the pack was retired. snapshots: account_backups(), newest first."""
    from .cloud import KEEP_IN_DRIVE, snapshot_time
    with store.lock:
        if store.get_meta(PACKS_PENDING):
            return 0
    times = [snapshot_time(f) for f in snapshots[:KEEP_IN_DRIVE]]
    if len(times) < KEEP_IN_DRIVE:
        return 0
    oldest_kept = min(times)
    keep, gone = [], 0
    ids = {f["name"]: f["id"] for f in drive.list_packs(token)}
    for x in _retired(store):
        if x.get("at", 0) <= oldest_kept:          # retired before (or by the run that made) the oldest kept snapshot
            if x["name"] in ids:
                drive.delete(token, ids[x["name"]])
            gone += 1
        else:
            keep.append(x)
    with store.lock:
        store.set_meta(RETIRED, json.dumps(keep))
    return gone


# ---- restore: the packs a database snapshot needs ---------------------------------------------
def needed(data_dir: Path, master: bytes) -> dict[str, dict[str, str]]:
    """pack -> {name in the pack: rel here} for the files the restored database points to that
    aren't here yet."""
    from .store import Store
    data_dir = Path(data_dir)
    s = Store(data_dir / "screenmemory.db", master)
    try:
        ensure_conn(s.conn)
        want = _referenced(s.conn)
        out: dict[str, dict[str, str]] = {}
        for rel, pack, entry in s.conn.execute("SELECT rel, pack, entry FROM cloud_files"):
            rel = media_path(rel)
            if rel in want and not (data_dir / rel).is_file():
                entries = out.setdefault(pack, {})
                name = media_path(entry or rel)
                if name in entries and entries[name] != rel:
                    raise drive.DriveError("Drive backup incomplete: ambiguous pack entry",
                                           reason="invalid", stage="download")
                entries[name] = rel
        return out
    finally:
        s.close()


def fill(data_dir: Path, master: bytes, token: str | None, progress=None, *, allow_text_only=False) -> dict:
    """After a v2 database snapshot is unpacked: download its packs and put the screenshots
    back (WebP copies become JPEG again). Only an explicit recovery may skip a missing pack.
    12-24: a file that was damaged before it went up (build sent those too, up to 1.0.7) is left
    out. There is no better copy to wait for, and it must not cost all the others."""
    from cryptography.exceptions import InvalidTag
    data_dir = Path(data_dir)
    want = needed(data_dir, master)
    if not want:
        return {"screenshots": 0, "packs": 0}
    if not token:
        raise drive.DriveError("Drive backup incomplete: sign in again to download the pictures",
                               reason="auth", stage="download")
    ids = {f["name"]: f for f in drive.list_packs(token)}
    missing = want.keys() - ids.keys()
    if missing and not allow_text_only:
        raise drive.DriveError("Drive backup incomplete: a required pack is missing",
                               reason="missing", stage="download")
    total = sum(int(ids[p].get("size") or 0) for p in want if p in ids)
    done, n, unsealed = 0, 0, 0
    for pack, rels in want.items():
        f = ids.get(pack)
        if not f:
            continue
        tmp = data_dir / f"restore-{secrets.token_hex(4)}.smpack.tmp"
        size = int(f.get("size") or 0)
        try:
            base = done
            drive.download(token, f["id"], tmp, total=size,
                           progress=(lambda got, of, b=base: progress("download", b + got, total or of)) if progress else None)
            done += size
            with zipfile.ZipFile(tmp) as z:
                for info in z.infolist():
                    if info.filename == "FORMAT":
                        continue
                    name = media_path(info.filename)
                    entry = name.removesuffix(".webp")
                    rel = rels.get(entry)
                    if not rel:
                        continue
                    target = (data_dir / rel).resolve()
                    if data_dir.resolve() not in target.parents:     # a crafted zip can't write elsewhere
                        raise ValueError(f"bad path in pack: {name}")
                    blob = z.read(info)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if name.endswith(".webp"):
                        write_encrypted(master, target, as_jpeg(master, blob))
                    else:
                        try:
                            raw = decrypt_bytes(master, blob)  # authenticate before accepting an original
                        except (ValueError, InvalidTag) as e:
                            print(f"[restore] a damaged file in the backup is left out: {type(e).__name__}")
                            unsealed += isinstance(e, InvalidTag)
                            del rels[entry]
                            continue
                        if rel.startswith("shots/"):
                            from . import delta
                            if delta.is_delta(raw):
                                raise drive.DriveError("Drive backup incomplete: dependent screenshot in pack",
                                                       reason="invalid", stage="download")
                        target.write_bytes(blob)
                    del rels[entry]
                    n += 1
                if rels:
                    raise drive.DriveError("Drive backup incomplete: a pack is missing an expected file",
                                           reason="missing", stage="download")
        except (zipfile.BadZipFile, InvalidTag):
            raise drive.DriveError("Drive backup incomplete: damaged pack",
                                   reason="invalid", stage="download") from None
        finally:
            tmp.unlink(missing_ok=True)
    if unsealed and not n:           # not one file opens: that is the wrong key, not damage
        raise drive.DriveError("Drive backup incomplete: damaged pack", reason="invalid", stage="download")
    return {"screenshots": n, "packs": len(want) - len(missing), "incomplete": bool(missing)}


def delete_all(token: str, dev: str | None = None) -> int:
    """Remove packs from Drive (all, or one computer's): with its backups, when cloud backup is
    turned off for this computer or the account's memory is deleted."""
    n = 0
    for f in drive.list_packs(token):
        if dev is None or (f.get("appProperties") or {}).get("device") == dev:
            drive.delete(token, f["id"])
            n += 1
    return n


def stats(store) -> dict:
    ensure_table(store)
    with store.lock:
        files, size, packs = store.conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(size), 0), COUNT(DISTINCT pack) FROM cloud_files").fetchone()
    return {"files": files, "bytes": size, "packs": packs, "checked": time.time()}
