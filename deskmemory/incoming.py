"""Stage another device's encrypted account backup without changing the live memory."""
import hashlib
import threading
from pathlib import Path

from . import backup, cloud, drive, jobs, restore


class Incoming:
    def __init__(self, api):
        self.api = api
        self.folder = Path(api.data_dir) / "incoming"
        self.state = {}
        self.lock = threading.Lock()
        self.running = False
        self.generation = 0

    def context(self):
        api = self.api
        if not getattr(api, "_claimed", False) or api._settings().cloud_mode != "convenient":
            return None
        with api.store.lock:
            owner = api.store.get_meta(cloud.OWNER)
            base = api.store.get_meta(cloud.ACCT_SYNCED)
            dev, _ = cloud.device(api.store)
        if not owner or not base or owner.lower() != api._my_email().lower():
            return None
        return owner.lower(), base, dev

    @staticmethod
    def version(ctx, newest=None):
        fields = (*ctx, newest["id"], newest["name"]) if newest else ctx
        return hashlib.sha256(repr(fields).encode()).hexdigest()

    def clear(self):
        with self.lock:
            self.generation += 1
            self.state = {}
            for p in self.folder.glob("*.smbak"):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def start(self):
        if self.api._busy_with() or restore.is_ready(self.api.data_dir):
            return
        with self.lock:
            if self.running:
                return
            self.running = True
            generation = self.generation
        threading.Thread(target=self.check, args=(generation,), daemon=True, name="account-download").start()

    def check(self, generation):
        # A second desktop window can run in a separate process.
        import secrets
        tmp = self.folder / (secrets.token_hex(8) + ".part")
        try:
            ctx = self.context()
            if not ctx:
                return
            _, base, dev = ctx
            api = self.api
            token = cloud.drive_token(api.data_dir, api._settings())
            copies = cloud.account_backups(token)
            newest = copies[0] if copies else {}
            name = newest.get("name", "")
            props = newest.get("appProperties") or {}
            # The old snapshot may already have rolled out of Drive retention.
            if (not name.startswith(drive.PREFIX + "acct-") or not props.get("device")
                    or props["device"] == dev or name == base
                    or (not any(f["name"] == base for f in copies) and name <= base)):
                if generation == self.generation:
                    self.clear()
                return
            version = self.version(ctx, newest)
            dest = self.folder / (version + ".smbak")
            size = int(newest.get("size") or 0)
            if not size or generation != self.generation:
                return
            with api.store.lock:
                known = api.store.get_meta("incoming_version")
            if known == version and dest.exists() and dest.stat().st_size == size:
                self.state = {}
                return
            if api._busy_with() or restore.is_ready(api.data_dir):
                return
            self.state = {"phase": "download", "percent": 0}
            self.folder.mkdir(exist_ok=True)
            import time
            for part in self.folder.glob("*.part"):
                if part.stat().st_mtime < time.time() - 86400:
                    part.unlink(missing_ok=True)
            jobs.need_room(self.folder, 2 * size)

            def progress(done, total):
                if generation != self.generation or not api._claimed:
                    raise cloud.Stopped()
                self.state = {"phase": "download", "percent": min(99, done * 100 // size)}

            drive.download(token, newest["id"], tmp, progress=progress, total=size)
            if tmp.stat().st_size != size:
                raise ValueError("Incomplete account backup")
            if newest.get("md5Checksum"):
                with tmp.open("rb") as f:
                    digest = hashlib.md5(usedforsecurity=False)
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        digest.update(block)
                    if digest.hexdigest() != newest["md5Checksum"]:
                        raise ValueError("Incomplete account backup")
            backup._check_key(tmp, api.store.key)
            if ctx != self.context() or restore.is_ready(api.data_dir):
                return
            with self.lock:
                if generation != self.generation:
                    return
                tmp.replace(dest)
                for old in self.folder.glob("*.smbak"):
                    if old != dest:
                        old.unlink(missing_ok=True)
                with api.store.lock:
                    api.store.set_meta("incoming_base", self.version(ctx))
                    api.store.set_meta("incoming_version", version)
        except cloud.Stopped:
            pass
        except Exception:
            if generation == self.generation:
                self.state = {"phase": "error" if self.state.get("phase") == "download" else "offline"}
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            with self.lock:
                if self.state.get("phase") == "download":
                    self.state = {}
                self.running = False

    def status(self, dismiss=None):
        return {**self._notice(dismiss), "checking": self.running}

    def _notice(self, dismiss):
        api = self.api
        ctx = self.context()
        if not ctx or restore.is_ready(api.data_dir):
            return {}
        with api.store.lock:
            version = api.store.get_meta("incoming_version")
            if (version and api.store.get_meta("incoming_base") == self.version(ctx)
                    and (self.folder / (version + ".smbak")).is_file()):
                if dismiss == version:
                    api.store.set_meta("incoming_dismissed", version)
                if self.state.get("phase") != "download" and api.store.get_meta("incoming_dismissed") != version:
                    return {"phase": "ready", "version": version}
        return self.state if self.state.get("phase") != "offline" else {}

    def cached(self, newest, requested):
        ctx = self.context()
        if ctx and newest and newest.get("id") and newest.get("name"):
            version = self.version(ctx, newest)
            path = self.folder / (version + ".smbak")
            approved = not requested or (requested == version and self._notice(None).get("version") == requested)
            if approved and path.is_file() and path.stat().st_size == int(newest.get("size") or 0):
                return path
        if requested:
            raise cloud.CloudError("Cloud memory changed. Check for updates again.")
