"""Local, session-only application icons for the diary. No window titles or paths."""
import base64
import sys
import threading


def source_icon(pid, app):
    """Resolve a locally observed PID and name, never a path supplied by the UI."""
    try:
        if sys.platform == "darwin":
            from .mac_clipboard import icon_png
        elif sys.platform == "win32":
            from .win_clip_icon import icon_png
        else:
            return ""
        png = icon_png(pid, app)
        return base64.b64encode(png).decode("ascii") if png else ""
    except Exception:
        return ""  # Icons are optional, even if a native module is unavailable.


def _running():
    if sys.platform == "win32":
        import psutil
        for proc in psutil.process_iter(["name"]):
            yield proc.info["name"] or "", proc.pid
    elif sys.platform == "darwin":
        import objc
        from AppKit import NSWorkspace
        with objc.autorelease_pool():
            for proc in NSWorkspace.sharedWorkspace().runningApplications():
                yield str(proc.localizedName() or ""), int(proc.processIdentifier())


class ActivityIcons:
    def __init__(self):
        self.seen = {}
        self.mu = threading.Lock()

    def observe(self, page):
        """Allow only app names already returned in an unlocked activity view."""
        rows = list(page.get("sessions", ())) + list(page.get("acts", ()))
        rows.extend(page.get("facts", {}).get("activities", ()))
        if "monday" in page:
            for day in page["days"]:
                for period in day.get("periods", ()):
                    rows.extend(period["parts"])
        with self.mu:
            for row in rows:
                app = row.get("app")
                if isinstance(app, str) and 0 < len(app) <= 256:
                    self.seen[app] = self.seen.pop(app, "")
                    if len(self.seen) > 512:
                        self.seen.pop(next(iter(self.seen)))
        return page

    def resolve(self, apps):
        if not isinstance(apps, list) or len(apps) > 64:
            return {}
        with self.mu:
            known = {a: self.seen[a] for a in apps if isinstance(a, str) and a in self.seen}
        missing = {a.casefold() for a, png in known.items() if not png}
        if missing:
            found = {}
            try:
                for name, pid in _running():
                    key = name.casefold()
                    if key in missing:
                        missing.remove(key)
                        found[key] = source_icon(pid, name)
                        if not missing:
                            break
            except Exception:
                pass  # Activity remains usable without process enumeration.
            with self.mu:
                for app in known:
                    png = found.get(app.casefold())
                    if png and app in self.seen:
                        known[app] = self.seen[app] = png
        return {app: png for app, png in known.items() if png}
