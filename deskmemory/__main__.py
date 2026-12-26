"""Command line entry point.

    python -m deskmemory record [--minutes 30] [--interval 5]
    python -m deskmemory search CMAU1234567
    python -m deskmemory show 42
    python -m deskmemory stats
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from datetime import datetime

from .config import DEFAULT_RELAY, Config
from .store import Store


def ask_the_system_about_certificates() -> None:
    """Whether a server is who it says it is: let Windows or macOS decide, like a browser does. Python alone knows
    only the root certificates that Windows has fetched before, and on a Mac without Homebrew none at all."""
    try:
        import truststore
    except ImportError:
        if getattr(sys, "frozen", False):                      # it's missing from the package: don't ship that
            raise
        return                                                 # from the source, before pip install -r requirements.txt
    truststore.inject_into_ssl()


def main(argv: list[str] | None = None) -> int:
    ask_the_system_about_certificates()
    parser = argparse.ArgumentParser(prog="deskmemory")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_rec = sub.add_parser("record", help="start capturing the screen")
    p_rec.add_argument("--interval", type=float, help="seconds between screenshots")
    p_rec.add_argument("--monitor", type=int, help="-1 = the screen you are working on (default), 1 = primary, 2 = second, 0 = all")
    p_rec.add_argument("--minutes", type=float, help="stop after N minutes")

    p_search = sub.add_parser("search", help="full-text search")
    p_search.add_argument("query", nargs="+")
    p_search.add_argument("-n", "--limit", type=int, default=20)

    p_show = sub.add_parser("show", help="open the screenshot for a result id")
    p_show.add_argument("id", type=int)

    p_where = sub.add_parser("where", help="where did a file go? (search file names)")
    p_where.add_argument("query", nargs="+")
    p_where.add_argument("-n", "--limit", type=int, default=10)

    sub.add_parser("snapshot", help="re-scan watched folders for existing files")

    p_web = sub.add_parser("web", help="search browser history (titles, sites, paths)")
    p_web.add_argument("query", nargs="+")
    p_web.add_argument("-n", "--limit", type=int, default=15)

    sub.add_parser("import-browser", help="import Chrome/Edge history now")

    p_forget = sub.add_parser("forget", help="permanently delete what was recorded")
    g = p_forget.add_mutually_exclusive_group(required=True)
    g.add_argument("--app", help="every screenshot taken while this program was in front")
    g.add_argument("--domain", help="browser history for this site and its sub-domains")
    g.add_argument("--own", action="store_true",
                   help="screens of DeskMemory itself (its window, terminals running it)")
    p_forget.add_argument("--yes", action="store_true", help="don't ask for confirmation")

    sub.add_parser("settings", help="show (and open) the settings file")

    sub.add_parser("windows", help="list the windows on screen now, with their .exe names")

    p_ex = sub.add_parser("exclude", help="never record an app / title word / site / folder")
    p_ex.add_argument("kind", nargs="?", choices=["app", "title", "site", "folder"])
    p_ex.add_argument("value", nargs="?")
    p_ex.add_argument("--remove", action="store_true", help="take it off the list again")
    p_ex.add_argument("--yes", action="store_true", help="also delete past records, no question")

    p_fo = sub.add_parser("folders", help="which folders to watch for file activity")
    p_fo.add_argument("action", nargs="?", choices=["add", "remove", "reset"])
    p_fo.add_argument("path", nargs="?")

    p_safe = sub.add_parser("safe", help="safe mode on/off (hide private windows, cards, keys, codes)")
    p_safe.add_argument("state", nargs="?", choices=["on", "off"])

    p_clean = sub.add_parser("cleanup", help="apply the keep-for-N-days rules now (shows a preview)")
    p_clean.add_argument("--yes", action="store_true", help="don't ask")

    p_keep = sub.add_parser("keep", help="how long to keep screenshots / key screenshots / text")
    p_keep.add_argument("what", nargs="?", choices=["screenshots", "keyframes", "text", "width"])
    p_keep.add_argument("days", nargs="?", type=int,
                        help="number of days, 0 = forever")

    p_rec2 = sub.add_parser("recovery", help="set up / check the recovery code (needed to restore on a new PC)")
    p_rec2.add_argument("--check", action="store_true", help="test a code you saved")
    p_rec2.add_argument("--new", action="store_true", help="make a new code (the old one stops working)")

    p_exp = sub.add_parser("export", help="everything into one encrypted backup file")
    p_exp.add_argument("path", nargs="?", help="where to write it (default: Documents)")

    p_auto = sub.add_parser("autobackup", help="automatic backups: show / set FOLDER / off / now")
    p_auto.add_argument("action", nargs="?", choices=["set", "off", "now"])
    p_auto.add_argument("folder", nargs="?")
    p_auto.add_argument("--every", type=int, help="days between backups (default 7)")
    p_auto.add_argument("--keep", type=int, help="how many to keep (default 3)")

    p_imp = sub.add_parser("import", help="restore a backup file on this PC (needs the recovery code)")
    p_imp.add_argument("path")

    p_ai = sub.add_parser("ai", help="set up questions to an AI: setup / on / off / model NAME")
    p_ai.add_argument("action", nargs="?", choices=["setup", "on", "off", "model", "login", "relay", "direct", "usage"])
    p_ai.add_argument("name", nargs="?")

    p_ask = sub.add_parser("ask", help='ask a question, e.g. ask "which booking was the big cargo?"')
    p_ask.add_argument("question", nargs="+")

    sub.add_parser("days", help="which days were recorded, from when to when")

    p_login = sub.add_parser("login", help="sign in with Google to the DeskMemory server")
    p_login.add_argument("url", nargs="?", default=DEFAULT_RELAY)

    p_cloud = sub.add_parser("cloud", help="convenient mode: on / off / now (Drive backup every 30 minutes)")
    p_cloud.add_argument("action", nargs="?", choices=["on", "off", "now"])

    p_restore = sub.add_parser("restore", help="NEW PC: sign in and get all your data back")
    p_restore.add_argument("url")

    p_ui = sub.add_parser("ui", help="search and browse in your web browser (local only)")
    p_ui.add_argument("--no-browser", action="store_true", help="just print the link")

    p_tray = sub.add_parser("tray", help="run in the background with a tray icon (pause, safe mode, quit)")
    tray_mode = p_tray.add_mutually_exclusive_group()
    tray_mode.add_argument("--beta", action="store_true", help="source checkout only: isolated native tray using Stripe test mode")
    tray_mode.add_argument("--login", action="store_true", help="started by Windows at login: quiet, no window")
    sub.add_parser("app", help="open the DeskMemory window (without the tray)")
    sub.add_parser("shortcut", help="put the DeskMemory icon (the brain) on the Desktop again")
    sub.add_parser("window", help="(used by the tray) the window for a running page server")

    p_stats = sub.add_parser("stats", help="how much has been recorded")
    p_stats.add_argument("--storage-preview", action="store_true",
                         help="compare key picture selection on up to 14 days without applying cleanup")
    p_game = sub.add_parser("game", help="(testing) which easter-egg game the brain plays")
    p_game.add_argument("which", choices=["basket", "soccer", "bowl", "darts", "archery", "paper", "auto"],
                        help="auto = a different one each day (normal)")

    sub.add_parser("snip", help="take one screenshot, like the Alt+` shortcut (Windows)")
    p_prev = sub.add_parser("preview", help="(testing) see the pages as another plan / state would")
    p_prev.add_argument("state", choices=["free", "gift", "welcome", "pro", "pro86", "out", "credits", "cancel", "max",
                                          "guest", "whatsnew", "update", "store", "off"],
                        help="off = back to your real account")

    args = parser.parse_args(argv)
    # Enter the sandbox before migration, pending restores or any normal profile access.
    if args.cmd == "tray" and args.beta:
        if getattr(sys, "frozen", False):
            parser.error("--beta requires the source checkout")
        from importlib import import_module
        return import_module("tools.beta_desktop").run_beta_tray()

    # Window helpers must never sweep a backup or apply a pending restore.
    if args.cmd == "window":
        from .appwindow import URL_ENV, run_window
        url = os.environ.get(URL_ENV, "")
        if not url.startswith("http://127.0.0.1:"):
            print("Start DeskMemory from the tray icon, or use: python -m deskmemory app")
            return 2
        return run_window(url, Config().data_dir)

    from .instance import data_access
    if args.cmd == "snip":
        from .privacy import load_settings
        from .snip import run_once
        cfg = Config()
        with data_access(cfg.data_dir):
            return run_once(cfg, load_settings(cfg.data_dir).ui_lang)
    from .restore import apply_pending, wait_for_previous
    wait_for_previous()                        # restarted by "Restart now": wait before touching any data
    from .config import migrate_old_name
    moved = migrate_old_name()                 # ScreenMemory -> DeskMemory (12-04), once
    if moved:
        print(moved)
    cfg = Config()
    swapped = apply_pending(cfg.data_dir)      # 12-09: a restore prepared in Settings, before anything opens the database
    if swapped:
        print(swapped)
        cfg = Config()                         # 12-25: the Store version's restore can move the memory
    # Hold through shutdown, including idle time before the recorder starts.
    # A second launch may still enter here and ring the running tray's doorbell.
    with data_access(cfg.data_dir):
        return _run(cfg, args)


def _run(cfg: Config, args: argparse.Namespace) -> int:
    try:                                       # 12-10: what a killed backup / restore / merge left behind
        from .cloud import sweep
        gone = sweep(cfg.data_dir)
        if gone:
            print(f"[cloud] cleaned up after an unfinished backup or restore: {', '.join(gone)}")
    except Exception as e:                     # never stops the app from starting
        print(f"[cloud] clean-up skipped: {e}")
    try:
        from .privacy import look_after
        look_after(cfg.data_dir)               # 12-25: the settings have a copy, in case the file gets damaged
    except Exception as e:
        print(f"[settings] no copy this time: {type(e).__name__}")

    if args.cmd == "login":
        return 0 if google_login(cfg, args.url) else 1
    if args.cmd == "restore":
        return restore_cmd(cfg, args.url)   # must not create a database first

    if args.cmd == "ai":
        return ai_cmd(cfg, args)

    if args.cmd == "ui":
        from .web import run_ui
        return run_ui(cfg, open_browser=not args.no_browser)

    if args.cmd == "shortcut":
        from .appwindow import desktop_shortcut
        link = desktop_shortcut(cfg.data_dir, force=True)
        print(f"Made {link}" if link else "Could not make the shortcut (Windows only).")
        return 0 if link else 1
    if args.cmd == "app":
        from .appwindow import run_app
        return run_app(cfg)
    if args.cmd == "tray":
        from .tray import run_tray  # Windows-only packages
        return run_tray(cfg, login=args.login)
    if args.cmd in ("recovery", "export", "import", "autobackup"):
        return backup_cmd(cfg, args)  # these must NOT open (and so create) the database first

    if args.cmd == "record":
        from .display import make_dpi_aware
        make_dpi_aware()
        from .recorder import record  # imported here: needs Windows-only packages
        if args.interval:
            cfg.interval_sec = args.interval
            cfg.interval_fixed = True
        if args.monitor is not None:
            cfg.monitor = args.monitor
        from .instance import AlreadyRunning
        try:
            record(cfg, minutes=args.minutes)
        except AlreadyRunning as e:
            print(e)
            return 1
        return 0

    store = Store(cfg.db_path)
    if store.has_legacy_table():
        print("Note: this database still uses the old format. "
              "Run `python tools/migrate_v2.py` once (stop `record` first).\n")
    try:
        if args.cmd == "search":
            query = " ".join(args.query)
            t0 = time.perf_counter()
            hits = store.search(query, args.limit)
            ms = (time.perf_counter() - t0) * 1000
            for h in hits:
                start = datetime.fromtimestamp(h.ts)
                when = f"{start:%m-%d %H:%M}"
                if h.frames > 1:  # one sighting spread over several screenshots
                    end = datetime.fromtimestamp(h.last_ts)
                    if f"{end:%H:%M}" != f"{start:%H:%M}":  # skip "16:15-16:15"
                        when += f"-{end:%H:%M}"
                    when += f" ({h.frames} shots)"
                print(f"#{h.id:<6} {when}  {h.app}  {h.window_title[:40]}")
                print(f"         {h.snippet.replace(chr(10), ' ')}")
            print(f"\n{len(hits)} sighting(s) in {ms:.1f} ms")
            web = store.search_web(query, limit=5)
            if web:
                print("\nAlso in browser history:")
                print_web(web)
        elif args.cmd == "where":
            print_where(store, " ".join(args.query), args.limit)
        elif args.cmd == "snapshot":
            from .files import snapshot
            from .privacy import load_settings
            settings = load_settings(cfg.data_dir)
            roots = watched_folders(cfg, settings)
            t0 = time.perf_counter()
            n = store.add_file_events(snapshot(roots, settings.exclude_folders, settings.exclude_file_words))
            store.set_meta("snapshot_done", str(time.time()))
            print(f"Indexed {n} files in {time.perf_counter() - t0:.1f} s from:")
            for r in roots:
                print(f"  {r}")
        elif args.cmd == "web":
            t0 = time.perf_counter()
            hits = store.search_web(" ".join(args.query), args.limit)
            print_web(hits)
            print(f"\n{len(hits)} page(s) in {(time.perf_counter() - t0) * 1000:.1f} ms")
        elif args.cmd == "import-browser":
            from .browser import find_profiles, import_all
            for b, p, h in find_profiles():
                print(f"  {b}/{p}: {h}")
            t0 = time.perf_counter()
            from .privacy import load_settings
            settings = load_settings(cfg.data_dir)
            store.redact_enabled = settings.safe_mode
            v, d = import_all(store, settings=settings)
            print(f"Imported {v} visits and {d} downloads in {time.perf_counter() - t0:.1f} s")
            excluded = store.delete_web_by_domains(settings.exclude_domains)
            if excluded:
                print(f"Removed {excluded} visits/downloads from excluded sites")
            # Clean up rows saved by older versions of this code.
            removed = store.delete_noise_web_visits()
            if removed:
                print(f"Removed {removed} login-redirect pages")
            fixed = store.clean_web_downloads()
            if fixed:
                print(f"Cleaned {fixed} download records (file contents in data: URLs, drive letters)")
            if removed or fixed or excluded:
                # Deleted/overwritten data stays in free pages of the file until VACUUM.
                store.compact()
                print("Compacted the database (old data physically removed)")
        elif args.cmd == "windows":
            from .capture import new_mss
            from .privacy import load_settings, skip_reason
            from .window import active_window, visible_windows
            settings = load_settings(cfg.data_dir)
            new_mss().close()  # sets "DPI aware" like `record` does, so positions are real pixels
            front = active_window()
            windows = visible_windows()
            print(f"In front now: {front[0]}  |  {front[1][:60]}\n")
            print(f"{'program (.exe)':<26} {'position (left,top,right,bottom)':<28} title")
            seen = set()
            for app, title, rect, hwnd in windows:  # top-most first
                if not title:
                    continue  # nameless helper windows
                reason = skip_reason(app, title, settings)
                mark = f"   <- {reason}" if reason else ""
                print(f"{app:<26} {str(rect):<28} {title[:45]}{mark}")
                seen.add(app)
            print(f"\n{len(seen)} programs. Exclude one: python -m deskmemory exclude app <name>")
        elif args.cmd == "exclude":
            return exclude_cmd(store, cfg, args)
        elif args.cmd == "folders":
            return folders_cmd(cfg, args)
        elif args.cmd == "safe":
            return safe_cmd(cfg, args)
        elif args.cmd == "days":
            return days_cmd(store)
        elif args.cmd == "keep":
            return keep_cmd(cfg, args, store)
        elif args.cmd == "cloud":
            return cloud_cmd(cfg, store, args.action)
        elif args.cmd == "ask":
            return ask_cmd(cfg, store, " ".join(args.question))
        elif args.cmd == "cleanup":
            return cleanup_cmd(cfg, store, args)
        elif args.cmd == "forget":
            return forget(store, cfg, args)
        elif args.cmd == "settings":
            from .privacy import load_settings
            load_settings(cfg.data_dir)  # creates the file with defaults if missing
            path = cfg.data_dir / "settings.json"
            print(path)
            print(path.read_text(encoding="utf-8"))
            if sys.platform in ("win32", "darwin"):    # 12-14: TextEdit on the Mac
                from .osopen import open_path
                open_path(path)  # opens in Notepad (or your default .json editor)
        elif args.cmd == "show":
            row = store.get(args.id)
            if not row:
                print("No such id.")
                return 1
            return show_cmd(cfg, store, args.id, row[1])
        elif args.cmd == "preview":
            from .web import PREVIEW_HELP
            if args.state == "whatsnew":            # "just updated" card: pretend you last saw 0.1.0
                store.set_meta("ui:seen", "0.1.0")
            elif args.state == "update":            # a newer version on GitHub: forget the "told" mark
                store.set_meta("ui:upd_toast", "")
            store.set_meta("dev:preview", "" if args.state in ("off", "whatsnew") else args.state)
            print(PREVIEW_HELP.get(args.state, args.state))
            print("Reopen the DeskMemory window (or press F5 in it) to see it.")
        elif args.cmd == "game":
            store.set_meta("ui:game", "" if args.which == "auto" else args.which)
            store.set_meta("ui:luck", "")          # and take today's stamp off, to win it again
            print(f"Easter-egg game: {args.which}. Reopen the DeskMemory window to play it.")
        elif args.cmd == "stats":
            s = store.stats()
            size_mb = cfg.db_path.stat().st_size / 1e6 if cfg.db_path.exists() else 0
            shots_mb = _screenshot_bytes(cfg.shots_dir) / 1e6
            print(f"Captures:     {s['captures']}")
            if s["first_ts"]:
                print(f"From:         {datetime.fromtimestamp(s['first_ts'])}")
                print(f"To:           {datetime.fromtimestamp(s['last_ts'])}")
                if s["avg_ocr_ms"] is not None:
                    print(f"Avg OCR time: {s['avg_ocr_ms']:.0f} ms")
            print(f"Unique lines: {s['unique_lines']} ({s['unique_chars'] / 1e6:.2f} M chars), "
                  f"{store.links.count()} line-to-screenshot links")
            (n_files,) = store.conn.execute("SELECT COUNT(*) FROM file_events").fetchone()
            print(f"File events:  {n_files}")
            (n_web,) = store.conn.execute("SELECT COUNT(*) FROM web_visits").fetchone()
            print(f"Web visits:   {n_web}")
            print(f"Database:     {size_mb:.1f} MB")
            full, key, gone, preview = store.conn.execute(
                "SELECT SUM(image_path != '' AND image_path NOT LIKE '%.thumb.%' AND image_path NOT LIKE '%.preview.%'),"
                " SUM(image_path LIKE '%.thumb.%' AND image_path NOT LIKE '%.preview.%'), SUM(image_path = ''),"
                " SUM(image_path LIKE '%.preview.%') FROM captures").fetchone()
            print(f"Screenshots:  {shots_mb:.1f} MB  ({full or 0} full, {key or 0} key,"
                  f" {gone or 0} text only" + (f", {preview} preview only" if preview else "") + ")")
            from .storage_metrics import read
            daily = read(store)
            if daily:
                print("Smart storage (last 14 calendar days, MB, sampled RSS and P95 upper bound)")
                print("DMR stores selected regions losslessly. Budget-only includes records kept as text "
                      "to reserve space for later (Paced).")
                print("Delta and Reused are native images. Preview stores only a reduced image.")
                print("Date        Frames  WebP AVIF JPEG  DMR  Text-only Budget-only Paced"
                      " Delta Reused Preview   Images   DB+WAL  RSS   P95 ms")
                for d in daily:
                    print(f"{d['day']} {d['frames']:7} {d['webp']:5} {d['avif']:4} {d['jpeg']:4} {d.get('dmr', 0):4} "
                          f"{d['ocr_only']:10} {d['budget_only']:11} {d.get('paced_only', 0):5} "
                          f"{d.get('delta', 0):5} {d.get('duplicate', 0):6} {d.get('preview', 0):7} "
                          f"{d['image_bytes']/1e6:8.2f} "
                          f"{d['db_bytes']/1e6:8.2f} {d['peak_rss']/1e6:4.0f} {d['p95_ms']:8}")
            if getattr(args, "storage_preview", False):
                from .privacy import load_settings
                from .retention import preview_recent
                print("Selection preview for available full pictures only. No cleanup applied.")
                print("Date          Full   Legacy   Smart   Full MB   Smart MB")
                for d in preview_recent(store, cfg.data_dir, load_settings(cfg.data_dir)):
                    print(f"{d['day']} {d['candidates']:7} {d['old']:8} {d['smart']:7} "
                          f"{d['before']/1e6:9.2f} {d['after']/1e6:10.2f}")
    finally:
        store.close()
    return 0


def print_web(hits) -> None:
    for w in hits:
        first, last = datetime.fromtimestamp(w.first_ts), datetime.fromtimestamp(w.last_ts)
        when = f"{last:%m-%d %H:%M}"
        if w.visits > 1:
            when += f"  ({w.visits} visits since {first:%m-%d})"
        print(f"  {when}  {w.domain}  {w.title[:60]}")
        print(f"         {w.url[:110]}")


def watched_folders(cfg: Config, settings) -> list[Path]:
    from .files import default_watch_roots
    return ([Path(r) for r in settings.watch_folders] or [Path(r) for r in cfg.watch_roots]
            or default_watch_roots())


def exclude_cmd(store: Store, cfg: Config, args) -> int:
    """Show / add / remove your exclusions. Adding one also offers to delete the past."""
    from .privacy import KINDS, load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if not args.kind:
        print(("Safe mode ON" if s.safe_mode else "Safe mode off") + "  (python -m deskmemory safe)\n")
        for kind, attr in KINDS.items():
            items = getattr(s, attr)
            print(f"{kind:<7} {', '.join(items) if items else '(none)'}")
        print("\nAdd:    python -m deskmemory exclude app Code.exe")
        print("Remove: python -m deskmemory exclude app Code.exe --remove")
        return 0
    if not args.value:
        print(f"Which {args.kind}? e.g. python -m deskmemory exclude {args.kind} <value>")
        return 1
    value = args.value.strip()
    if args.kind == "site":
        from .browser import url_to_query
        value = url_to_query(value).split("/")[0]  # "https://www.chase.com/x" -> "chase.com"
    if args.kind == "folder":
        value = str(Path(value).resolve())
        if not args.remove and not Path(value).is_dir():
            print(f"Not a folder: {value}")
            return 1
    items = getattr(s, KINDS[args.kind])
    lowered = [x.lower() for x in items]
    if args.remove:
        if value.lower() not in lowered:
            print(f"{value} is not on the {args.kind} list.")
            return 1
        del items[lowered.index(value.lower())]
        save_settings(cfg.data_dir, s)
        print(f"Removed {args.kind} {value}. It will be recorded again from now on.")
        return 0
    if value.lower() not in lowered:
        items.append(value)
        save_settings(cfg.data_dir, s)
    print(f"Excluded {args.kind} {value}. A running `record` picks this up within a minute.")

    # The past: what was already recorded under this rule?
    if args.kind == "app":
        ids = store.captures_of_app(value)
        what, delete = f"{len(ids)} screenshot(s) of {value}", (lambda: _delete_shots(store, cfg, ids))
    elif args.kind == "title":
        ids = store.captures_with_title_word(value)
        what, delete = (f"{len(ids)} screenshot(s) whose window title has '{value}'",
                        lambda: _delete_shots(store, cfg, ids))
    elif args.kind == "site":
        ids = [1]  # counted while deleting
        what = f"browser history for {value}"
        delete = lambda: print(f"Deleted {store.delete_web_by_domains([value])} visits/downloads.")
    else:
        ids = [1]
        what = f"file activity recorded inside {value}"
        delete = lambda: print(f"Deleted {store.delete_file_events_under(value)} file events.")
    if not ids:
        return 0
    if args.yes or input(f"Also delete {what} recorded before? Type yes: ").strip().lower() == "yes":
        delete()
        store.compact()
        print("Compacted the database (deleted data physically removed).")
    return 0


def _delete_shots(store: Store, cfg: Config, ids: list[int]) -> None:
    gone = 0
    for rel in store.delete_captures(ids):
        if not rel:  # screenshot already removed by the keep rules
            continue
        try:
            (cfg.data_dir / rel).unlink()
            gone += 1
        except FileNotFoundError:
            pass
    print(f"Deleted {len(ids)} screenshot records and {gone} image files.")


IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".avif")
VIEW_SECONDS = 15


def _screenshot_bytes(folder: Path) -> int:
    """Count the bytes of each distinct file once, even if it has several hard links."""
    import stat
    total = 0
    links = set()
    suffixes = (".enc", *IMAGE_EXTENSIONS)
    for path in folder.rglob("*"):
        if path.suffix.lower() not in suffixes:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue  # retention ran during the scan
        if stat.S_ISREG(info.st_mode):
            if info.st_nlink > 1 and info.st_ino:
                file_id = (info.st_dev, info.st_ino)
                if file_id in links:
                    continue
                links.add(file_id)
            total += info.st_size
    return total


def show_cmd(cfg: Config, store, capture_id: int, rel_path: str) -> int:
    """Open a screenshot. Encrypted ones are decrypted into a temporary copy that
    is deleted again after VIEW_SECONDS (the viewer has loaded it by then)."""
    import tempfile
    from . import delta
    from .crypto import decrypt_bytes
    from .osopen import open_path
    from .regions import portable
    from .shotcodec import image_type
    if not rel_path:
        print(f"#{capture_id}: no picture is available. Its text is still searchable.")
        return 0
    path = cfg.data_dir / rel_path
    if rel_path.endswith(".detail.preview.dmr.enc"):
        print("(preview with original detail only in selected text areas)")
    elif ".preview." in rel_path:
        print("(only a reduced preview was saved)")
    elif ".thumb." in rel_path:
        print("(a key screenshot kept after the full one expired)")
    if path.suffix.lower() != ".enc":
        print(path)
        if sys.platform in ("win32", "darwin"):        # 12-14: Preview on the Mac
            open_path(path)
        return 0
    view_dir = Path(tempfile.gettempdir()) / "DeskMemory-view"
    view_dir.mkdir(mode=0o700, exist_ok=True)
    if view_dir.resolve() != view_dir.parent.resolve() / view_dir.name:
        raise ValueError("Linked screenshot viewer folder")
    for old in view_dir.iterdir():  # left over if a previous `show` was killed
        if old.suffix.lower() in IMAGE_EXTENSIONS and old.stem.partition("-")[0].isdigit():
            try:
                old.unlink(missing_ok=True)
            except PermissionError:
                pass  # still open in another viewer
    raw = portable(delta.resolve(store.key, path, decrypt_bytes(store.key, path.read_bytes())))
    ext, _ = image_type(raw)
    output = tempfile.NamedTemporaryFile(dir=view_dir, prefix=f"{capture_id}-", suffix=ext, delete=False)
    tmp = Path(output.name)
    try:
        with output:
            output.write(raw)
        if sys.platform in ("win32", "darwin"):
            try:
                open_path(tmp)
            except OSError as exc:
                # No registered Windows viewer for this format.
                if getattr(exc, "winerror", None) != 1155 or ext not in (".avif", ".webp"):
                    raise
                import io
                from PIL import Image
                tmp.unlink()
                with tempfile.NamedTemporaryFile(dir=view_dir, prefix=f"{capture_id}-", suffix=".png",
                                                 delete=False) as png:
                    tmp = Path(png.name)
                    with Image.open(io.BytesIO(raw)) as pic:
                        pic.save(png, "PNG")
                open_path(tmp)
            print(f"Opened #{capture_id}.")
        else:
            print(tmp, flush=True)
        print(f"The decrypted temporary copy is deleted in {VIEW_SECONDS} s.")
        time.sleep(VIEW_SECONDS)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except PermissionError:  # some viewers lock the file while open
            print("Viewer still has the file open. It will be removed by the next `show`.")
    return 0


def _ask_code(prompt: str = "Recovery code (hidden while you type): ") -> str:
    """getpass: what you type is NOT shown, so the code never appears on screen
    (where it could be screenshotted, recorded, or copied into a chat)."""
    import getpass
    return getpass.getpass(prompt).strip()


def backup_cmd(cfg: Config, args) -> int:
    from . import backup
    from .crypto import load_key
    from .instance import AlreadyRunning, SingleInstance

    if args.cmd == "recovery":
        key = load_key(cfg.data_dir)
        if args.check:
            if not backup.has_recovery(cfg.data_dir):
                print("No recovery code yet. Make one: python -m deskmemory recovery")
                return 1
            ok = backup.check_code(cfg.data_dir, _ask_code(), key)
            print("Correct: this code can restore your data." if ok else "Wrong code.")
            return 0 if ok else 1
        if backup.has_recovery(cfg.data_dir) and not args.new:
            print("A recovery code is already set up.")
            print("  Test the one you saved:  python -m deskmemory recovery --check")
            print("  Lost it? Make a new one: python -m deskmemory recovery --new")
            return 0
        code = backup.new_code()
        print("\nYour recovery code (shown only now):\n")
        print("    " + code + "\n")
        print("Without it, a new PC or a reinstalled Windows can NOT open your data.")
        print("Save it now: a password manager, or write it on paper. Not in a file next to")
        print("the data, and not a screenshot (DeskMemory would record it!).\n")
        for attempt in range(3):
            typed = _ask_code("Type it back to confirm you saved it (hidden): ")
            if backup.normalize_code(typed) == backup.normalize_code(code):
                backup.save_recovery(cfg.data_dir, key, code)
                print("Saved. " + ("The old code no longer works. " if args.new else "")
                      + "Next: python -m deskmemory export  (a full backup file)")
                return 0
            print("That doesn't match." + (" Try again." if attempt < 2 else ""))
        print("Not saved. Run `python -m deskmemory recovery` again when ready.")
        return 1

    if args.cmd == "autobackup":
        return autobackup_cmd(cfg, args)

    if args.cmd == "export":  # fine while recording: the database is copied as a snapshot
        out = Path(args.path) if args.path else (
            Path.home() / "Documents" / f"DeskMemory-{datetime.now():%Y-%m-%d}.smbak")
        t0 = time.perf_counter()
        try:
            r = backup.export_all(cfg.data_dir, cfg.db_path, load_key(cfg.data_dir), out)
        except RuntimeError as e:
            print(e)
            return 1
        print(f"Exported to {out}")
        print(f"{r['bytes'] / 1e6:,.0f} MB, {r['screenshots']:,} screenshots,"
              f" {time.perf_counter() - t0:.1f} s")
        print("Everything in it is encrypted; only your recovery code opens it.")
        print("Keep a copy somewhere other than this PC (OneDrive, a USB drive).")
        return 0

    try:
        lock = SingleInstance(cfg.data_dir)  # nothing may write while we unpack
    except AlreadyRunning:
        print("Stop recording first (tray: right-click > Quit), then try again.")
        return 1
    try:
        # import
        print(f"Restoring into {cfg.data_dir}")
        t0 = time.perf_counter()
        try:
            r = backup.import_all(Path(args.path), cfg.data_dir, _ask_code())
        except (ValueError, RuntimeError) as e:
            print(e)
            return 1
        print(f"Restored {r['screenshots']:,} screenshots in {time.perf_counter() - t0:.1f} s."
              " Your key now works on this PC.")
        print("Check: python -m deskmemory stats")
        return 0
    finally:
        lock.release()


def autobackup_cmd(cfg: Config, args) -> int:
    from . import backup
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if args.action == "set":
        if not args.folder:
            print('Which folder? e.g. python -m deskmemory autobackup set "$HOME\\OneDrive\\Backups"')
            return 1
        s.backup_folder = str(Path(args.folder).expanduser().resolve())
    elif args.action == "off":
        s.backup_folder = ""
    if args.every is not None:
        s.backup_every_days = max(1, args.every)
    if args.keep is not None:
        s.backup_keep = max(1, args.keep)
    if args.action in ("set", "off") or args.every is not None or args.keep is not None:
        save_settings(cfg.data_dir, s)
    if args.action == "now":
        if not s.backup_folder:
            print("No backup folder yet: python -m deskmemory autobackup set FOLDER")
            return 1
        store = Store(cfg.db_path)
        try:
            t0 = time.perf_counter()
            r = backup.auto_backup(store, cfg.data_dir, cfg.db_path, s)
        except RuntimeError as e:
            print(e)
            return 1
        finally:
            store.close()
        print(f"Backed up to {r['path']} ({r['bytes'] / 1e6:,.0f} MB,"
              f" {time.perf_counter() - t0:.1f} s); {r['removed']} older backup(s) removed.")
        return 0
    if not s.backup_folder:
        print("Automatic backups: OFF")
        print('Turn on: python -m deskmemory autobackup set "D:\\some\\folder"'
              "  (OneDrive or a USB drive: somewhere other than this disk)")
        return 0
    store = Store(cfg.db_path)
    last = store.get_meta(backup.LAST_BACKUP)
    store.close()
    print(f"Automatic backups: every {s.backup_every_days} days, keep the newest"
          f" {s.backup_keep}, into {s.backup_folder}")
    print("Last one: " + (f"{datetime.fromtimestamp(float(last)):%Y-%m-%d %H:%M}" if last
                          else "not yet (record / the tray makes one within the hour)"))
    print("Done by `record` / the tray while running. Now: python -m deskmemory autobackup now")
    return 0


AI_NOTICE = """Questions to an AI - please read:
  When you ask a question, the question and the lines of text our LOCAL search finds
  for it (a few dozen lines, sometimes the full text of a few screens) are sent to
  {who}. Screenshots are not sent. Card numbers, keys/passwords and verification
  codes are replaced before anything leaves. After each answer you can see exactly
  what was sent.
  {terms}
  Your screens can include other people's information (customers, colleagues).
  Turn this on only if that's OK for you - and for them."""

GEMINI_TERMS = ("With Gemini's FREE tier, Google may use what you send to improve its"
                " products, and human reviewers may read it. With billing enabled it doesn't.")


def ai_cmd(cfg: Config, args) -> int:
    from . import ask
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if args.action == "setup":
        import getpass
        key = getpass.getpass("Paste your Gemini API key (hidden while you type): ").strip()
        if not key:
            print("Nothing pasted.")
            return 1
        prov = ask.GeminiProvider(key, "")
        try:
            models = prov.list_models()
        except ask.ProviderError as e:
            print(e)
            return 1
        cands = (ask.flash_candidates(models) or ["gemini-flash-latest"])[:8]
        print(f"Your key can use {len(models)} models. Trying the newest Flash models,"
              " the first that answers within 25 s wins:")
        prov.timeout = 25
        for m in cands:
            prov.model = m
            t0 = time.perf_counter()
            try:
                prov.step("Reply with the single word OK.",
                          [{"role": "user", "parts": [{"text": "ping"}]}], None, retries=0)
            except ask.ProviderError as e:
                print(f"  {m}: no - {str(e)[:110]}")
                continue
            print(f"  {m}: works ({time.perf_counter() - t0:.1f} s)")
            ask.save_ai_key(cfg.data_dir, key)
            s.ai_model = m
            save_settings(cfg.data_dir, s)
            print("Key saved (encrypted with your Windows account). Turn questions on with:"
                  "  python -m deskmemory ai on")
            return 0
        print("None of them answered. Try again in a minute (free tier limits), or"
              " pick one: python -m deskmemory ai model NAME")
        ask.save_ai_key(cfg.data_dir, key)
        return 1
    if args.action == "login":
        url = (args.name or s.ai_relay_url or DEFAULT_RELAY).rstrip("/")
        if not google_login(cfg, url):
            return 1
        s = load_settings(cfg.data_dir)
    elif args.action == "relay":
        # Use OUR server instead of your own key (server/relay.py).
        import getpass
        url = (args.name or s.ai_relay_url or "").rstrip("/")
        if not url:
            print("Which server? e.g. python -m deskmemory ai relay http://127.0.0.1:8080")
            return 1
        token = getpass.getpass("Paste your sign-in token (hidden while you type): ").strip()
        prov = ask.RelayProvider(url, token)
        try:
            info = prov.me()
        except ask.ProviderError as e:
            print(e)
            return 1
        ask.save_relay_token(cfg.data_dir, token)
        s.ai_provider, s.ai_relay_url = "relay", url
        s.ai_model = (info.get("models") or [""])[0]
        save_settings(cfg.data_dir, s)
        print(f"Signed in as {info['user']}. {plan_line(info)} Model {s.ai_model}")
    elif args.action == "direct":
        s.ai_provider = "gemini"
        save_settings(cfg.data_dir, s)
    elif args.action == "usage":
        token = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE)
        try:
            info = ask.RelayProvider(s.ai_relay_url, token or "").me()
        except ask.ProviderError as e:
            print(e)
            return 1
        print(plan_line(info))
        print_token_usage(info.get("tokens_this_month") or {})
        return 0
    elif args.action == "model":
        if s.ai_provider == "relay":
            token = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE)
            try:
                info = ask.RelayProvider(s.ai_relay_url, token or "").me()
            except ask.ProviderError as e:
                print(e)
                return 1
            if args.name == "auto":
                s.ai_model = "auto"
                save_settings(cfg.data_dir, s)
                print("Model: Auto. Picks a model for the task and plan.")
                return 0
            if args.name and args.name not in info.get("all_models", {}):
                print(f"Not offered: {args.name}")
                args.name = None
            if args.name and args.name not in info["models"]:
                print(f"{args.name} needs Pro (you're on {info['plan']}).")
                return 1
            if not args.name:
                print(plan_line(info))
                for m, mi in info.get("all_models", {}).items():
                    mark = "*" if m == s.ai_model else " "
                    lock = "" if m in info["models"] else "   (Pro)"
                    rel = mi.get("relative", "?") if isinstance(mi, dict) else mi
                    print(f" {mark} {m:28} costs {rel}x the cheapest per token{lock}")
                print(f" {'*' if s.ai_model == 'auto' else ' '} {'auto':28} based on task and plan (recommended)")
                print("Credits follow real cost: big models read more and cost more per word."
                      "\nPick: python -m deskmemory ai model NAME")
                return 0
        elif not args.name:
            print("Which? e.g. python -m deskmemory ai model gemini-3.5-flash-lite")
            return 1
        s.ai_model = args.name
        save_settings(cfg.data_dir, s)
    elif args.action == "on":
        if s.ai_provider == "relay":
            print(AI_NOTICE.format(
                who=f"the DeskMemory server ({s.ai_relay_url}), which uses Anthropic Claude or Google Gemini",
                terms="The server keeps no copy: it only counts how many requests you made."))
        else:
            print(AI_NOTICE.format(who=f"Google Gemini ({s.ai_model or 'model not set'})",
                                   terms=GEMINI_TERMS))
        if input("\nType yes to turn questions on: ").strip().lower() != "yes":
            print("Still off.")
            return 0
        s.ai_enabled = True
        save_settings(cfg.data_dir, s)
    elif args.action == "off":
        s.ai_enabled = False
        save_settings(cfg.data_dir, s)
    relay = s.ai_provider == "relay"
    has_key = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE if relay else ask.AI_KEY_FILE) is not None
    via = f"server {s.ai_relay_url}" if relay else "your own Gemini key"
    print(f"Questions: {'ON' if s.ai_enabled else 'OFF'} | via {via} |"
          f" {'signed in' if relay and has_key else ('key saved' if has_key else 'not set up')}"
          f" | model: {s.ai_model or '-'}")
    if not has_key:
        print("Set up: python -m deskmemory ai setup")
    elif not s.ai_enabled:
        print("Turn on: python -m deskmemory ai on")
    return 0


AUTO_HARD = "gemini-3.8-flash"   # good at multi-step and ~1/3 of Gemini 4's price


def auto_models(allowed: list[str], info: dict) -> dict:
    """Cheapest allowed model for simple questions; 3.8 Flash for hard ones if the plan
    has it (Gemini 4 only when the user picks it: one summary there costs ~$1)."""
    rel = lambda m: (info.get(m) or {}).get("relative", 99) if isinstance(info.get(m), dict) else 99
    # 12-12: models the server marks "manual" (Claude, while it's new) only when picked by hand
    pool = [m for m in allowed if not (isinstance(info.get(m), dict) and info[m].get("manual"))] or allowed
    simple = min(pool, key=rel) if pool else ""
    return {"simple": simple, "hard": AUTO_HARD if AUTO_HARD in allowed else simple}


def make_asker(cfg: Config, store, on_progress=None, dates: bool = True, *, relay_model: str | None = None,
               interactive: bool = False):
    """An Asker ready to use, or a message saying what's missing."""
    from . import ask
    from .privacy import load_settings
    s = load_settings(cfg.data_dir)
    if s.ai_provider == "relay":
        token = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE)
        # With automatic AI off only what the user has asked for may use the relay: a Send in the
        # app, or a task they have set a time for in a project (team.py). Do not change saved
        # consent or grant this to background work or CLI calls.
        if (s.ai_enabled or interactive is True) and token and s.ai_relay_url:
            model = s.ai_model if relay_model is None else relay_model
            prov = ask.RelayProvider(s.ai_relay_url, token, model)
            auto = None
            if model == "auto":
                try:
                    info = prov.me()
                except ask.ProviderError as e:
                    return None, str(e)
                # Current relays route the first round themselves. Only older ones need a classifier call.
                if "auto_model" not in info:
                    auto = auto_models(info.get("models") or [], info.get("all_models") or {})
            return ask.Asker(store, prov, on_progress, dates=dates, auto=auto), ""
    else:
        key = ask.load_ai_key(cfg.data_dir)
        if s.ai_enabled and key and s.ai_model:
            auto = ({"simple": "gemini-3.5-flash-lite", "hard": "gemini-3.8-flash"}
                    if s.ai_model == "auto" else None)
            return ask.Asker(store, ask.GeminiProvider(key, s.ai_model), on_progress,
                             dates=dates, auto=auto), ""
    return None, ("Questions are off. Set up with `python -m deskmemory ai setup` (your key)"
                  " or `ai relay URL` (our server), then `python -m deskmemory ai on`.")


def ask_cmd(cfg: Config, store, question: str) -> int:
    from .ask import ProviderError
    asker, why = make_asker(cfg, store, on_progress=lambda t: print(t, flush=True))
    if not asker:
        print(why)
        return 1
    print(f"Model: {'auto' if asker.auto else asker.provider.model}  (Ctrl+C to stop)")
    t0 = time.perf_counter()
    try:
        a = asker.ask(question)
    except ProviderError as e:
        print(e)
        return 1
    print("\n" + (a.text or "(no answer)"))
    if a.sources:
        print("\nSources: " + ", ".join(f"#{i}" for i in a.sources)
              + "   (python -m deskmemory show ID, or open them in the ui)")
    sent = sum(len(x["text"]) for x in a.sent)
    spent = getattr(asker.provider, "spent", None)
    cost = ""
    if spent is not None and getattr(asker.provider, "usage", None):
        used, limit = asker.provider.usage
        cost = f"; {spent} point(s) (now {used}/{limit})"
    print(f"\n{time.perf_counter() - t0:.1f} s, {a.steps} step(s){cost}; sent {sent:,} characters"
          f" in {len(a.sent)} piece(s):")
    for x in a.sent:
        print(f"  - {x['what'][:80]}  ({len(x['text']):,} chars)")
    return 0


def google_login(cfg: Config, url: str, drive: bool = False, progress=None) -> bool:
    """Sign in with Google: the browser opens, you pick your account, done. Saves the
    relay token (questions) and the Google refresh token (Drive backups), both DPAPI."""
    from . import ask, cloud
    from .login import DRIVE_SCOPES, SCOPES, LoginError, login_to_relay
    from .privacy import load_settings, save_settings
    url = url.rstrip("/")
    print("Opening Google sign-in in your browser. Shared with DeskMemory: your email address"
          + (", and the hidden backup folder in your Drive (to bring your backup back)." if drive else " only."))
    try:
        r = login_to_relay(url, scopes=DRIVE_SCOPES if drive else SCOPES, progress=progress)
        info = ask.RelayProvider(url, r["token"]).me()
    except (LoginError, ask.ProviderError) as e:
        from . import diagnostics
        if isinstance(e.__context__, OSError) and (getattr(e.__context__, "code", None) or 500) >= 500:
            diagnostics.record(cfg.data_dir, "login", code="service")
        print(e)
        return False
    ask.save_relay_token(cfg.data_dir, r["token"])
    s = load_settings(cfg.data_dir)
    if r.get("refresh_token") and drive and not r.get("no_drive"):   # 12-10: only one that may use Drive
        cloud.save_google(cfg.data_dir, r["refresh_token"])
    s.ai_provider, s.ai_relay_url = "relay", url
    s.ai_model = (info.get("models") or [""])[0]
    s.google_client_id, s.google_client_secret = r["client_id"], r["client_secret"]
    save_settings(cfg.data_dir, s)
    print(f"Signed in as {r['user']}. {plan_line(info)}")
    return True


# USD per 1M tokens (input, output), list prices seen 11-27 on price round-ups: an
# ESTIMATE to compare models, not a bill. Unknown models show tokens only.
PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50), "gemini-3.8-flash": (0.75, 3.75),
          "gemini-3.1-flash-lite": (0.25, 1.50)}


def print_token_usage(tokens: dict) -> None:
    if not tokens:
        print("No AI tokens used this month yet.")
        return
    print(f"\n{'model':28} {'input tokens':>13} {'cached':>10} {'output':>10} {'~USD':>8}")
    total = 0.0
    for m, t in tokens.items():
        usd = t.get("usd")
        if not usd:                                   # counted before 11-27: estimate
            price = PRICES.get(m)
            usd = (t["in"] * price[0] + t["out"] * price[1]) / 1e6 if price else None
        total += usd or 0
        print(f"{m:28} {t['in']:>13,} {t.get('cached', 0):>10,} {t['out']:>10,}"
              f" {f'{usd:.3f}' if usd is not None else '?':>8}")
    print(f"~USD at the server's price table (known models only): {total:.3f}")


def plan_line(info: dict) -> str:
    """'Pro (free trial until 11-30): 12/4000 points this month' and the like."""
    name = {"pro": "Pro", "free": "Free", "welcome": "Welcome Credits"}.get(info.get("plan"), info.get("plan") or "?")
    why = info.get("why")
    until = info.get("plan_until")
    extra = ""
    if why == "trial" and until:
        extra = f" (free trial until {datetime.fromtimestamp(until):%m-%d %H:%M})"
    elif why == "comped":
        extra = " (complimentary)"
    elif until:
        extra = f" (until {datetime.fromtimestamp(until):%Y-%m-%d})"
    per = {"month": {7: "this week", 14: "in these two weeks"}.get(info.get("points_days"), "this month"),
           "gift": "so far"}.get(info.get("per"), "today")
    used = info.get("points_used", info.get("used_today", 0))
    limit = info.get("points_limit", info.get("daily_limit", 0))
    return f"{name}{extra}: {used}/{limit} Credits used {per}."


def cloud_cmd(cfg: Config, store, action: str | None) -> int:
    from . import ask, cloud, drive
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    token = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE)
    if action and (not token or not s.ai_relay_url):
        print("Sign in first: python -m deskmemory login https://...")
        return 1
    try:
        if action == "on":
            print(cloud.NOTICE)
            if input("\nType yes to turn on convenient mode: ").strip().lower() != "yes":
                print("Still private mode.")
                return 0
            if not cloud.load_google(cfg.data_dir):     # 12-08: Drive is asked for only now
                from .login import LoginError, drive_consent
                print("Opening Google in your browser: allow DeskMemory ONE hidden folder in your"
                      " Drive (it can't see anything else there).")
                try:
                    cloud.save_google(cfg.data_dir, drive_consent(s.google_client_id, s.google_client_secret))
                except LoginError as e:
                    print(e)
                    return 1
            if cloud.account_backups(cloud.drive_token(cfg.data_dir, s)):
                if cloud.get_key(s.ai_relay_url, token) != store.key:
                    print("Open DeskMemory to merge the existing backup first.")
                    return 1
            else:
                cloud.put_key(s.ai_relay_url, token, store.key)
            s.cloud_mode = "convenient"
            save_settings(cfg.data_dir, s)
            print("Convenient mode ON. Making the first backup now...")
            action = "now"
        if action == "now":
            t0 = time.perf_counter()
            r = cloud.cloud_backup(store, cfg.data_dir, cfg.db_path, s, gentle=False)
            size = (f"{r['bytes'] / 1e6:,.0f} MB" if r["bytes"] >= 1e6
                    else f"{r['bytes'] / 1e3:,.0f} KB")
            print(f"Backed up to Google Drive: {r['name']}, {size}"
                  f" ({r['screenshots']:,} key screenshots), {time.perf_counter() - t0:.0f} s;"
                  f" {r['removed']} older removed.")
            return 0
        if action == "off":
            s.cloud_mode = "off"
            save_settings(cfg.data_dir, s)
            print("Backup is off on this device. Existing Drive backups are retained.")
            return 0
    except (cloud.CloudError, drive.DriveError) as e:
        print(e)
        return 1
    last = store.get_meta(cloud.LAST_CLOUD)
    backups = "Drive backup every 30 minutes" if s.cloud_auto else "automatic Drive backup off"
    print("Mode: " + (f"CONVENIENT (key on server, {backups})" if s.cloud_mode == "convenient" else "private")
          + (f" | last backup {datetime.fromtimestamp(float(last)):%Y-%m-%d %H:%M}" if last else ""))
    if s.cloud_mode != "convenient":
        print("Turn on: python -m deskmemory cloud on   (after: python -m deskmemory login URL)")
    return 0


def restore_cmd(cfg: Config, url: str) -> int:
    """A new PC: sign in, then the newest Drive backup + the key from the server."""
    from . import ask, cloud, drive
    from .instance import AlreadyRunning, SingleInstance
    from .privacy import load_settings, save_settings
    if cfg.db_path.exists():
        print(f"{cfg.data_dir} already has a memory. Restore only works on a fresh PC"
              " (or move that folder away first).")
        return 1
    try:
        lock = SingleInstance(cfg.data_dir)
    except AlreadyRunning:
        print("Stop recording first (tray: right-click > Quit).")
        return 1
    try:
        if not google_login(cfg, url, drive=True):          # restoring needs the backup folder
            return 1
        s = load_settings(cfg.data_dir)
        token = ask.load_ai_key(cfg.data_dir, ask.RELAY_TOKEN_FILE)
        print("Downloading your newest backup from Google Drive...")
        t0 = time.perf_counter()
        try:
            r = cloud.restore(cfg.data_dir, token, s.ai_relay_url, s)
        except (cloud.CloudError, drive.DriveError, ValueError, RuntimeError) as e:
            print(e)
            return 1
        restored = load_settings(cfg.data_dir)      # the backup's own settings came back
        for k in ("ai_provider", "ai_relay_url", "ai_model", "google_client_id",
                  "google_client_secret"):
            setattr(restored, k, getattr(s, k))
        restored.cloud_mode = "convenient"
        save_settings(cfg.data_dir, restored)
        print(f"Restored {r['backup']} in {time.perf_counter() - t0:.0f} s: {r['screenshots']:,}"
              f" key screenshots, {r['text_only']:,} screens as text only. Welcome back!")
        return 0
    finally:
        lock.release()


def days_cmd(store) -> int:
    """One line per recorded day: first and last screen, and time actually recorded
    (gaps over 2 minutes - lunch, a locked screen, a pause - don't count)."""
    days: dict[str, list[float]] = {}
    for (ts,) in store.conn.execute("SELECT ts FROM captures ORDER BY ts"):
        days.setdefault(datetime.fromtimestamp(ts).strftime("%Y-%m-%d %a"), []).append(ts)
    if not days:
        print("Nothing recorded yet.")
        return 0
    print(f"{'day':15} {'from':>5}  {'to':>5}  {'recorded':>8}  {'screens':>7}")
    for day, ts in days.items():
        active = sum(b - a for a, b in zip(ts, ts[1:]) if b - a <= 120)
        print(f"{day:15} {datetime.fromtimestamp(ts[0]):%H:%M}  {datetime.fromtimestamp(ts[-1]):%H:%M}"
              f"  {active / 3600:>6.1f} h  {len(ts):>7,}")
    print(f"\n{len(days)} day(s). Screens are saved only when something changed.")
    return 0


KEEP_FIELDS = {"screenshots": "keep_screenshots_days", "keyframes": "keep_keyframes_days",
               "text": "keep_text_days"}


def _days(n: int) -> str:
    return "forever" if n == 0 else f"{n} days" + (f" (~{n / 365:.0f} years)" if n >= 730 else "")


def keep_cmd(cfg: Config, args, store=None) -> int:
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if args.what == "width":
        print("DeskMemory now manages key screenshot resolution automatically.")
        return 1
    if args.what:
        if args.days is None or args.days < 0:
            print("Give a number of days, 0 = forever. E.g.: python -m deskmemory keep screenshots 30")
            return 1
        setattr(s, KEEP_FIELDS[args.what], args.days)
        save_settings(cfg.data_dir, s)
    print(f"Full screenshots: {_days(s.keep_screenshots_days)}")
    size = "smaller copies, text stays readable" if s.kept_pictures == "small" else "selected at original resolution"
    print(f"Key screenshots:  {_days(s.keep_keyframes_days)}  ({size})")
    print(f"Text and events:  {_days(s.keep_text_days)}  (what search uses)")
    if store is not None:
        from . import budget, retention
        if store.get_meta(retention.CONFIRMED) != "1":
            print("Automatic cleanup is off.")
        elif s.keep_screenshots_days:
            estimate = budget.project_for_store(store, cfg.data_dir, s, retention.auto_every(store))
            print(f"First year:       at most ~{estimate['projected_gb']:.1f} GB (every day at the limit)")
    print("Change: python -m deskmemory keep screenshots|keyframes|text DAYS")
    return 0


def cleanup_cmd(cfg: Config, store, args) -> int:
    """Preview what the keep rules would delete, ask, then do it."""
    from . import retention
    from .privacy import load_settings
    s = load_settings(cfg.data_dir)
    plan = retention.make_plan(store, cfg.data_dir, s, check=True)
    print(f"Rules: full screenshots {_days(s.keep_screenshots_days)}, key screenshots"
          f" {_days(s.keep_keyframes_days)}, text {_days(s.keep_text_days)}\n")
    full_old = len(plan.to_keyframe) + sum(1 for _, r in plan.to_drop if ".thumb." not in r)
    key_old = sum(1 for _, r in plan.to_drop if ".thumb." in r)
    print(f"Full screenshots past their time: {full_old:,}")
    print(f"  -> kept as key screenshots:     {len(plan.to_keyframe):,}")
    print(f"  -> images deleted:              {full_old - len(plan.to_keyframe):,}")
    print(f"Key screenshots past their time:  {key_old:,}  (deleted)")
    print(f"Screenshots past the text limit:  {len(plan.old_captures):,}"
          "  (deleted with their text)")
    print(f"File / web rows past the limit:   {plan.old_events:,}")
    if plan.smart:
        print(f"Images affected: {plan.bytes_now / 1e6:,.1f} MB -> {plan.bytes_kept / 1e6:,.1f} MB"
              " (selected at original resolution)")
    else:
        print(f"Images affected: {plan.bytes_now / 1e6:,.0f} MB -> about {plan.bytes_kept / 1e6:,.0f} MB"
              " (estimate)")
    if plan.empty():
        print("\nNothing to do.")
        store.set_meta(retention.CONFIRMED, "1")
        return 0
    if not args.yes:
        print("\nThis can't be undone. Type yes to go ahead: ", end="")
        if input().strip().lower() != "yes":
            print("Nothing deleted.")
            return 0
    t0 = time.perf_counter()
    r = retention.apply_plan(store, cfg.data_dir, plan)
    r["events_deleted"] = retention.delete_old_events(store, s)
    if r["captures_deleted"] or r["events_deleted"]:
        store.compact()
    store.set_meta(retention.CONFIRMED, "1")
    print(f"\nDone in {time.perf_counter() - t0:.1f} s: {r['keyframes']:,} key screenshots made"
          f" ({r['bytes_after'] / 1e6:,.1f} MB), {r['dropped']:,} images deleted,"
          f" {r['captures_deleted']:,} old screenshots and {r['events_deleted']:,} old rows"
          " deleted with their text.")
    print(f"Images: {r['bytes_before'] / 1e6:,.1f} MB -> {r['bytes_after'] / 1e6:,.1f} MB")
    days = retention.auto_every(store)
    print("Automatic cleanup runs " + ("daily." if days == 1 else f"every {days} days."))
    return 0


def safe_cmd(cfg: Config, args) -> int:
    """Switch safe mode. A running `record` notices within one frame."""
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if args.state:
        s.safe_mode = args.state == "on"
        save_settings(cfg.data_dir, s)
    if s.safe_mode:
        print("Safe mode is ON:")
        print("  - private browser windows and password managers are not captured")
        print("  - card numbers, keys/passwords and verification codes are replaced in the text")
        print("    and blacked out on screenshots (best effort: OCR can misread small text)")
        print("Only NEW recordings change. To clean what's already recorded:"
              " python tools/redact_existing.py")
        print("Turn off: python -m deskmemory safe off")
    else:
        print("Safe mode is OFF (normal): everything on screen is recorded as is.")
        print("Your own exclusions (python -m deskmemory exclude) still apply.")
        print("Turn on:  python -m deskmemory safe on")
    return 0


def folders_cmd(cfg: Config, args) -> int:
    """Choose which folders are watched for file activity."""
    from .privacy import load_settings, save_settings
    s = load_settings(cfg.data_dir)
    if args.action == "reset":
        s.watch_folders = []
        save_settings(cfg.data_dir, s)
        print("Back to the defaults (Desktop, Documents, Downloads).")
    elif args.action in ("add", "remove"):
        if not args.path:
            print(f"Which folder? e.g. python -m deskmemory folders {args.action} \"D:\\Work\"")
            return 1
        path = str(Path(args.path).resolve())
        current = s.watch_folders or [str(p) for p in watched_folders(cfg, s)]
        if args.action == "add":
            if not Path(path).is_dir():
                print(f"Not a folder: {path}")
                return 1
            if path.lower() not in [c.lower() for c in current]:
                current.append(path)
        else:
            current = [c for c in current if c.lower() != path.lower()]
        s.watch_folders = current
        save_settings(cfg.data_dir, s)
        print("Restart `record` for this to take effect.")
    print("Watched folders:")
    for f in watched_folders(cfg, s):
        print(f"  {f}")
    if s.exclude_folders:
        print("Excluded inside them:")
        for f in s.exclude_folders:
            print(f"  {f}")
    return 0


def own_captures(store: Store) -> list[int]:
    """Screens recorded before selfscreen.py existed (11-27) that show DeskMemory itself."""
    from .selfscreen import TERMINALS, is_own_screen, own_window
    out = []
    for cid, app, title in store.conn.execute("SELECT id, app, window_title FROM captures"):
        if own_window(app or "", title or "") or ((app or "").lower() in TERMINALS and
                                                  is_own_screen(app, title, store.capture_text(cid))):
            out.append(cid)
    return out


def forget(store: Store, cfg: Config, args) -> int:
    """Delete recorded data for good: database rows, index entries, image files."""
    if getattr(args, "own", False):
        ids = own_captures(store)
        what = f"{len(ids)} screenshot(s) of DeskMemory itself (its window, its terminal output)"
        if not ids:
            print("No screens of DeskMemory itself are recorded.")
            return 0
    elif args.app:
        ids = store.captures_of_app(args.app)
        what = f"{len(ids)} screenshot(s) taken while {args.app} was in front"
        if not ids:
            print(f"Nothing recorded for {args.app}.")
            return 0
    else:
        what = f"browser history for {args.domain} (and its sub-domains)"
    if not args.yes and input(f"Permanently delete {what}? Type yes: ").strip().lower() != "yes":
        print("Cancelled.")
        return 1
    if args.app or getattr(args, "own", False):
        paths = store.delete_captures(ids)
        gone = 0
        for rel in paths:
            if not rel:   # text-only screen: its image was already cleaned up (retention)
                continue
            try:
                (cfg.data_dir / rel).unlink()
                gone += 1
            except FileNotFoundError:
                pass  # already removed (e.g. old screenshots deleted by hand)
        print(f"Deleted {len(ids)} screenshot records and {gone} image files.")
    else:
        n = store.delete_web_by_domains([args.domain])
        print(f"Deleted {n} visits/downloads.")
    store.compact()
    print("Compacted the database (deleted data physically removed).")
    return 0


KIND_LABEL = {"created": "created ", "modified": "modified", "moved": "moved   ",
              "deleted": "deleted ", "snapshot": "existed ", "downloaded": "download"}


def print_where(store: Store, query: str, limit: int) -> None:
    t0 = time.perf_counter()
    trails = store.find_files(query, limit)
    for t in trails:
        print(f"\n{t.name}")
        for ts, kind, path, src, size in t.events:
            when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")
            if kind == "downloaded":
                print(f"  {when}  {KIND_LABEL[kind]}  {path}")
                if src:
                    print(f"                     from {src}")
            elif kind == "moved":
                same_folder = src and Path(src).parent == Path(path).parent
                what = (f"renamed from {Path(src).name}" if same_folder
                        else f"{src}\n                          -> {path}")
                print(f"  {when}  {KIND_LABEL[kind]}  {what}")
            else:
                print(f"  {when}  {KIND_LABEL[kind]}  {path}")
        if t.downloaded_from:
            _, url, page = t.downloaded_from
            if page and page != url:
                print(f"                     while on page {page}")
        if t.current_path and t.exists:
            print(f"  NOW: {t.current_path}  (file is there)")
        elif t.current_path:
            print(f"  NOW: probably {t.current_path} - {t.note}")
        else:
            print(f"  NOW: gone - {t.note or 'it was deleted'}")

    # The file's name may also have been on screen (an attachment, a download bar...).
    seen = store.search(query, limit=3)
    if seen:
        print("\nAlso seen on screen:")
        for h in seen:
            print(f"  #{h.id:<6} {datetime.fromtimestamp(h.ts):%m-%d %H:%M}  {h.app}  "
                  f"{h.snippet.replace(chr(10), ' ')[:70]}")
    ms = (time.perf_counter() - t0) * 1000
    if not trails and not seen:
        print("Nothing found.")
    print(f"\n{len(trails)} file(s) in {ms:.1f} ms")


if __name__ == "__main__":
    raise SystemExit(main())
