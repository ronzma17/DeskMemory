import sqlite3
from pathlib import Path

from screenmemory.browser import (WEBKIT_TO_UNIX_SEC, clean_url, domain_of, find_profiles,
                                  import_all, read_history, webkit_to_unix)
from screenmemory.files import FileEvent
from screenmemory.store import Store

T0 = 1_794_000_000  # some unix time in Nov 2026


def wk(unix: float) -> int:
    """Unix seconds -> Chrome time (microseconds since 1601)."""
    return int((unix + WEBKIT_TO_UNIX_SEC) * 1_000_000)


def fake_chrome(local_appdata: Path, profile="Default") -> Path:
    """A History file with the same tables/columns Chrome uses (the parts we read)."""
    d = local_appdata / "Google" / "Chrome" / "User Data" / profile
    d.mkdir(parents=True)
    db = sqlite3.connect(d / "History")
    db.executescript("""
        CREATE TABLE urls (id INTEGER PRIMARY KEY, url TEXT, title TEXT, visit_count INTEGER,
                           typed_count INTEGER, last_visit_time INTEGER, hidden INTEGER);
        CREATE TABLE visits (id INTEGER PRIMARY KEY, url INTEGER, visit_time INTEGER,
                             from_visit INTEGER, transition INTEGER, visit_duration INTEGER);
        CREATE TABLE downloads (id INTEGER PRIMARY KEY, guid TEXT, current_path TEXT,
                                target_path TEXT, start_time INTEGER, received_bytes INTEGER,
                                total_bytes INTEGER, state INTEGER, tab_url TEXT, referrer TEXT);
        CREATE TABLE downloads_url_chains (id INTEGER, chain_index INTEGER, url TEXT);
    """)
    db.executemany("INSERT INTO urls VALUES (?, ?, ?, 0, 0, 0, ?)", [
        (1, "https://www.beamjobs.com/resume-builder?session=SECRET123#step2",
         "Free Resume Builder | BeamJobs", 0),
        (2, "https://www.google.com/search?q=resume+builder+free&sca_esv=abc", "resume builder free - Google 搜索", 0),
        (3, "https://ads.example.com/frame", "ad", 0),
        (4, "chrome://settings/", "Settings", 0),
        (5, "https://portal.cma-cgm.com/arrival?token=RESET999", "CMA CGM 到港通知", 0),
    ])
    db.executemany("INSERT INTO visits VALUES (?, ?, ?, 0, ?, ?)", [
        (1, 2, wk(T0), 1, 2_000_000),            # typed google search
        (2, 1, wk(T0 + 60), 0, 600_000_000),     # 10 minutes on beamjobs
        (3, 3, wk(T0 + 61), 3, 0),               # AUTO_SUBFRAME -> skipped
        (4, 4, wk(T0 + 62), 1, 0),               # chrome:// -> skipped
        (5, 1, wk(T0 + 3600), 0, 60_000_000),    # came back an hour later
        (6, 5, wk(T0 + 7200), 0, 0),
    ])
    db.execute("INSERT INTO downloads VALUES (1, 'g', ?, ?, ?, 81234, 81234, 1, ?, '')",
               (r"D:\Users\ron\Downloads\Resume_Ron.pdf", r"D:\Users\ron\Downloads\Resume_Ron.pdf",
                wk(T0 + 900), "https://www.beamjobs.com/resume-builder?session=SECRET123"))
    db.executemany("INSERT INTO downloads_url_chains VALUES (1, ?, ?)", [
        (0, "https://www.beamjobs.com/download?id=7&token=XYZ"),
        (1, "https://cdn.beamjobs.com/files/Resume_Ron.pdf?sig=SIGNED"),
    ])
    db.commit()
    db.close()
    return d / "History"


# ---- small helpers ------------------------------------------------------------
def test_time_conversion():
    assert abs(webkit_to_unix(wk(T0)) - T0) < 1e-3
    assert webkit_to_unix(0) is None


def test_clean_url_drops_secrets_keeps_search_words():
    assert clean_url("https://site.com/reset?token=8f3a&lang=en#x") == "https://site.com/reset"
    assert clean_url("https://www.google.com/search?q=beam+jobs&sca=x") == \
        "https://www.google.com/search?q=beam+jobs"
    assert domain_of("https://www.beamjobs.com/a") == "beamjobs.com"


# ---- reading Chrome's file ------------------------------------------------------
def test_read_history_filters_and_cleans(tmp_path):
    hist = fake_chrome(tmp_path)
    visits, downloads, last_v, last_d = read_history(hist, "Chrome")
    assert last_v == 6 and last_d == 1
    urls = [v.url for v in visits]
    assert "https://ads.example.com/frame" not in urls          # subframe skipped
    assert not any(u.startswith("chrome://") for u in urls)      # internal page skipped
    assert not any("SECRET" in u or "RESET" in u for u in urls)  # tokens dropped
    beam = [v for v in visits if v.domain == "beamjobs.com"]
    assert beam[0].duration == 600
    (dl,) = downloads
    assert dl.url == "https://cdn.beamjobs.com/files/Resume_Ron.pdf"  # last link of the chain
    assert "SIGNED" not in dl.url and "SECRET" not in dl.page_url


def test_incremental_import(tmp_path):
    fake_chrome(tmp_path)
    s = Store(tmp_path / "s.db")
    assert import_all(s, str(tmp_path)) == (4, 1)
    assert import_all(s, str(tmp_path)) == (0, 0)  # nothing new the second time


def test_find_profiles(tmp_path):
    fake_chrome(tmp_path, "Default")
    fake_chrome(tmp_path, "Profile 1")
    assert [(b, p) for b, p, _ in find_profiles(str(tmp_path))] == \
        [("Chrome", "Default"), ("Chrome", "Profile 1")]


# ---- answering questions ----------------------------------------------------------
def test_where_did_i_make_my_resume(tmp_path):
    fake_chrome(tmp_path)
    s = Store(tmp_path / "s.db")
    import_all(s, str(tmp_path))
    hits = s.search_web("resume")
    beam = [h for h in hits if h.domain == "beamjobs.com"][0]
    assert beam.visits == 2 and beam.total_sec == 660
    assert any(h.domain == "google.com" for h in hits)  # the search itself
    assert s.search_web("到港通知")[0].domain == "portal.cma-cgm.com"


def test_where_shows_download_source(tmp_path):
    fake_chrome(tmp_path)
    s = Store(tmp_path / "s.db")
    import_all(s, str(tmp_path))
    s.add_file_events([FileEvent(T0 + 901, "created", r"D:\Users\ron\Downloads\Resume_Ron.pdf"),
                       FileEvent(T0 + 999, "moved", r"D:\Users\ron\Jobs\Resume_Ron.pdf",
                                 src_path=r"D:\Users\ron\Downloads\Resume_Ron.pdf")])
    (trail,) = s.find_files("Resume_Ron")
    ts, url, page = trail.downloaded_from
    assert url == "https://cdn.beamjobs.com/files/Resume_Ron.pdf"
    assert page == "https://www.beamjobs.com/resume-builder"


# ---- fixes after the first real import (2026-11-12) ---------------------------------
def test_login_redirect_pages_are_noise():
    from screenmemory.browser import is_noise_page
    assert is_noise_page("https://auth.cma-cgm.com/as/GnxXdv0BnY/resume/as/authorization.ping",
                         "Submit Form")
    assert is_noise_page("https://example.com/x", "Page Expired")
    assert is_noise_page("https://accounts.google.com/v3/signin/identifier", "Sign in")
    assert not is_noise_page("https://www.beamjobs.com/resume-builder", "Free Resume Builder")


def test_noise_pages_not_imported_and_old_ones_removed(tmp_path):
    from screenmemory.browser import Visit
    hist = fake_chrome(tmp_path)
    db = sqlite3.connect(hist)
    db.execute("INSERT INTO urls VALUES (9, 'https://auth.cma-cgm.com/as/AbC123xYz/resume/as/"
               "authorization.ping', 'Submit Form', 0, 0, 0, 0)")
    db.execute("INSERT INTO visits VALUES (9, 9, ?, 0, 0, 0)", (wk(T0 + 9000),))
    db.commit()
    db.close()
    s = Store(tmp_path / "s.db")
    import_all(s, str(tmp_path))
    assert not any(h.domain == "auth.cma-cgm.com" for h in s.search_web("resume"))
    # Rows imported by an older version (before the filter) can be cleaned up.
    s.add_web_visits([Visit(T0, "Chrome", "https://auth.x.com/as/Q1w2E3r4/resume", "Submit Form",
                            "auth.x.com", 0)])
    assert s.delete_noise_web_visits() == 1
    assert not s.search_web("auth.x.com")


def test_search_with_a_pasted_url(tmp_path):
    fake_chrome(tmp_path)
    s = Store(tmp_path / "s.db")
    import_all(s, str(tmp_path))
    assert s.search_web("https://www.beamjobs.com/")[0].domain == "beamjobs.com"


def test_where_finds_download_even_without_file_events(tmp_path):
    fake_chrome(tmp_path)  # Resume_Ron.pdf downloaded while the recorder was off
    s = Store(tmp_path / "s.db")
    import_all(s, str(tmp_path))
    (trail,) = s.find_files("Resume_Ron")
    assert [e[1] for e in trail.events] == ["downloaded"]
    assert trail.events[0][3] == "https://cdn.beamjobs.com/files/Resume_Ron.pdf"


def test_where_puts_real_activity_before_snapshot_files(tmp_path):
    s = Store(tmp_path / "s.db")
    s.add_file_events([
        FileEvent(100, "snapshot", str(tmp_path / "CHN4061231.pdf")),
        FileEvent(100, "snapshot", str(tmp_path / "old" / "CHN4061231.pdf")),
        FileEvent(50, "created", str(tmp_path / "123.pdf")),  # older, but a real event
    ])
    trails = s.find_files("123")
    assert trails[0].name == "123.pdf"


def test_data_url_never_stores_the_file():
    url = "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,UEsDBAoAAA"
    assert clean_url(url) == "data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert clean_url("data:,hello") == "data:"
    assert clean_url("blob:https://www.cma-cgm.com/3f2a-11aa") == "blob:https://www.cma-cgm.com"


def test_old_rows_get_cleaned_and_drive_letters_match(tmp_path):
    from screenmemory.browser import Download
    s = Store(tmp_path / "s.db")
    # As saved by the previous version: lowercase drive, file contents in the URL.
    s.conn.execute("INSERT INTO web_downloads (ts, browser, target_path, url, page_url, size)"
                   " VALUES (1, 'Chrome', ?, ?, ?, 10)",
                   (r"d:\Users\ron\Downloads\dash.xlsx",
                    "data:application/vnd.ms-excel;base64,SECRETCUSTOMERDATA",
                    "https://www.cma-cgm.com/ebusiness/shipment?token=abc"))
    s.conn.commit()
    assert s.clean_web_downloads() == 1
    target, url, page = s.conn.execute("SELECT target_path, url, page_url FROM web_downloads").fetchone()
    assert target.startswith("D:") and "SECRET" not in url and page.endswith("/shipment")
    # New downloads: Chrome's 'd:' and the file watcher's 'D:' now link up.
    s.add_web_downloads([Download(2, "Chrome", r"d:\x\a.pdf", "https://e.com/a.pdf", "", 1)])
    s.add_file_events([FileEvent(3, "moved", r"D:\y\a.pdf", src_path=r"D:\x\a.pdf")])
    (trail,) = s.find_files("a.pdf")
    assert [e[1] for e in trail.events] == ["downloaded", "moved"]
