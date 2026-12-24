"""Private, device-local checkpoints for explicitly paused AI requests.

The chat contains only the public status and a random local handle. Detailed
tool output, supplied material and opaque relay tickets stay outside database
snapshots, Drive backups and phone sync. Never store a sign-in token here.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag

from .crypto import decrypt_bytes, subkey, write_encrypted

TTL = 35 * 86400


def session(url: str, token: str | None) -> str:
    if not token or not url:
        return ""
    return hashlib.sha256(f"{url.rstrip('/')}\0{token}".encode()).hexdigest()


def available(account: dict) -> int | None:
    # points_limit already includes unspent tutorial rewards.
    values = [account.get(k) for k in ("points_limit", "points_used", "credits")]
    if (not account.get("signed_in") or not account.get("user") or account.get("error")
            or account.get("preview") or any(type(v) is not int or v < 0 for v in values)):
        return None
    limit, used, pack = values
    if account.get("ai") is False:
        return 0
    return max(0, limit - used) + pack


class PausedAsks:
    """Use with the local Store lock. File names contain random handles only."""

    def __init__(self, folder: Path):
        self.folder = Path(folder) / "paused-ai"
        self.running = set()
        self.generation = 0
        self.prune()

    def prune(self, *, all_items=False):
        if all_items:
            self.generation += 1
        for path in self.folder.glob("*.enc*"):
            if re.fullmatch(r"[a-f0-9]{32}\.enc(?:\.tmp)?", path.name):
                try:
                    if all_items or time.time() - path.stat().st_mtime >= TTL:
                        path.unlink(missing_ok=True)
                except FileNotFoundError:
                    pass

    def save(self, key, uid, state):
        self.prune()
        self.folder.mkdir(parents=True, exist_ok=True)
        data = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode()
        write_encrypted(subkey(key, "ask-checkpoint"), self.folder / (uid + ".enc"), data)

    def discard(self, uid):
        if isinstance(uid, str) and re.fullmatch(r"[a-f0-9]{32}", uid):
            (self.folder / (uid + ".enc")).unlink(missing_ok=True)

    def forget_app(self, key, conn):
        """Drop those that hold something from an app the user has disconnected (connect.py)."""
        self.generation += 1                       # one that is about to be saved, too
        for path in self.folder.glob("*.enc"):
            try:
                state = json.loads(decrypt_bytes(subkey(key, "ask-checkpoint"), path.read_bytes()))
                apps = ((state["checkpoint"] or {}).get("answer") or {}).get("apps") or []
            except (OSError, KeyError, TypeError, InvalidTag, ValueError):
                continue
            if any(x["c"] == conn for x in apps):
                path.unlink(missing_ok=True)

    def load(self, key, uid, owner, chat):
        if not owner or not isinstance(uid, str) or not re.fullmatch(r"[a-f0-9]{32}", uid):
            return None
        try:
            data = (self.folder / (uid + ".enc")).read_bytes()
            state = json.loads(decrypt_bytes(subkey(key, "ask-checkpoint"), data))
            if state["owner"] != owner or state["chat"] != chat or state["pause"]["resume_id"] != uid:
                return None
            if state["pause"]["expires_at"] <= time.time():
                self.discard(uid)
                return None
            return state
        except (OSError, KeyError, TypeError, InvalidTag, ValueError):
            return None
