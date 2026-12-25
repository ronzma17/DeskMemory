"""Merge one memory into another (12-09): "one account, one memory", even when the user used
DeskMemory on several computers before signing in, or switched accounts.

    merge(src_store, src_dir, dst_store, dst_dir) -> counts

Everything in `src` that `dst` doesn't have yet is copied into `dst`:
  screenshots + their text   (same moment and same picture fingerprint = the same screenshot)
  file activity, browsing history, downloads
  chats, to-dos (per day, by id / same wording), favorites, "not a to-do" list, pinned chats, projects
  day summaries that dst doesn't have
Pictures are decrypted with src's key and encrypted again with dst's key. Text is copied as it is
(it was already cleaned by safe mode when it was recorded). Nothing in src is changed, and running
it twice adds nothing the second time.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace as NS

from . import memories, outside, projects
from .crypto import decrypt_bytes, write_encrypted


def _copy_picture(src_dir: Path, src_key: bytes, rel: str, dst_dir: Path, dst_key: bytes) -> str:
    from . import delta
    if not rel:
        return ""
    src = Path(src_dir) / rel
    if not src.exists():
        return ""
    data = src.read_bytes()
    if src.suffix == ".enc":
        # A merge can rename or omit the anchor. Export the final pixels
        # under the destination key, independently of all source paths.
        try:
            data = delta.resolve(src_key, src, decrypt_bytes(src_key, data))
        except delta.DAMAGED as e:
            # 12-24: only its text comes along. One such file used to stop the whole merge, every
            # time, so cloud backup couldn't be turned on any more.
            print(f"[merge] a damaged screenshot comes along without its picture: {type(e).__name__}")
            return ""
        if rel.lower().endswith(".dmd.enc"):
            rel = rel[:-len(".dmd.enc")] + ".webp.enc"
    target, n = Path(dst_dir) / rel, 2
    while target.exists():                                   # the same name already used in dst
        target = target.with_name(f"m{n}-{Path(rel).name}")
        n += 1
    if not target.name.endswith(".enc"):
        target = target.with_name(target.name + ".enc")
    write_encrypted(dst_key, target, data)
    return str(target.relative_to(dst_dir)).replace("\\", "/")


def _said(turns: list) -> list:
    """A chat without what the AI noted down from it and about it: that comes a moment after the answer."""
    return [{k: v for k, v in t.items() if k not in ("mem", "recap", "window")} for t in turns]


def merge(src, src_dir: Path, dst, dst_dir: Path, progress=None) -> dict:
    from . import diary, talks
    from .files import FileEvent
    counts = {"screens": 0, "files": 0, "visits": 0, "downloads": 0, "chats": 0, "todos": 0, "favorites": 0}
    dst.redact_enabled = False                               # already cleaned when recorded
    ids: dict[int, int] = {}                                 # src capture id -> dst capture id
    have = {(round(ts, 3), h): i for i, ts, h in dst.conn.execute("SELECT id, ts, dhash FROM captures")}
    rows = src.conn.execute("SELECT id, ts, image_path, dhash, app, window_title, width, height, ocr_ms"
                            " FROM captures ORDER BY ts").fetchall()
    # 12-11: one commit per 200 screenshots, not per screenshot (thousands of forced disk writes
    # took minutes on Windows). dst is a folder being prepared: a crash half-way throws it away.
    moved: list[tuple[str, str]] = []                        # 12-16: pictures copied: old name -> new name
    try:
        for k, (cid, ts, rel, dh, app, title, w, h, ocr) in enumerate(rows):
            hit = have.get((round(ts, 3), dh))
            if hit:
                ids[cid] = hit
                if rel and (src_dir / rel).is_file():
                    existing = dst.conn.execute("SELECT image_path FROM captures WHERE id=?", (hit,)).fetchone()[0]
                    if not existing or not (dst_dir / existing).is_file():
                        restored = _copy_picture(src_dir, src.key, rel, dst_dir, dst.key)
                        if restored:
                            dst.conn.execute("UPDATE captures SET image_path=? WHERE id=?", (restored, hit))
                            moved.append((rel, restored))
                continue
            new_rel = _copy_picture(src_dir, src.key, rel, dst_dir, dst.key)
            if new_rel:
                moved.append((rel, new_rel))
            ids[cid] = dst.add_copied(ts=ts, image_path=new_rel, dhash=dh, app=app or "", window_title=title or "",
                                      size=(w or 0, h or 0), lines=src.capture_text(cid).split("\n"), ocr_ms=ocr)
            counts["screens"] += 1
            if k % 200 == 199:
                dst.conn.commit()
                dst.pack_links()
            if progress and k % 200 == 0:
                progress(k, len(rows))
        dst.conn.commit()
        dst.pack_links()
    except BaseException:
        dst.conn.rollback()
        raise
    from .packs import carry                                 # already in Drive: not uploaded twice
    carry(src, dst, moved)
    from .retention import SHRUNK
    dst.set_meta(SHRUNK, "")                                 # kept screenshots from the other one may be full-size
    # file activity
    seen = set(dst.conn.execute("SELECT ts, kind, path FROM file_events"))
    ev = [FileEvent(ts, kind, path, src_path, bool(is_dir), size, mtime)
          for ts, kind, path, src_path, is_dir, size, mtime in src.conn.execute(
              "SELECT ts, kind, path, src_path, is_dir, size, mtime FROM file_events ORDER BY ts")
          if (ts, kind, path) not in seen]
    if ev:
        counts["files"] = dst.add_file_events(ev)
    # browsing history and downloads
    seen = set(dst.conn.execute("SELECT ts, url FROM web_visits"))
    visits = [NS(ts=ts, browser=b, url=u, title=t, domain=d, duration=du)
              for ts, b, u, t, d, du in src.conn.execute(
                  "SELECT ts, browser, url, title, domain, duration FROM web_visits ORDER BY ts")
              if (ts, u) not in seen]
    if visits:
        counts["visits"] = dst.add_web_visits(visits)
    seen = set(dst.conn.execute("SELECT ts, target_path FROM web_downloads"))
    dls = [NS(ts=ts, browser=b, target_path=p, url=u, page_url=pu, size=sz)
           for ts, b, p, u, pu, sz in src.conn.execute(
               "SELECT ts, browser, target_path, url, page_url, size FROM web_downloads ORDER BY ts")
           if (ts, p) not in seen]
    if dls:
        counts["downloads"] = dst.add_web_downloads(dls)
    # chats
    have_chats = {i for (i,) in dst.conn.execute("SELECT id FROM chats")}
    with dst.conn:
        for row in src.conn.execute("SELECT id, title, created, updated, turns FROM chats"):
            if row[0] in have_chats:
                import hashlib
                remote = json.loads(dst.conn.execute("SELECT turns FROM chats WHERE id=?", (row[0],)).fetchone()[0])
                local = json.loads(row[4])
                if _said(local) == _said(remote[:len(local)]):
                    continue
                if _said(remote) == _said(local[:len(remote)]):
                    dst.conn.execute("UPDATE chats SET updated=?, turns=? WHERE id=?", (row[3], row[4], row[0]))
                    continue
                # Independently extended histories. Stable id makes retries idempotent.
                fork = hashlib.sha256(json.dumps([row[0], _said(local)], sort_keys=True).encode()).hexdigest()[:32]
                row = (fork, *row[1:])
            if row[0] not in have_chats:
                dst.conn.execute("INSERT INTO chats (id, title, created, updated, turns) VALUES (?, ?, ?, ?, ?)", row)
                counts["chats"] += 1
    # to-dos (per day), day summaries, favorites, lists
    meta = dict(src.conn.execute("SELECT key, value FROM meta"))
    for key, value in meta.items():
        if key.startswith(diary.LOOPS):
            mine = json.loads(dst.get_meta(key) or "[]")
            theirs = json.loads(value or "[]")
            for o in theirs:                      # its screenshot has a new number here
                for x in (o, o.get("evidence")):
                    if isinstance(x, dict) and x.get("screen_id"):
                        x["screen_id"] = ids.get(x["screen_id"])
            add = [o for o in theirs if not any(o.get("id") == m.get("id") or diary._norm(o.get("text", "")) == diary._norm(m.get("text", ""))
                                                for m in mine)]
            if add:
                dst.set_meta(key, json.dumps(mine + add, ensure_ascii=False))
                counts["todos"] += len(add)
        elif key.startswith("diary:") and dst.get_meta(key) is None:
            dst.set_meta(key, value)
        elif key.startswith("ui:") and value not in (None, ""):
            dst.set_meta(key, value)          # 12-11: the page's choices made on this computer win
    talks.merge(dst, src, ids)
    judged = [x for x in diary._found_log(src, time.time()) if not diary._judged(diary._found_log(dst, time.time()), x["key"], x["q"], x.get("kind", ""))]
    if judged:
        dst.set_meta(diary.FOUND, json.dumps(judged + diary._found_log(dst, time.time()), ensure_ascii=False))
    from . import favs, uploads
    # Capture ids change on a merge. Keep the local library selection on the
    # matching copies so retention and the next cloud backup still protect it.
    kept = uploads.kept_shots(src)
    if kept:
        uploads.keep_shots(dst, [ids[i] for i in kept if i in ids])
    theirs = favs.load(src)
    if theirs:
        mine = favs.load(dst)
        for cid, v in theirs.items():
            new = ids.get(cid)
            if new and new not in mine:
                mine[new] = v
                counts["favorites"] += 1
        favs.save(dst, mine)
    from . import notes as notes_mod                       # 12-10: notes (a screenshot's: its new id)
    try:
        their_notes = json.loads(meta.get(notes_mod.KEY) or "{}")
    except ValueError:
        their_notes = {}
    if their_notes:
        mine_n = notes_mod.load(dst)
        for k, v in their_notes.items():
            if v.get("kind") == "shot":
                new = ids.get(v.get("id"))
                if not new:
                    continue
                k, v = f"shot:{new}", {**v, "id": new}
            mine_n.setdefault(k, v)
        notes_mod.save(dst, mine_n)
    their_items = json.loads(meta.get(favs.ITEMS) or "{}")          # 12-10: starred stretches and files
    if their_items:
        mine_i = favs.load_items(dst)
        favs.save_items(dst, {**their_items, **mine_i})
    theirs_l = json.loads(meta.get(diary.LISTS) or "[]")          # 12-10: to-do lists
    if theirs_l:
        mine_l = json.loads(dst.get_meta(diary.LISTS) or "[]")
        have = {x.get("id") for x in mine_l}
        dst.set_meta(diary.LISTS, json.dumps(mine_l + [x for x in theirs_l if x.get("id") not in have], ensure_ascii=False))
    for key in (diary.DISMISSED, "pinned_chats"):
        a = json.loads(dst.get_meta(key) or "[]")
        b = json.loads(meta.get(key) or "[]")
        if b:
            dst.set_meta(key, json.dumps(a + [x for x in b if x not in a], ensure_ascii=False))
    memories.merge(dst, src)
    outside.merge(dst, src)
    projects.merge(dst, src)
    dst.redact_enabled = True
    from .uploads import merge as merge_uploads
    counts["uploads"] = merge_uploads(src, src_dir, dst, dst_dir)        # 12-10
    return counts
