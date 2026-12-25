"""Privacy rules: what is never recorded.

Two MODES (decided 2026-11-20), switched with `python -m deskmemory safe on|off`:

* NORMAL (default): record everything as it is. Nothing is skipped or hidden
  automatically (only the lock screen, which has nothing on it anyway).
* SAFE (turned on by hand: Settings, or the tray menu): best effort to keep
  sensitive things out:
   * private browsing windows (InPrivate / Incognito) and password managers
     are never captured
   * card numbers, keys/passwords and verification codes are replaced in the
     text and blacked out on the screenshot (see redact.py)
(Whatever the mode, text sent to the AI is always redacted first: ask.py, diary.py.)

Plus, in BOTH modes, your own exclusions (you added them on purpose):

ADVANCED, chosen by you, empty by default. A block-list of "every bad
   website" can never be complete, so the main protection is elsewhere
   (redacting sensitive CONTENT, encryption). These lists are for things YOU
   specifically don't want remembered:
   * exclude_apps         e.g. Code.exe -> VS Code is never captured
   * exclude_title_words  e.g. "Bank of America"
   * exclude_domains      e.g. chase.com -> not imported from browser history
   * exclude_folders      file activity inside these folders is ignored
   * watch_folders        which folders to watch at all (empty = Desktop,
                          Documents, Downloads)

They live in %LOCALAPPDATA%\\DeskMemory\\settings.json (personal, not on
GitHub). Change them with `python -m deskmemory exclude ...` / `folders ...`.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageStat

from . import consent
from .selfscreen import own_window

SETTINGS_VERSION = 2

# ---- built-in rules (not settings) ------------------------------------------------
LOCK_APPS = {"lockapp.exe", "logonui.exe", "loginwindow", "screensaverengine", "securityagent"}
PRIVATE_WINDOW_MARKERS = ["InPrivate", "Incognito", "Private Browsing", "Private Window", "私人浏览", "私密浏览", "私密瀏覽", "私人瀏覽", "无痕", "隐身", "無痕", "隱身"]
PASSWORD_MANAGERS = {"1password.exe", "keepass.exe", "keepassxc.exe", "bitwarden.exe",
                     "dashlane.exe", "lastpass.exe", "1password", "1password 7", "bitwarden",
                     "keepassxc", "dashlane", "lastpass", "passwords", "keychain access",
                     "密码", "密碼", "钥匙串访问", "鑰匙圈存取"}


@dataclass
class Settings:
    exclude_apps: list[str] = field(default_factory=list)
    exclude_title_words: list[str] = field(default_factory=list)
    exclude_domains: list[str] = field(default_factory=list)
    exclude_folders: list[str] = field(default_factory=list)
    exclude_file_words: list[str] = field(default_factory=list)   # 12-09: file names containing these
    watch_folders: list[str] = field(default_factory=list)
    safe_mode: bool = False  # see the top of this file
    # How long to keep things (days; 0 = forever). See retention.py. Decided 11-06:
    keep_screenshots_days: int = 7     # full screenshots
    keep_keyframes_days: int = 1825    # small "key" screenshots after that (12-09: 5 years; 1 or 3 to choose)
    keyframe_width: int = 1600         # px; 640 too blurry (11-25), 1280 still soft (12-04)
    kept_pictures: str = "original"    # key screenshots: as they were taken | "small", half the space (12-22)
    # Built-in capture policy. Only intervals and retention periods are user settings.
    smart_storage: bool = True
    storage_limit_gb: int = 25
    recent_budget_mb: int = 400
    key_budget_mb: int = 25
    keep_text_days: int = 0            # text, file activity, browser history (12-09: forever by default)
    # Automatic backups (backup.py): "" = off.
    backup_folder: str = ""
    backup_every_days: int = 7
    backup_keep: int = 3
    # Questions to an AI (ask.py). OFF until you turn it on and accept what it sends.
    hint_member: str = ""  # account fingerprint; paid suggestions require a separate choice
    ai_enabled: bool = False
    diary_model: str = ""  # relay only, empty follows plan and task
    ai_model: str = ""
    ai_provider: str = "gemini"   # "gemini" (your own key) or "relay" (our server, no key)
    ai_relay_url: str = ""
    # Convenient mode (cloud.py): "off" or "convenient". Google client of our relay.
    cloud_mode: str = "off"
    ui_lang: str = "en"                # en | zh-Hans | zh-Hant (page and AI summaries)
    skip_login: bool = False           # "use without an account": don't open on the sign-in window
    theme: str = "system"              # system (follow Windows) | light | dark  (12-08)
    record_private: bool = False       # 12-14: private browser windows are skipped unless you turn this on
    auto_todos: bool = True            # the AI finds to-dos in your day and ticks them off (12-09)
    font_size: str = "m"               # s | m | l | xl: how big the page's text is (12-09)
    quick_full: bool = False           # open the full app instead of the floating search bar
    quick_clear: bool = True
    quick_limit: int = 5
    shortcuts: str = ""                # your own keyboard shortcuts, JSON {action: "Ctrl+K"} (12-09)
    capture_every: int = 5             # seconds between screenshots: 3 / 5 / 10 (12-10; a window switch: at once)
    cloud_auto: bool = True            # cloud backup by itself, every 30 min when something changed (12-23: on or off)
    google_client_id: str = ""
    google_client_secret: str = ""   # a "Desktop app" client's secret isn't secret (Google)
    # 12-10: staying out of the way (pace.py, busy.py, ocr.py). Settings > Smooth: see PACE_PREFS.
    pace_battery: int = 10             # on battery: 0 = as usual, else at most one every N s
    pace_fullscreen: int = 15          # full screen (game, film): 0 = as usual, N s, -1 = none
    pace_busy: str = "auto"            # other programs use the CPU: auto (slow, then pause) | slow | off
    wait_games: bool = True            # backups, uploads and clean-up wait for games and calls
    upload_half: bool = True           # automatic uploads use at most half the line
    upkeep_battery_wait: bool = True   # clean-up / local backup wait for the charger below 50%
    pace_notes: bool = True            # say so in the speaker (at most once a day)
    ocr_auto: bool = True              # text recognition: only the languages on your screen


CAPTURE_EVERY = (3, 5, 10)
KEPT_PICTURES = ("original", "small")
# Internal policy values also used by the storage benchmark, never loaded from disk.
STORAGE_PREFS = {
    "smart_storage": (True, False),
    "storage_limit_gb": (25, 0, 15, 50),
    "recent_budget_mb": (400, 300, 350, 500, 600, 650, 800),
    "key_budget_mb": (25, 20, 30, 35, 40, 50),
}
# 12-10: Settings > Smooth. key: the choices it takes (the first is the default).
PACE_PREFS = {
    "pace_battery": (10, 0, 30),
    "pace_fullscreen": (15, 0, 30, -1),
    "pace_busy": ("auto", "slow", "off"),
    "wait_games": (True, False),
    "upload_half": (True, False),
    "upkeep_battery_wait": (True, False),
    "pace_notes": (True, False),
    "ocr_auto": (True, False),
}


# What `exclude <kind>` maps to.
KINDS = {"app": "exclude_apps", "title": "exclude_title_words",
         "site": "exclude_domains", "folder": "exclude_folders", "file": "exclude_file_words"}

HELP = {
    "_help": "DeskMemory settings. Easiest to change with `python -m deskmemory exclude ...`"
             " and `python -m deskmemory folders ...`. A running `record` notices changes"
             " right away.",
    "_keep": "keep_*_days: how long screenshots / key screenshots / text are kept (0 = forever)."
             " Change with: python -m deskmemory keep",
    "_backup": "backup_folder: where automatic backups go (\"\" = off). Set with:"
               " python -m deskmemory autobackup set FOLDER",
    "_safe_mode": "true = safe mode: skip private browser windows and password managers,"
                  " hide card numbers / keys / codes. Switch: python -m deskmemory safe on|off",
}


def settings_path(data_dir: Path) -> Path:
    return Path(data_dir) / "settings.json"


# 12-25: a power cut can damage the file, and then the app closed at every start. What was saved is kept twice.
COPY = "settings.copy.json"
DAMAGED = "settings.damaged.json"      # what was found then, if there was anything to read in it
MENDED = "settings.mended"             # "copy" or "defaults", until the app has told the user (web.py)
UNREADABLE = (23, 1392)                # Windows: the disk gives an error for it, it is corrupted
_mending = threading.Lock()


class SettingsBusy(OSError):
    """The previous settings remain in place after a Windows sharing conflict."""


def save_settings(data_dir: Path, s: Settings) -> None:
    path = settings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = _written(s)
    try:
        _put(path.with_name(COPY), raw)      # first, so it is never the older one
    except OSError:
        pass
    _put(path, raw)


def _written(s: Settings) -> bytes:
    data = {**HELP, "version": SETTINGS_VERSION, "keep_v": 2, "pace_v": 3,
            "shortcuts_v": 2, **asdict(s),
            "ai_opt_in": s.ai_enabled is True}
    for key in STORAGE_PREFS:
        data.pop(key, None)
    return json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")


def _put(path: Path, raw: bytes) -> None:
    # Separate staging files even when the tray and the UI run in different processes.
    stream = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".settings-", suffix=".tmp", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())        # on the disk before it gets the name: else a power cut leaves zeros
        # Windows readers can briefly deny rename. Never truncate or delete the live file.
        delays = (0.02, 0.04, 0.08, 0.16, 0.32, 0.48)
        for attempt in range(len(delays) + 1):
            try:
                tmp.replace(path)
                return
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                if attempt == len(delays):
                    if exc.winerror == 5:
                        raise
                    raise SettingsBusy("settings_busy") from exc
                time.sleep(delays[attempt])
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass  # don't mask the original error if another process still holds the file


def _look(work):
    """What work() finds. Windows can deny it for a moment, while save_settings() puts the new file in its place."""
    for delay in (0.02, 0.04, 0.08, 0.16, 0.32):
        try:
            return work()
        except PermissionError:
            if sys.platform != "win32":
                raise
            time.sleep(delay)
    return work()


def _load(path: Path) -> dict | None:
    """What a settings file says. None: damaged. A power cut can leave zeros, nothing at all or the first half."""
    try:
        data = json.loads(_look(lambda: path.read_text(encoding="utf-8-sig")))
    except ValueError:
        return None
    except OSError as exc:
        if getattr(exc, "winerror", None) not in UNREADABLE:
            raise
        return None
    return data if isinstance(data, dict) else None


def _first() -> Settings:
    from .config import installer_language, windows_language
    return Settings(ui_lang=installer_language() or windows_language())


def _mend(data_dir: Path) -> dict:
    """settings.json is damaged, or gone: the copy takes its place. If that one is no good either, start over. What the
    user never wants recorded is lost then, so nothing is recorded until they have been asked."""
    path = settings_path(data_dir)
    copy = path.with_name(COPY)
    with _mending:
        data = _load(path) if _look(path.exists) else None
        if data is not None:                             # done by another thread, or the other program
            return data
        try:
            found = path.read_bytes()
            if found.strip(b"\0 \r\n\t"):
                path.with_name(DAMAGED).write_bytes(found)
        except OSError:
            pass
        kept = _load(copy) if _look(copy.exists) else None
        if kept is not None and kept.get("version") == SETTINGS_VERSION:
            how, raw = "copy", copy.read_bytes()
        else:
            how, new = "defaults", _first()
            if (Path(data_dir) / "ai_relay_token.dpapi").exists():       # still signed in
                from .config import DEFAULT_RELAY
                new.ai_provider, new.ai_relay_url = "relay", DEFAULT_RELAY
            raw = _written(new)
            if consent.choice(data_dir):
                consent.ask_again(data_dir)
        print(f"[settings] settings.json was damaged, now it is as in {'the copy' if how == 'copy' else 'a new one'}")
        try:
            _put(copy, raw)
            _put(path, raw)
            path.with_name(MENDED).write_text(how, encoding="utf-8")
        except OSError as exc:                           # the app starts anyway
            print("[settings] not saved:", type(exc).__name__)
        return json.loads(raw)


def take_mended(data_dir: Path) -> str:
    """Once: "copy" or "defaults" after settings.json was damaged, else ""."""
    note = Path(data_dir) / MENDED
    try:
        how = note.read_text(encoding="utf-8")
        note.unlink()
        return how
    except (OSError, ValueError):
        return ""


def look_after(data_dir: Path) -> None:
    """At every start: a damaged file is put right, and a good one has its copy (older versions made none)."""
    path = settings_path(data_dir)
    copy = path.with_name(COPY)
    if not path.exists() and not copy.exists():          # the first start
        return
    load_settings(data_dir)
    raw = path.read_bytes()
    if not copy.exists() or copy.read_bytes() != raw:
        _put(copy, raw)


def load_settings(data_dir: Path) -> Settings:
    """Read settings.json; create it (all lists empty) if it doesn't exist yet."""
    path = settings_path(data_dir)
    there = _look(path.exists)
    if not there and not path.with_name(COPY).exists():
        s = _first()
        save_settings(data_dir, s)
        return s
    data = _load(path) if there else None
    if data is None:
        data = _mend(data_dir)
    if data.get("version") != SETTINGS_VERSION:
        # A file from the first version of week 3 was full of MY default guesses.
        # Keep a copy, start from empty lists (the user decides now).
        path.replace(path.with_name("settings.v1-backup.json"))
        s = Settings()
        save_settings(data_dir, s)
        return s
    defaults = asdict(Settings())
    known = {k: [str(x) for x in data[k]] for k, default in defaults.items()
             if isinstance(default, list) and isinstance(data.get(k), list)}
    if isinstance(data.get("safe_mode"), bool):
        known["safe_mode"] = data["safe_mode"]
    for k in ("hint_member", "backup_folder", "ai_model", "diary_model", "ai_provider", "ai_relay_url", "cloud_mode",
              "google_client_id", "google_client_secret", "ui_lang", "theme", "font_size", "shortcuts"):
        if isinstance(data.get(k), str):
            known[k] = data[k]
    if "shortcuts_v" not in data and known.get("shortcuts"):
        # Pre-1.0.5 overrides (including disabled keys) move to the new defaults.
        # As for pace_v, persist the migration on the next save, never from a polling reader.
        from .hotkey import migrate_shortcuts
        known["shortcuts"] = migrate_shortcuts(known["shortcuts"])
    if data.get("quick_limit") in (3, 5, 7):
        known["quick_limit"] = int(data["quick_limit"])
    # Older sign-ins wrote ai_enabled without a choice. Only honor an explicit opt-in.
    known["ai_enabled"] = data.get("ai_opt_in") is True and data.get("ai_enabled") is True
    for k in ("skip_login", "auto_todos", "quick_full", "quick_clear", "record_private", "cloud_auto"):
        if isinstance(data.get(k), bool):
            known[k] = data[k]
    if data.get("capture_every") in CAPTURE_EVERY:
        known["capture_every"] = data["capture_every"]
    if data.get("kept_pictures") in KEPT_PICTURES:
        known["kept_pictures"] = data["kept_pictures"]
    for k, allowed in PACE_PREFS.items():
        v = data.get(k)
        if v in allowed and type(v) is type(allowed[0]):     # True is not 1 here
            known[k] = v
    if data.get("pace_v") == 2 or (sys.platform == "win32" and "pace_v" not in data):
        # 12-24: 1.0.4 (pace_v 2) had set everybody on Windows to none at all, and a Mac can get that file from
        # a Windows PC's backup. Back to one every 15 s, once, whatever was chosen.
        known["pace_fullscreen"] = 15
    for k in ("keep_screenshots_days", "keep_keyframes_days", "keep_text_days",
              "backup_every_days", "backup_keep", "keyframe_width"):
        if isinstance(data.get(k), int) and not isinstance(data.get(k), bool) and data[k] >= 0:
            known[k] = data[k]
    if data.get("keep_v") != 2:                 # 12-09 new defaults: old saved defaults move with them
        if known.get("keep_keyframes_days") in (90, 365):
            known["keep_keyframes_days"] = 1825
        if known.get("keep_text_days") == 1825:
            known["keep_text_days"] = 0
    if known.get("keyframe_width") == 1280:     # the old default, saved into every file: move it up
        known["keyframe_width"] = 1600
    return Settings(**{**defaults, **known})


def skip_reason(app: str, title: str, s: Settings) -> str | None:
    """Why this window must not be captured, or None if it's fine."""
    a, t = (app or "").lower(), (title or "").lower()
    if not t and (s.safe_mode or not s.record_private) and a in {
        "safari", "google chrome", "firefox", "microsoft edge", "brave browser", "arc", "opera"
    }:
        return "browser title unavailable"
    # Always: there's nothing to remember on the lock screen.
    if not app and not title:
        return "no window (locked or switching)"
    if not app and (s.exclude_apps or s.safe_mode):
        return "app identity unavailable"
    if a in LOCK_APPS:
        return "lock screen"
    # 12-14: private browser windows, in every mode (unless you chose to record them)
    if (s.safe_mode or not s.record_private) and any(m.lower() in t for m in PRIVATE_WINDOW_MARKERS):
        return "private browser window"
    # Safe mode only
    if s.safe_mode:
        if a in PASSWORD_MANAGERS:
            return "password manager"
    # Yours (both modes)
    if a in {x.lower() for x in s.exclude_apps}:
        return f"excluded app {app}"
    for w in s.exclude_title_words:
        if contains_word(t, w):
            return f"excluded title word '{w}'"
    return None


def contains_word(text: str, word: str) -> bool:
    """Whole-word match for English ("Chase" must not match "Purchase Order");
    plain substring for Chinese (no spaces between words to anchor on)."""
    w = word.lower()
    if w.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text.lower()) is not None
    return w in text.lower()


def is_blank(img: Image.Image, max_stddev: float = 4.0) -> bool:
    """Almost one solid color (black lock screen, white loading page): nothing to read."""
    blocks = max(img.size) // 400
    small = (img.reduce(blocks) if blocks > 1 and img.mode == "RGB" else img).convert("L")
    small.thumbnail((200, 200))
    return ImageStat.Stat(small).stddev[0] < max_stddev


def domain_excluded(domain: str, s: Settings) -> bool:
    """'online.bankofamerica.com' is excluded by 'bankofamerica.com'."""
    d = (domain or "").lower()
    return any(d == x.lower() or d.endswith("." + x.lower()) for x in s.exclude_domains)


def name_excluded(path: str, words) -> bool:
    """12-09: the file's NAME (not its folder) contains one of these words, any case."""
    if not path or not words:
        return False
    name = str(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return any(w and w.lower() in name for w in words)


def in_folder(path: str, folders: list[str]) -> bool:
    """Is `path` inside one of `folders`? (Windows paths: case-insensitive.)"""
    p = path.replace("/", "\\").lower().rstrip("\\")
    for f in folders:
        f = f.replace("/", "\\").lower().rstrip("\\")
        if p == f or p.startswith(f + "\\"):
            return True
    return False


def privacy_mask(windows, s: Settings, origin: tuple[int, int],
                 size: tuple[int, int]) -> Image.Image | None:
    """Which pixels of the screenshot show an excluded window? None if none do.

    `windows` is top-most first (as visible_windows() returns). We paint from the
    BOTTOM window up: each window covers what's below it, so at the end every
    pixel belongs to the top-most window there. Pixels whose top window is
    excluded become white (255) in the mask = "black this out".
    If an excluded window is half hidden behind Chrome, only the visible half
    is masked; Chrome's pixels are left alone.
    """
    ox, oy = origin
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    any_hidden = False
    for w in reversed(windows):
        app, title, (l, t, r, b) = w[0], w[1], w[2]
        if not app and not title and not (s.exclude_apps or s.safe_mode):
            continue  # invisible helper windows without a name
        # DeskMemory's own window too, ALWAYS (12-08): even when you work on another window or
        # another screen, it is visible, and reading our own to-do list back made new to-dos
        # every few seconds (a loop). See selfscreen.py.
        hide = skip_reason(app, title, s) is not None or own_window(app, title)
        box = (l - ox, t - oy, r - ox - 1, b - oy - 1)  # desktop -> screenshot coordinates
        if box[2] < 0 or box[3] < 0 or box[0] >= size[0] or box[1] >= size[1]:
            continue  # on another monitor
        draw.rectangle(box, fill=255 if hide else 0)
        any_hidden |= hide
    if not any_hidden or mask.getbbox() is None:
        return None
    return mask


def apply_mask(img: Image.Image, mask: Image.Image) -> Image.Image:
    """Black out the masked pixels (returns a new image)."""
    out = img.copy()
    out.paste((0, 0, 0), (0, 0), mask)
    return out

