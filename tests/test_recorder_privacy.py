"""Recorder boundaries exercised with a fake clock, fake pixels and a private test database."""
from types import SimpleNamespace as NS

from PIL import Image
import pytest

from deskmemory import recorder
from deskmemory.config import Config
from deskmemory.files import FileEvent
from deskmemory.privacy import load_settings, save_settings
from deskmemory.store import Store
from test_capture_timing import Clock, Stop


@pytest.fixture
def loop(tmp_path, monkeypatch):
    from deskmemory import mac_native, timing
    monkeypatch.setattr(timing, "_idle_seconds", lambda: None)  # never consult live input on a fake clock
    monkeypatch.setattr(recorder.jobs, "free_bytes", lambda path: 20_000_000_000)  # stable simulated disk
    monkeypatch.setattr(mac_native, "recording_scale", lambda: 1.0)
    cfg = Config(data_dir=tmp_path, watch_files=False, browser_history=False)
    clock, control = Clock(), recorder.Control()
    monkeypatch.setattr(recorder, "time", clock)
    monkeypatch.setattr(recorder, "system_sensors", lambda me: (lambda: 0, lambda: None, lambda: False))
    monkeypatch.setattr(recorder, "active_window", lambda: ("example.exe", "private title"))
    monkeypatch.setattr(recorder, "visible_windows", lambda: [])
    monkeypatch.setattr(recorder, "is_blank", lambda img: False)
    monkeypatch.setattr(recorder.diagnostics, "record", lambda *a, **kwargs: None)
    monkeypatch.setattr(recorder, "Store", lambda path: Store(path, key=bytes(range(32))))
    state = NS(cfg=cfg, clock=clock, control=control, grabs=0, ocr=0, on_tick=None,
               after_capture=None, during_ocr=None, text="example", lines=[[("example", (0, 0, 5, 5))]])
    class Ticker(Stop):
        def wait(self, timeout=None):
            if state.on_tick:
                state.on_tick()
            return super().wait(timeout)
    def run(seconds=2):
        control.stop = Ticker(clock, clock.t + seconds)
        recorder._record(cfg, None, control)
    state.run = run

    def grab(monitor):
        state.grabs += 1
        if state.after_capture:
            state.after_capture()
        return Image.new("RGB", (40, 20), "white"), 0, 0
    monkeypatch.setattr(recorder, "grab_screen", grab)

    def recognize(*args):
        state.ocr += 1
        if state.during_ocr:
            state.during_ocr()
        return state.text, state.lines
    monkeypatch.setattr(recorder, "MultiOcr", lambda langs: NS(languages=["fake"], recognize_full=recognize))
    state.db = Store(cfg.db_path, key=bytes(range(32)))
    try:
        yield state
    finally:
        state.db.close()


def exclude(loop):
    settings = load_settings(loop.cfg.data_dir)
    settings.exclude_apps = ["example.exe"]
    save_settings(loop.cfg.data_dir, settings)


def quick_pause(loop):
    loop.control.paused.set()
    loop.clock.t += .05
    loop.control.paused.clear()


def assert_private(loop):
    assert loop.db.stats()["captures"] == 0
    assert not list(loop.cfg.data_dir.rglob("*.enc"))
    assert not loop.db.search("example")


def test_pause_reload_before_first_frame(loop):
    loop.control.paused.set()
    def resume():
        exclude(loop)
        loop.control.paused.clear()
        loop.on_tick = None
    loop.on_tick = resume
    loop.run()
    assert loop.grabs == 0
    assert_private(loop)


@pytest.mark.parametrize("when", ["after_capture", "during_ocr"])
def test_rule_changed_during_capture_or_ocr(loop, when):
    setattr(loop, when, lambda: exclude(loop))
    loop.run()
    assert loop.grabs == 1 and loop.ocr == int(when == "during_ocr")
    assert_private(loop)


@pytest.mark.parametrize("when", ["after_capture", "during_ocr"])
def test_even_a_short_pause_discards_pending_frames_and_keeps_each_interval(loop, when):
    setattr(loop, when, lambda: quick_pause(loop))
    loop.run()
    rows = loop.db.conn.execute('SELECT start, "end" FROM pauses').fetchall()
    assert len(rows) == loop.grabs == 2 and all(end > start for start, end in rows)
    assert loop.control.paused.resumed_at == rows[-1][1]
    assert_private(loop)


def test_pause_during_database_write_rolls_back_both_index_and_image(loop, monkeypatch):
    original = Store._index_text
    def write(store, *args):
        original(store, *args)
        quick_pause(loop)
    monkeypatch.setattr(Store, "_index_text", write)
    loop.run()
    assert_private(loop)


def test_retry_static_frame_after_transient_ocr_failure(loop, capsys):
    def transient():
        loop.during_ocr = None
        raise OSError("private title")
    loop.during_ocr = transient
    loop.run(seconds=7)
    assert loop.ocr == 2 and loop.db.stats()["captures"] == 1
    assert "private title" not in capsys.readouterr().out


def test_unreadable_settings_fail_closed(loop):
    def break_settings():
        (loop.cfg.data_dir / "settings.json").write_text("{")
    loop.after_capture = break_settings
    loop.run()
    assert_private(loop)


def test_safe_mode_hides_raw_title_before_store_and_never_logs_it(loop, monkeypatch, capsys):
    settings = load_settings(loop.cfg.data_dir)
    settings.safe_mode = True
    save_settings(loop.cfg.data_dir, settings)
    monkeypatch.setattr(recorder, "active_window", lambda: ("example.exe", "OTP: 456789"))
    loop.text, loop.lines = "your code 456789", []
    seen, original = [], Store.add
    def inspect(store, **kwargs):
        seen.append((kwargs["window_title"], kwargs["text"]))
        return original(store, **kwargs)
    monkeypatch.setattr(Store, "add", inspect)
    loop.run()
    assert len(seen) == 1 and "456789" not in str(seen)
    assert "456789" not in capsys.readouterr().out
    assert not loop.db.search("456789")
    assert loop.db.conn.execute("SELECT window_title,image_path FROM captures").fetchone() == ("OTP: [CODE]", "")


def test_safe_mode_masks_known_regions_before_encryption(loop):
    from deskmemory.crypto import open_image
    settings = load_settings(loop.cfg.data_dir)
    settings.safe_mode = True
    save_settings(loop.cfg.data_dir, settings)
    loop.text = "OTP: 456789"
    loop.lines = [[("OTP:", (0, 2, 10, 7)), ("456789", (16, 2, 12, 7))]]
    loop.run()
    rel, = loop.db.conn.execute("SELECT image_path FROM captures").fetchone()
    with open_image(loop.db.key, loop.cfg.data_dir / rel) as img:
        assert max(img.getpixel((21, 6))) < 20 and min(img.getpixel((3, 3))) > 230
    assert not loop.db.search("456789")


def test_store_hides_repeated_secrets_in_titles_and_copied_index_lines(loop):
    s = loop.db
    args = dict(ts=1, image_path="", dhash="0", app="test", size=(10, 10))
    s.add(**args, window_title="OTP: 456789", text="456789")
    with s.conn:
        s.add_copied(**args, window_title="456789", lines=["OTP: 456789", "456789"])
    assert all("456789" not in title for title, in s.conn.execute("SELECT window_title FROM captures"))
    assert not s.search("456789")
    s.redact_enabled = False
    cid = s.add(**args, window_title="OTP: 456789", text="")
    assert s.search("456789")[0].id == cid
    s.redact_enabled = True
    s.rebuild_text()
    assert not s.search("456789")
    assert "456789" not in s.conn.execute("SELECT window_title FROM captures WHERE id=?", (cid,)).fetchone()[0]


def test_safe_mode_skips_sensitive_paths_and_urls_including_search_words(loop):
    s = loop.db
    assert not s.add_file_events([FileEvent(1, "created", "/test/password=ExampleValue.txt")])
    assert not s.add_web_visits([NS(ts=1, url="https://test.invalid/?q=OTP%3A%20456789",
                                    title="search", browser="test", domain="test.invalid", duration=1)])
    assert s.add_web_downloads([NS(ts=2, target_path="file.pdf", browser="test",
                                   url="https://test.invalid/?q=OTP%3A%20456789", page_url="", size=100)])
    assert s.conn.execute("SELECT url FROM web_downloads").fetchone() == ("",)


def test_resume_after_permission_change_reloads_safe_mode(loop, monkeypatch):
    loop.control.paused.set()
    def resume():
        settings = load_settings(loop.cfg.data_dir)
        settings.safe_mode = True
        save_settings(loop.cfg.data_dir, settings)
        loop.control.paused.clear()
        loop.on_tick = None
    loop.on_tick = resume
    monkeypatch.setattr(recorder, "active_window", lambda: ("example.exe", "OTP: 456789"))
    loop.run()
    assert loop.db.conn.execute("SELECT window_title FROM captures").fetchone() == ("OTP: [CODE]",)


def test_change_of_active_window_during_capture_discards_frame(loop, monkeypatch):
    settings = load_settings(loop.cfg.data_dir)
    settings.exclude_apps = ["other.exe"]
    save_settings(loop.cfg.data_dir, settings)
    def switch():
        monkeypatch.setattr(recorder, "active_window", lambda: ("other.exe", "another window"))
    loop.after_capture = switch
    loop.run()
    assert loop.ocr == 0
    assert_private(loop)


@pytest.mark.parametrize("change", ["closed", "opened", "moved", "covered"])
def test_changed_private_region_during_grab_discards_frame(loop, monkeypatch, change):
    settings = load_settings(loop.cfg.data_dir)
    settings.exclude_apps = ["private.exe"]
    save_settings(loop.cfg.data_dir, settings)
    hidden = ("private.exe", "private", (20, 0, 40, 20), 7)
    before = [] if change == "opened" else [hidden]
    after = {"closed": [], "opened": [hidden],
             "moved": [("private.exe", "private", (15, 0, 35, 20), 7)],
             "covered": [("other.exe", "ok", (20, 0, 40, 20), 9), hidden]}[change]
    monkeypatch.setattr(recorder, "visible_windows", lambda: after if loop.grabs else before)
    loop.run()
    assert loop.grabs == 1 and loop.ocr == 0
    assert_private(loop)


def test_excluded_and_unidentified_app_do_not_reach_ocr(loop, monkeypatch):
    settings = load_settings(loop.cfg.data_dir)
    settings.exclude_apps = ["private.exe"]
    save_settings(loop.cfg.data_dir, settings)
    monkeypatch.setattr(recorder, "active_window", lambda: ("", "unidentified foreground"))
    loop.run()
    assert loop.grabs == 0
    monkeypatch.setattr(recorder, "active_window", lambda: ("example.exe", "public"))
    monkeypatch.setattr(recorder, "visible_windows", lambda: [
        ("private.exe", "private", (10, 0, 20, 20), 7),
        ("", "unidentified", (25, 0, 40, 20), 8)])
    seen = []
    def recognize(image, *_):
        seen.append([image.getpixel((x, 5)) for x in (5, 15, 35)])
        return "public", []
    monkeypatch.setattr(recorder, "MultiOcr", lambda langs: NS(languages=["fake"], recognize_full=recognize))
    loop.run()
    assert seen == [[(255, 255, 255), (0, 0, 0), (0, 0, 0)]]


@pytest.mark.parametrize("case", ["missing", "wrong", "punctuation", "outside", "empty", "repeated"])
def test_uncertain_sensitive_positions_save_only_redacted_text(loop, case):
    settings = load_settings(loop.cfg.data_dir)
    settings.safe_mode = True
    save_settings(loop.cfg.data_dir, settings)
    box = (12, 3, 14, 6)
    first = [("OTP:", (1, 3, 9, 6)), ("123456", box)]
    loop.text = "OTP: 123456\nOTP: 654321"
    loop.lines = [first]
    if case == "wrong":
        loop.lines.append([("OTP:", (1, 12, 9, 6)), ("123456", (12, 12, 14, 6))])
    if case == "repeated":
        loop.text = "OTP: 123456\n123456"
    if case in ("outside", "empty"):
        rect = (60, 60, 10, 4) if case == "outside" else (12, 12, 0, 4)
        loop.lines.append([("OTP:", (1, 12, 9, 6)), ("654321", rect)])
    if case == "punctuation":
        loop.text = "password:demo.tail"
        loop.lines = [[(w, (i * 7, 3, 6, 6)) for i, w in enumerate(["password", ":", "demo", ".", "tail"])]]
    loop.run()
    assert loop.db.conn.execute("SELECT image_path FROM captures").fetchall() == [("",)]
    assert not list(loop.cfg.data_dir.rglob("*.enc"))
    assert not any(loop.db.search(s) for s in ("123456", "654321", "demo", "tail"))


def test_frame_released_before_idle_wait(loop, monkeypatch):
    import gc
    import weakref
    refs = []
    grab = recorder.grab_screen
    def tracked(monitor):
        image, x, y = grab(monitor)
        refs.append(weakref.ref(image))
        return image, x, y
    def idle():
        gc.collect()
        assert refs and all(ref() is None for ref in refs)
    monkeypatch.setattr(recorder, "grab_screen", tracked)
    loop.on_tick = idle
    loop.run()


def test_same_timestamp_does_not_overwrite_a_previous_capture(loop):
    a = recorder.save_image(Image.new("RGB", (40, 20), "white"), loop.cfg, 1800000000, loop.db.key)
    b = recorder.save_image(Image.new("RGB", (40, 20), "red"), loop.cfg, 1800000000, loop.db.key)
    assert a != b and (loop.cfg.data_dir / a).is_file() and (loop.cfg.data_dir / b).is_file()


def test_file_and_browser_collectors_receive_same_permission_and_control(loop, monkeypatch):
    from deskmemory import consent
    consent.configure(loop.cfg.data_dir, True)
    loop.cfg.watch_files = loop.cfg.browser_history = True
    loop.cfg.watch_roots = (str(loop.cfg.data_dir),)
    started = []
    monkeypatch.setattr(recorder, "find_profiles", lambda: [("Synthetic", "Default", None)])
    for cls in (recorder.FileWatcher, recorder.BrowserWatcher):
        monkeypatch.setattr(cls, "start", lambda watcher: started.append(watcher))
        monkeypatch.setattr(cls, "stop", lambda watcher: None)
    gate = consent.RecordingGate(loop.cfg.data_dir, loop.control, loop.run)
    gate.refresh()
    assert len(started) == 2
    assert all(w.control is loop.control and w.since == consent.since(loop.cfg.data_dir) > 0 for w in started)
    assert loop.control.paused.resumed_at == 0  # restarting an already-authorized recorder


def test_standalone_record_without_consent_never_backfills_old_visits(loop, monkeypatch):
    from deskmemory import consent
    loop.cfg.watch_files = loop.cfg.browser_history = True
    loop.cfg.watch_roots = (str(loop.cfg.data_dir),)
    started = []
    monkeypatch.setattr(recorder, "find_profiles", lambda: [("Synthetic", "Default", None)])
    for cls in (recorder.FileWatcher, recorder.BrowserWatcher):
        monkeypatch.setattr(cls, "start", lambda watcher: started.append(watcher))
        monkeypatch.setattr(cls, "stop", lambda watcher: None)
    when = loop.clock.time()
    loop.run()
    assert len(started) == 2
    assert all(w.since >= when for w in started)
    assert consent.choice(loop.cfg.data_dir) is None


def test_mac_permission_backoff_and_recovery(loop, monkeypatch):
    from deskmemory.mac_native import ScreenAccessRequired
    calls, reports, statuses = [], [], []
    monkeypatch.setattr(recorder.diagnostics, "record", lambda *args: reports.append(args))

    def unavailable():
        calls.append(loop.clock.t)
        if len(calls) == 1:
            raise ScreenAccessRequired()

    loop.after_capture = unavailable
    loop.on_tick = lambda: statuses.append(loop.control.status)
    loop.run(46)
    assert len(calls) >= 2 and calls[1] - calls[0] >= 30
    assert any("Screen Recording" in status for status in statuses)
    assert loop.ocr and not reports


@pytest.mark.parametrize("after", [False, True])
def test_mac_protected_desktop_before_or_after_grab(loop, monkeypatch, after):
    from deskmemory import mac_native
    reports = []
    monkeypatch.setattr(recorder.diagnostics, "record", lambda *args: reports.append(args))
    monkeypatch.setattr(mac_native, "_window_list", lambda: [
        {"kCGWindowOwnerName": "SecurityAgent"}] if not after or loop.grabs else [])
    monkeypatch.setattr(recorder, "visible_windows", mac_native.visible_windows)
    loop.run(3)
    assert loop.grabs == int(after)
    assert not reports and not loop.ocr
    assert_private(loop)


@pytest.mark.parametrize("error", [PermissionError(), RuntimeError("Protected desktop")])
def test_unrelated_capture_errors_still_reported(loop, monkeypatch, error):
    reports = []
    monkeypatch.setattr(recorder.diagnostics, "record", lambda *args: reports.append(args))

    def unexpected():
        raise error

    loop.after_capture = unexpected
    loop.run(2)
    assert reports and reports[0][1:] == ("capture", error)
    assert_private(loop)
