import json
import os

from PIL import Image, ImageDraw

from deskmemory.browser import Download, Visit
from deskmemory.files import FileEvent, apply_folder_exclusion, snapshot
from deskmemory.privacy import (Settings, contains_word, domain_excluded, in_folder, is_blank,
                                  load_settings, save_settings, skip_reason)
from deskmemory.store import Store

EMPTY = Settings()


# ---- built-in rules: always on, even with no settings at all -------------------------
def test_defaults_exclude_nothing_of_yours():
    assert skip_reason("claude.exe", "Claude", EMPTY) is None
    assert skip_reason("Code.exe", "app.py - Visual Studio Code", EMPTY) is None
    assert skip_reason("chrome.exe", "Chase Online - Google Chrome", EMPTY) is None


def test_normal_mode_records_everything_but_the_lock_screen_and_private_windows():
    assert skip_reason("LockApp.exe", "", EMPTY) == "lock screen"
    assert skip_reason("", "", EMPTY) == "no window (locked or switching)"
    # 12-14: private browser windows are skipped in normal mode too, unless you turn it on
    assert skip_reason("msedge.exe", "New tab - [InPrivate] - Microsoft Edge", EMPTY) == "private browser window"
    assert skip_reason("msedge.exe", "New tab - [InPrivate] - Microsoft Edge", Settings(record_private=True)) is None
    assert skip_reason("1Password.exe", "1Password", EMPTY) is None


def test_safe_mode_rules():
    safe = Settings(safe_mode=True)
    assert skip_reason("msedge.exe", "New tab - [InPrivate] - Microsoft Edge", safe) == \
        "private browser window"
    assert skip_reason("1Password.exe", "1Password", safe) == "password manager"


def test_safe_mode_saved_and_loaded(tmp_path):
    save_settings(tmp_path, Settings(safe_mode=True))
    assert load_settings(tmp_path).safe_mode is True
    save_settings(tmp_path, Settings())
    assert load_settings(tmp_path).safe_mode is False


def test_your_exclusions_apply_in_both_modes():
    for safe in (False, True):
        s = Settings(exclude_apps=["Code.exe"], safe_mode=safe)
        assert skip_reason("Code.exe", "app.py", s)


# ---- your rules ---------------------------------------------------------------------
def test_your_app_and_title_rules():
    s = Settings(exclude_apps=["Code.exe"], exclude_title_words=["Chase", "密码"])
    assert skip_reason("code.exe", "x", s) == "excluded app code.exe"   # any letter case
    assert skip_reason("chrome.exe", "Chase Online", s)
    assert skip_reason("chrome.exe", "Purchase Order PO-1234", s) is None  # whole words only
    assert skip_reason("chrome.exe", "修改密码", s)                     # Chinese: substring
    assert contains_word("reset your password", "Password")
    assert not contains_word("passwordless login", "Password")


def test_domains_and_folders():
    s = Settings(exclude_domains=["bankofamerica.com"])
    assert domain_excluded("secure.bankofamerica.com", s)
    assert not domain_excluded("notbankofamerica.com", s)
    assert in_folder(r"D:\Users\ron\Private\a.pdf", [r"d:\users\ron\private"])
    assert in_folder(r"D:\Users\ron\Private", [r"D:\Users\ron\Private\\"])
    assert not in_folder(r"D:\Users\ron\Private2\a.pdf", [r"D:\Users\ron\Private"])


def test_blank_frames():
    assert is_blank(Image.new("RGB", (1920, 1080), "black"))
    img = Image.new("RGB", (1920, 1080), "white")
    d = ImageDraw.Draw(img)
    for y in range(0, 1080, 20):
        d.text((10, y), "CMAU1234567 中文品名 " * 20, fill="black")
    assert not is_blank(img)


# ---- settings file ---------------------------------------------------------------------
def test_settings_round_trip(tmp_path):
    s = load_settings(tmp_path)  # created empty
    assert s == Settings()
    s.exclude_apps.append("Code.exe")
    save_settings(tmp_path, s)
    assert load_settings(tmp_path).exclude_apps == ["Code.exe"]


def test_old_settings_file_is_replaced_by_empty_lists(tmp_path):
    # The first week-3 version wrote MY guesses as defaults, without a version number.
    (tmp_path / "settings.json").write_text(json.dumps({"exclude_apps": ["claude.exe"]}))
    assert load_settings(tmp_path) == Settings()
    assert (tmp_path / "settings.v1-backup.json").exists()


# ---- folder exclusion for file activity ----------------------------------------------------
def test_folder_exclusion_rules():
    priv, work = os.path.join("D:", "Private"), os.path.join("D:", "Work")
    a, b = os.path.join(priv, "a.pdf"), os.path.join(work, "a.pdf")
    out = apply_folder_exclusion([
        FileEvent(1, "created", a),                      # inside: dropped
        FileEvent(2, "moved", b, src_path=a),            # out of it: "created" at b
        FileEvent(3, "moved", a, src_path=b),            # into it: only "deleted" at b
    ], [priv])
    assert [(e.kind, e.path) for e in out] == [("created", b), ("deleted", b)]


def test_snapshot_skips_excluded_folder(tmp_path):
    (tmp_path / "keep").mkdir()
    (tmp_path / "keep" / "a.pdf").write_bytes(b"1")
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / "b.pdf").write_bytes(b"1")
    names = [os.path.basename(e.path) for e in snapshot([tmp_path], [str(tmp_path / "secret")])]
    assert names == ["a.pdf"]


# ---- forgetting the past ------------------------------------------------------------------
def add(s, ts, app, text, title=""):
    return s.add(ts=ts, image_path=f"{ts}.jpg", dhash="0", app=app, window_title=title,
                 size=(1, 1), text=text)


def test_forget_app_removes_text_but_keeps_shared_lines(tmp_path):
    s = Store(tmp_path / "f.db")
    add(s, 1, "chrome.exe", "Inbox 5\nCMAU1234567 arrived")
    add(s, 2 * 3600, "Code.exe", "Inbox 5\nAPI_KEY=abc OOLU8812345")
    assert s.delete_captures(s.captures_of_app("CODE.EXE")) == [f"{2 * 3600}.jpg"]
    assert s.search("OOLU8812345") == []
    assert len(s.search("Inbox 5")) == 1   # still used by chrome's screenshot
    assert s.stats()["unique_lines"] == 2


def test_forget_by_title_word(tmp_path):
    s = Store(tmp_path / "t.db")
    add(s, 1, "chrome.exe", "balance 1,234", "Chase Online - Google Chrome")
    add(s, 2, "chrome.exe", "PO 55", "Purchase Order - Google Chrome")
    assert len(s.captures_with_title_word("Chase")) == 1


def test_forget_domain_and_folder(tmp_path):
    s = Store(tmp_path / "w.db")
    s.add_web_visits([Visit(1, "Chrome", "https://secure.chase.com/x", "Chase", "secure.chase.com", 0),
                      Visit(2, "Chrome", "https://www.beamjobs.com/x", "BeamJobs", "beamjobs.com", 0)])
    s.add_web_downloads([Download(3, "Chrome", r"D:\Downloads\stmt.pdf",
                                  "https://secure.chase.com/stmt.pdf", "", 1)])
    assert s.delete_web_by_domains(["chase.com"]) == 2
    assert not s.search_web("chase") and s.search_web("beamjobs")
    s.add_file_events([FileEvent(1, "created", r"D:\Private\tax.pdf"),
                       FileEvent(2, "created", r"D:\Work\po.pdf")])
    assert s.delete_file_events_under(r"D:\Private") == 1
    assert not s.find_files("tax.pdf") and s.find_files("po.pdf")


# ---- the command line -----------------------------------------------------------------
def test_exclude_command_adds_and_deletes_past(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    from deskmemory.__main__ import main
    from deskmemory.config import Config
    s = Store(Config().db_path)
    add(s, 1, "Code.exe", "SECRET_TOKEN line")
    s.close()
    assert main(["exclude", "app", "Code.exe", "--yes"]) == 0
    assert load_settings(tmp_path).exclude_apps == ["Code.exe"]
    assert Store(Config().db_path).search("SECRET_TOKEN") == []
    assert main(["exclude", "app", "Code.exe", "--remove"]) == 0
    assert load_settings(tmp_path).exclude_apps == []
    assert main(["exclude", "site", "https://www.chase.com/login", "--yes"]) == 0
    assert load_settings(tmp_path).exclude_domains == ["chase.com"]


def test_run_stats_saved(tmp_path):
    s = Store(tmp_path / "r.db")
    run = s.start_run(100)
    s.update_run(run, seen=10, kept=3, skipped_privacy=4, updated=160)
    assert s.conn.execute("SELECT seen, kept, skipped_privacy FROM runs").fetchone() == (10, 3, 4)


# ---- blacking out excluded windows that are visible in the background ------------------
from deskmemory.privacy import apply_mask, privacy_mask  # noqa: E402

CODE = Settings(exclude_apps=["Code.exe"])
SCREEN = (1000, 800)


def test_no_excluded_window_no_mask():
    wins = [("chrome.exe", "Inbox", (0, 0, 1000, 800))]
    assert privacy_mask(wins, CODE, (0, 0), SCREEN) is None


def test_corner_window_is_blacked_out_rest_untouched():
    # Chrome in front (left part), VS Code peeking out at the bottom-right corner.
    wins = [("chrome.exe", "Inbox", (0, 0, 700, 800)),        # top-most first
            ("Code.exe", "app.py", (600, 500, 1000, 800))]
    m = privacy_mask(wins, CODE, (0, 0), SCREEN)
    assert m.getpixel((900, 700)) == 255   # visible part of VS Code -> black out
    assert m.getpixel((650, 700)) == 0     # VS Code is BEHIND Chrome here -> keep Chrome
    assert m.getpixel((100, 100)) == 0     # Chrome


def test_excluded_window_on_top_of_others():
    wins = [("Code.exe", "app.py", (100, 100, 300, 300)),
            ("chrome.exe", "Inbox", (0, 0, 1000, 800))]
    m = privacy_mask(wins, CODE, (0, 0), SCREEN)
    assert m.getpixel((200, 200)) == 255 and m.getpixel((50, 50)) == 0


def test_second_monitor_offset():
    # Primary monitor starts at x=1920 on the desktop (a second screen is on its left).
    wins = [("Code.exe", "app.py", (1920 + 10, 10, 1920 + 110, 110))]
    m = privacy_mask(wins, CODE, (1920, 0), SCREEN)
    assert m.getpixel((50, 50)) == 255
    # A window that's entirely on the OTHER monitor doesn't affect this screenshot.
    assert privacy_mask([("Code.exe", "x", (0, 0, 500, 500))], CODE, (1920, 0), SCREEN) is None


def test_private_window_in_background_is_blacked_out_too():
    wins = [("chrome.exe", "Inbox", (0, 0, 500, 800)),
            ("msedge.exe", "Bank - [InPrivate] - Microsoft Edge", (500, 0, 1000, 800))]
    assert privacy_mask(wins, Settings(record_private=True), (0, 0), SCREEN) is None   # chose to record them
    for s in (EMPTY, Settings(safe_mode=True)):                       # 12-14: normal mode too
        m = privacy_mask(wins, s, (0, 0), SCREEN)
        assert m.getpixel((800, 400)) == 255 and m.getpixel((100, 400)) == 0


def test_apply_mask_really_removes_text():
    img = Image.new("RGB", SCREEN, "white")
    ImageDraw.Draw(img).text((900, 700), "SECRET", fill="black")
    wins = [("Code.exe", "app.py", (800, 600, 1000, 800))]
    out = apply_mask(img, privacy_mask(wins, CODE, (0, 0), SCREEN))
    crop = out.crop((800, 600, 1000, 800))
    assert crop.getextrema() == ((0, 0), (0, 0), (0, 0))   # all black
    assert out.getpixel((10, 10)) == (255, 255, 255)        # rest untouched



def test_old_data_folder_is_renamed_once(tmp_path, monkeypatch):
    from deskmemory import config
    monkeypatch.delenv("DESKMEMORY_HOME", raising=False)
    monkeypatch.delenv("SCREENMEMORY_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = tmp_path / "ScreenMemory"
    (old / "shots").mkdir(parents=True)
    (old / "screenmemory.db").write_bytes(b"db")
    assert config.default_data_dir() == old              # not moved yet: keep using it
    assert "DeskMemory" in config.migrate_old_name()
    assert config.default_data_dir() == tmp_path / "DeskMemory"
    assert (tmp_path / "DeskMemory" / "screenmemory.db").read_bytes() == b"db" and not old.exists()
    assert config.migrate_old_name() == ""               # only once
    monkeypatch.setenv("SCREENMEMORY_HOME", str(tmp_path / "demo"))   # the old override still works
    assert config.default_data_dir() == tmp_path / "demo"


def test_old_default_key_width_moves_up_to_the_sharpest(tmp_path):
    import json
    from deskmemory.privacy import Settings, load_settings, save_settings
    st = Settings()
    st.keyframe_width = 1280                     # what every settings file held until 12-04
    save_settings(tmp_path, st)
    assert load_settings(tmp_path).keyframe_width == 1600
    st.keyframe_width = 960                      # chosen on purpose: kept
    save_settings(tmp_path, st)
    assert load_settings(tmp_path).keyframe_width == 960


def test_own_window_is_always_blacked_out():
    """12-08: the app open on a screen (not in front) was read back, and its to-do list made
    new to-dos every few seconds. Our window is masked in every screenshot, any mode."""
    wins = [("chrome.exe", "Gmail", (0, 0, 800, 600)),             # in front, left
            ("pythonw.exe", "DeskMemory", (800, 0, 1600, 900))]     # our window, right
    m = privacy_mask(wins, Settings(), (0, 0), (1600, 900))
    assert m is not None and m.getpixel((1000, 300)) == 255 and m.getpixel((100, 100)) == 0


def test_a_private_window_stays_private_after_opening_a_site():
    """12-14: Chrome says "Incognito" only on the new tab page; the window id remembers it."""
    from deskmemory import window
    window._private.clear()
    assert window.tag_private(111, 9, "New Incognito Tab - Google Chrome") == "New Incognito Tab - Google Chrome"
    t = window.tag_private(111, 9, "Some site - Google Chrome")          # same window, a site now
    assert skip_reason("chrome.exe", t, EMPTY) == "private browser window"
    assert window.tag_private(222, 9, "Some site - Google Chrome") == "Some site - Google Chrome"   # another window
    assert window.tag_private(111, 10, "Some site - Google Chrome") == "Some site - Google Chrome"  # id reused by another program
    window._private.clear()


def test_first_start_language_priority(monkeypatch, tmp_path):
    from deskmemory import config, privacy
    monkeypatch.setattr(config, "windows_language", lambda: "zh-Hans")
    monkeypatch.setattr(config, "installer_language", lambda: None)
    assert privacy.load_settings(tmp_path).ui_lang == "zh-Hans"
    monkeypatch.setattr(config, "installer_language", lambda: "zh-Hant")
    assert privacy.load_settings(tmp_path).ui_lang == "zh-Hans"
    folder = tmp_path / "new"
    folder.mkdir()
    assert privacy.load_settings(folder).ui_lang == "zh-Hant"
