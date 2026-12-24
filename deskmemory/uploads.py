"""Pictures and files you add by hand (12-10): Gallery / Files > Upload, or drag them onto the window.

* A picture becomes a screenshot like the recorded ones (app UPLOAD_APP): it shows in the
  Gallery and the Timeline, its text is read (OCR) so search and the AI find it, and clean-up
  never shrinks or removes it (you added it on purpose).
* Any other file is kept as an encrypted copy in  <data>/uploads/<id>.enc  (so it's still there
  if the original goes), with its text taken out where we can (txt / csv / Word / Excel /
  PowerPoint / PDF) and indexed for search. It shows on the Files page.
* Both go on their own day: a photo's "taken" time, a file's last-modified time (or today).

Files over BIG are allowed (the page says how much room they take); over MAX they're refused.
"""
from __future__ import annotations

import io
import re
import secrets
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from .crypto import decrypt_bytes, encrypt_stream, write_encrypted
from .store import next_id_sql
from .textnorm import normalize

UPLOAD_APP = "DeskMemory.Upload"
SNIP_APP = "DeskMemory.Snip"          # 12-15: screenshots you took with the shortcut (snip.py)
MINE = (UPLOAD_APP, SNIP_APP)          # pictures you added on purpose: clean-up never touches them
BIG = 50 * 1024 * 1024
MAX = 1024 * 1024 * 1024
PICTURE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".avif", ".bmp", ".gif", ".tif", ".tiff", ".heic")
TEXT_FORMATS = (".txt", ".csv", ".tsv", ".md", ".json", ".log", ".xml", ".html", ".htm", ".ini", ".yaml", ".yml")
DOCUMENT_FORMATS = (".docx", ".xlsx", ".pptx", ".pdf")
TEXT_MAX = 400_000           # characters kept from one file's text

SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id          INTEGER PRIMARY KEY,
    ts          REAL    NOT NULL,     -- the day it goes on (its own time)
    added       REAL    NOT NULL,     -- when it was uploaded
    name        TEXT    NOT NULL,
    size        INTEGER NOT NULL,
    rel         TEXT    NOT NULL,     -- the encrypted copy, relative to the data folder
    text        TEXT    NOT NULL DEFAULT '',
    search_text TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_uploads_ts ON uploads(ts);
CREATE VIRTUAL TABLE IF NOT EXISTS uploads_fts
    USING fts5(search_text, content = 'uploads', content_rowid = 'id', tokenize = 'trigram');
CREATE TRIGGER IF NOT EXISTS changed_upload_add AFTER INSERT ON uploads BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
CREATE TRIGGER IF NOT EXISTS changed_upload_del AFTER DELETE ON uploads BEGIN
    INSERT OR REPLACE INTO meta (key, value) VALUES ('user_changed_at', (julianday('now') - 2440587.5) * 86400.0); END;
"""


def ensure(store) -> None:
    if getattr(store, "_uploads_ready", False):
        return
    store.conn.executescript(SCHEMA)
    if "src" not in [r[1] for r in store.conn.execute("PRAGMA table_info(uploads)")]:
        store.conn.execute("ALTER TABLE uploads ADD COLUMN src TEXT NOT NULL DEFAULT ''")   # 12-10: kept from this path
    store._uploads_ready = True


def is_picture(name: str) -> bool:
    return Path(name).suffix.lower() in PICTURE_EXT


def picture_ids(store) -> set[int]:
    """Uploaded pictures and screenshots kept in the screenshot library: clean-up keeps them as they are."""
    return {i for (i,) in store.conn.execute("SELECT id FROM captures WHERE app IN (?, ?)", MINE)} | kept_shots(store)


# ---- 12-10: the screenshot library: screenshots you chose to keep for good (Gallery: "Keep") ----
KEPT_SHOTS = "kept_shots"        # {capture id: when kept}


def _kept(store) -> dict[int, float]:
    import json
    try:
        raw = json.loads(store.get_meta(KEPT_SHOTS) or "{}")
    except ValueError:
        return {}
    return {int(k): float(v) for k, v in raw.items() if str(k).isdigit()}


def kept_shots(store) -> set[int]:
    return set(_kept(store))


def keep_shots(store, ids, on: bool = True) -> int:
    """Keep screenshots (on) or let them go back to normal (off). Returns how many changed."""
    import json
    k = _kept(store)
    n = 0
    for i in ids:
        i = int(i)
        if on and i not in k and store.conn.execute("SELECT 1 FROM captures WHERE id = ? AND image_path != ''", (i,)).fetchone():
            k[i] = time.time()
            n += 1
        elif not on and k.pop(i, None) is not None:
            n += 1
    store.set_meta(KEPT_SHOTS, json.dumps({str(a): b for a, b in k.items()}))
    return n


def taken_time(img) -> float | None:
    """A photo's "taken" time from its EXIF, if it has one."""
    try:
        exif = img.getexif()
        raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)       # DateTimeOriginal, DateTime
        return datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp() if raw else None
    except Exception:                                                # noqa: BLE001 (no usable EXIF)
        return None


def add_picture(store, data_dir: Path, raw: bytes, name: str, ts: float | None, ocr=None, fallback: float | None = None) -> dict:
    """A picture -> a screenshot of its own (JPEG, encrypted), its text read if OCR is here."""
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(raw))
    when = ts if ts else (taken_time(img) or fallback or time.time())      # set > taken > modified > now
    img = ImageOps.exif_transpose(img).convert("RGB")
    return add_image(store, data_dir, img, name, when, ocr)


def add_image(store, data_dir: Path, img, name: str, when: float, ocr=None, app: str = UPLOAD_APP) -> dict:
    """A picture already open -> a screenshot of its own. 12-15: also the ones you take (app SNIP_APP)."""
    from .capture import DHash
    img = img.convert("RGB")
    text = ""
    if ocr is not None:
        try:
            text = ocr.recognize(img)
        except Exception:  # noqa: BLE001 (stored without text)
            print("[upload] Text recognition failed. Image saved without search text.")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    day = datetime.fromtimestamp(when).strftime("%Y-%m-%d")
    stamp = datetime.fromtimestamp(when).strftime("%H%M%S")
    # A batch can include photos taken in the same second and imported in the
    # same millisecond. A shared filename would lose both on a single delete.
    from .retention import managed_media
    rel = f"shots/{day}/{'sn' if app == SNIP_APP else 'up'}_{stamp}_{secrets.token_hex(10)}.jpg.enc"
    path = managed_media(data_dir, rel)
    try:
        write_encrypted(store.key, path, buf.getvalue())
        cid = store.add(ts=when, image_path=rel, dhash=str(DHash.of(img)), app=app,
                        window_title=str(name)[:200], size=img.size, text=text)
    except Exception:
        path.unlink(missing_ok=True)
        path.with_name(path.name + ".tmp").unlink(missing_ok=True)
        raise
    return {"kind": "picture", "id": cid, "ts": when, "name": name}


def extract_text(name: str, raw: bytes, *, truncated=False) -> str:
    """The words in a file, where that's easy and safe: plain text, Office files (their XML),
    PDF (if pypdf is installed). Anything else: no text, it's still kept and found by name."""
    ext = Path(name).suffix.lower()
    try:
        if ext in TEXT_FORMATS:
            for enc in ("utf-8-sig", "gb18030", "latin-1"):
                try:
                    # A prefix can end mid-character. Let the decoder defer that
                    # suffix rather than falling back to the wrong encoding.
                    import codecs
                    text = codecs.getincrementaldecoder(enc)().decode(raw, final=not truncated)
                    break
                except UnicodeDecodeError:
                    continue
            if ext in (".html", ".htm", ".xml"):
                text = re.sub(r"<[^>]+>", " ", text)
            return text[:TEXT_MAX]
        if ext in (".docx", ".xlsx", ".pptx"):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                want = {".docx": r"word/(document|header\d*|footer\d*)\.xml$", ".xlsx": r"xl/sharedStrings\.xml$|xl/worksheets/sheet\d+\.xml$",
                        ".pptx": r"ppt/slides/slide\d+\.xml$"}[ext]
                parts = []
                for n in sorted(z.namelist()):
                    if re.search(want, n) and z.getinfo(n).file_size < 50_000_000:
                        xml = z.read(n).decode("utf-8", "ignore")
                        xml = re.sub(r"</(w:p|a:p|row)>", "\n", xml)
                        parts.append(re.sub(r"<[^>]+>", " ", xml))
                text = re.sub(r"[ \t]+", " ", "\n".join(parts))
                return re.sub(r"\n\s*\n+", "\n", text)[:TEXT_MAX]
        if ext == ".pdf":
            from pypdf import PdfReader                              # optional: pip install pypdf
            pages = PdfReader(io.BytesIO(raw)).pages
            return "\n".join((p.extract_text() or "") for p in pages[:300])[:TEXT_MAX]
    except Exception:  # noqa: BLE001 (kept without text)
        print("[upload] Text extraction failed. Keeping the original file.")
    return ""


def _store_file(store, data_dir: Path, raw: bytes, name: str, ts: float, added: float, text: str, src: str) -> int:
    """Finish encryption before taking the database write lock. A failed write or
    rename must never leave a visible row, text index entry or partial file."""
    with tempfile.TemporaryDirectory(prefix=".upload-", dir=data_dir) as tmp:
        staged = Path(tmp) / "copy"
        if len(raw) > BIG:
            # Seekable formats (Office, PDF) need their input for parsing.
            # Avoid also constructing a single equally large ciphertext object.
            view = memoryview(raw)
            with staged.open("xb") as out:
                encrypt_stream(store.key, out, (view[i:i + (1 << 20)] for i in range(0, len(raw), 1 << 20)))
        else:
            write_encrypted(store.key, staged, raw)
        return _commit_file(store, data_dir, staged, len(raw), name, ts, added, text, src)


def _commit_file(store, data_dir, staged, size, name, ts, added, text, src):
    from .retention import managed_media
    search_text = normalize(f"{name}\n{text}")
    moved = None
    try:
        with store.conn:
            cur = store.conn.execute(
                "INSERT INTO uploads (id, ts, added, name, size, rel, text, search_text, src) "
                f"VALUES ({next_id_sql('uploads')}, ?, ?, ?, ?, '', ?, ?, ?)",
                (ts, added, str(name)[:260], size, text, search_text, src))
            uid = cur.lastrowid
            rel = f"uploads/{uid}.enc"
            dst = managed_media(data_dir, rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            store.conn.execute("UPDATE uploads SET rel=? WHERE id=?", (rel, uid))
            store.conn.execute("INSERT INTO uploads_fts (rowid, search_text) VALUES (?, ?)", (uid, search_text))
            staged.replace(dst)
            moved = dst
    except Exception:
        if moved is not None:                      # COMMIT itself failed
            moved.unlink(missing_ok=True)
        raise
    return uid


def import_stream(store, data_dir: Path, stream, size: int, name: str, ts: float | None) -> dict:
    """Stream large opaque and plain-text attachments without plaintext temp files.
    Only a bounded prefix of a text attachment is needed for the search index.
    """
    if size <= 0 or size > MAX:
        raise ValueError("empty" if size <= 0 else "too_big")
    name = str(name)
    prefix = bytearray()
    budget = 4 * TEXT_MAX if Path(name).suffix.lower() in TEXT_FORMATS else 0

    def chunks():
        left = size
        while left:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk or len(chunk) > left:
                raise ValueError("incomplete_upload")
            left -= len(chunk)
            if len(prefix) < budget:
                prefix.extend(chunk[:budget - len(prefix)])
            yield chunk

    with tempfile.TemporaryDirectory(prefix=".upload-", dir=data_dir) as tmp:
        staged = Path(tmp) / "copy"
        with staged.open("xb") as out:
            encrypt_stream(store.key, out, chunks())
        text = extract_text(name, prefix, truncated=len(prefix) < size) if prefix else ""
        when = ts or time.time()
        with store.lock:
            ensure(store)
            uid = _commit_file(store, data_dir, staged, size, name, when, time.time(), text, "")
    return {"kind": "file", "id": uid, "ts": when, "name": name, "size": size, "text": bool(text)}


def add_file(store, data_dir: Path, raw: bytes, name: str, ts: float | None, src: str = "") -> dict:
    ensure(store)
    text = extract_text(name, raw)
    when = ts or time.time()
    uid = _store_file(store, data_dir, raw, name, when, time.time(), text, src)
    return {"kind": "file", "id": uid, "ts": when, "name": name, "size": len(raw), "text": bool(text)}


def row_json(r) -> dict:
    uid, ts, added, name, size, rel, text = r
    return {"id": uid, "ts": ts, "added": added, "name": name, "size": size, "has_text": bool(text)}


COLS = "id, ts, added, name, size, rel, text"


def day(store, a: float, b: float) -> list[dict]:
    ensure(store)
    return [row_json(r) for r in store.conn.execute(
        f"SELECT {COLS} FROM uploads WHERE ts >= ? AND ts < ? ORDER BY ts DESC", (a, b))]


def days(store) -> list[str]:
    ensure(store)
    return [d for (d,) in store.conn.execute("SELECT DISTINCT date(ts, 'unixepoch', 'localtime') FROM uploads")]


def search(store, q: str, limit: int = 10) -> list[dict]:
    """Uploaded files whose name or text has `q`, with a bit of the text around it."""
    ensure(store)
    nq = normalize(q).strip()
    if not nq:
        return []
    if len(nq) >= 3:
        rows = store.conn.execute(
            f"SELECT {COLS} FROM uploads WHERE id IN (SELECT rowid FROM uploads_fts WHERE uploads_fts MATCH ?)"
            " ORDER BY ts DESC LIMIT ?", ('"' + nq.replace('"', '""') + '"', limit)).fetchall()
    else:
        like = "%" + nq.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = store.conn.execute(f"SELECT {COLS} FROM uploads WHERE search_text LIKE ? ESCAPE '\\' ORDER BY ts DESC LIMIT ?",
                                  (like, limit)).fetchall()
    out = []
    for r in rows:
        x = row_json(r)
        text = r[6] or ""
        i = text.lower().find(q.strip().lower())
        x["snippet"] = (("…" if i > 40 else "") + text[max(0, i - 40):i + 120].replace("\n", " ")) if i >= 0 else text[:120].replace("\n", " ")
        out.append(x)
    return out


def read(store, data_dir: Path, uid: int) -> tuple[str, bytes] | None:
    ensure(store)
    r = store.conn.execute("SELECT name, rel FROM uploads WHERE id = ?", (uid,)).fetchone()
    if not r or not (Path(data_dir) / r[1]).exists():
        return None
    return r[0], decrypt_bytes(store.key, (Path(data_dir) / r[1]).read_bytes())


def delete(store, data_dir: Path, uid: int) -> bool:
    ensure(store)
    r = store.conn.execute("SELECT rel, search_text FROM uploads WHERE id = ?", (uid,)).fetchone()
    if not r:
        return False
    from .retention import managed_media
    path = managed_media(data_dir, r[0])
    with store.conn:
        store.retire_ids("uploads")
        store.conn.execute("INSERT INTO uploads_fts (uploads_fts, rowid, search_text) VALUES ('delete', ?, ?)", (uid, r[1]))
        store.conn.execute("DELETE FROM uploads WHERE id = ?", (uid,))
        store.prune_references()
    path.unlink(missing_ok=True)
    return True


def merge(src, src_dir: Path, dst, dst_dir: Path) -> int:
    """Two memories become one (merge.py): uploaded files come along, re-encrypted for the
    other memory's key. The same file (name, size, day) twice is added once."""
    from .delta import DAMAGED
    ensure(src)
    ensure(dst)
    have = {(n, s, round(t)) for n, s, t in dst.conn.execute("SELECT name, size, ts FROM uploads")}
    n = 0
    moved = []                                                # 12-16: for packs.carry
    for uid, ts, added, name, size, rel, text in src.conn.execute(f"SELECT {COLS} FROM uploads ORDER BY id").fetchall():
        if (name, size, round(ts)) in have or not (Path(src_dir) / rel).exists():
            continue
        try:
            raw = decrypt_bytes(src.key, (Path(src_dir) / rel).read_bytes())
        except DAMAGED as e:                                  # 12-24: like one that is gone
            print(f"[merge] a damaged file you added is left out: {type(e).__name__}")
            continue
        nid = _store_file(dst, dst_dir, raw, name, ts, added, text, "")
        moved.append((rel, f"uploads/{nid}.enc"))
        n += 1
    from .packs import carry                                  # already in Drive: not uploaded twice
    carry(src, dst, moved)
    return n


def listing(store, data_dir: Path) -> list[dict]:
    """Everything you uploaded, with how much room it takes (Settings > Storage > Manage)."""
    ensure(store)
    out = []
    srcs = dict(store.conn.execute("SELECT id, src FROM uploads"))
    for uid, ts, added, name, size, rel, text in store.conn.execute(f"SELECT {COLS} FROM uploads"):
        try:
            disk = (Path(data_dir) / rel).stat().st_size
        except OSError:
            disk = 0
        out.append({"kind": "file", "id": uid, "ts": ts, "added": added, "name": name, "size": size, "disk": disk, "src": srcs.get(uid, "")})
    kept = _kept(store)
    marks = ",".join("?" * len(kept))
    for cid, ts, rel, app, title, w, h in store.conn.execute(
            "SELECT id, ts, image_path, app, window_title, width, height FROM captures WHERE image_path != '' AND (app IN (?, ?)"
            + (f" OR id IN ({marks})" if kept else "") + ")", (*MINE, *kept)):
        try:
            disk = (Path(data_dir) / rel).stat().st_size if rel else 0
        except OSError:
            disk = 0
        origin = "upload" if app == UPLOAD_APP else "snip" if app == SNIP_APP else "kept"
        out.append({"kind": "picture", "id": cid, "ts": ts, "name": title or "", "app": app or "", "size": disk, "disk": disk, "w": w, "h": h,
                    "origin": origin, "added": kept.get(cid) or ts})
    return out


def kept_paths(store) -> dict[str, int]:
    """Files on this computer that have a copy here: lower-cased path -> upload id."""
    ensure(store)
    return {src.lower(): uid for uid, src in store.conn.execute("SELECT id, src FROM uploads WHERE src != ''")}


# ---- 12-10: pinned to the top of the file / screenshot library, in the order you dragged them ----
LIB_PINS = "lib_pins"            # {"file": [upload id, ...], "picture": [capture id, ...]}, top first


def lib_pins(store) -> dict[str, list[int]]:
    import json
    try:
        raw = json.loads(store.get_meta(LIB_PINS) or "{}")
    except ValueError:
        raw = {}
    return {k: [int(x) for x in raw.get(k, []) if str(x).lstrip("-").isdigit()] for k in ("file", "picture")}


def set_lib_pins(store, kind: str, ids) -> dict[str, list[int]]:
    import json
    if kind not in ("file", "picture"):
        raise ValueError("kind")
    pins = lib_pins(store)
    seen, out = set(), []
    for x in ids or []:
        x = int(x)
        if x not in seen:
            seen.add(x)
            out.append(x)
    pins[kind] = out[:500]
    store.set_meta(LIB_PINS, json.dumps(pins))
    return pins
