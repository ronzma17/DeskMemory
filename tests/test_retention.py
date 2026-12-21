import io

from PIL import Image

from deskmemory import retention
from deskmemory.crypto import open_image, write_encrypted
from deskmemory.privacy import Settings, load_settings, save_settings
from deskmemory.store import Store

KEY = bytes(range(32))
DAY = 86400
NOW = 1_800_000_000.0


def shot(tmp_path, s, ts, app="excel.exe", title="Book1", text="Container CMAU1234567"):
    rel = f"shots/d/{int(ts)}.jpg.enc"
    (tmp_path / "shots" / "d").mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), "white").save(buf, "JPEG")
    write_encrypted(KEY, tmp_path / rel, buf.getvalue())
    return s.add(ts=ts, image_path=rel, dhash="0", app=app, window_title=title,
                 size=(1920, 1080), text=text)


def paths(s):
    return dict(s.conn.execute("SELECT id, image_path FROM captures"))


def test_recent_screenshots_are_untouched(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    a = shot(tmp_path, s, NOW - 1 * DAY)
    retention.run(s, tmp_path, Settings(), now=NOW)
    assert paths(s)[a].endswith(".jpg.enc") and ".thumb." not in paths(s)[a]


def test_old_screenshots_become_key_or_text_only(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    t = NOW - 10 * DAY
    first = shot(tmp_path, s, t)                         # new window -> key screenshot
    same = shot(tmp_path, s, t + 60)                     # same window, 1 min later -> dropped
    later = shot(tmp_path, s, t + 11 * 60)               # same window, 11 min later -> key
    other = shot(tmp_path, s, t + 12 * 60, app="chrome.exe", title="Gmail")  # new window -> key
    back = shot(tmp_path, s, t + 13 * 60)                # switched back, 2 min after -> dropped
    r = retention.run(s, tmp_path, Settings(smart_storage=False), now=NOW)
    p = paths(s)
    assert ".thumb." in p[first] and ".thumb." in p[later] and ".thumb." in p[other]
    assert p[same] == "" and p[back] == ""
    assert r["keyframes"] == 3 and r["dropped"] == 2
    assert open_image(KEY, tmp_path / p[first]).width == 1600   # default keyframe_width (12-04)
    assert len(list((tmp_path / "shots").rglob("*.jpg.enc"))) == 3   # only the 3 small ones
    assert s.search("CMAU1234567")                       # text is still searchable


def test_key_screenshots_and_text_expire_too(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    old_key = shot(tmp_path, s, NOW - 400 * DAY)
    ancient = shot(tmp_path, s, NOW - 2000 * DAY, text="Ancient invoice AIC0001")
    st = Settings(keep_keyframes_days=365, keep_text_days=1825)
    retention.run(s, tmp_path, st, now=NOW)                   # first pass: become key shots
    retention.run(s, tmp_path, st, now=NOW)                   # (old_key is > 365 days)
    p = paths(s)
    assert p[old_key] == ""
    assert ancient not in p and not s.search("AIC0001")       # past 5 years: gone entirely
    assert not list((tmp_path / "shots").rglob("*.enc"))


def test_zero_means_forever(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    a = shot(tmp_path, s, NOW - 3000 * DAY)
    keep_all = Settings(keep_screenshots_days=0, keep_keyframes_days=0, keep_text_days=0)
    assert retention.make_plan(s, tmp_path, keep_all, now=NOW).empty()
    retention.run(s, tmp_path, keep_all, now=NOW)
    assert paths(s)[a].endswith(".jpg.enc")


def test_keep_settings_saved(tmp_path):
    save_settings(tmp_path, Settings(keep_screenshots_days=30, keep_text_days=0))
    s = load_settings(tmp_path)
    assert (s.keep_screenshots_days, s.keep_keyframes_days, s.keep_text_days) == (30, 1825, 0)
    save_settings(tmp_path, Settings(keep_keyframes_days=365, keep_text_days=1825))   # chosen: kept
    s = load_settings(tmp_path)
    assert (s.keep_keyframes_days, s.keep_text_days) == (365, 1825)


def test_old_defaults_move_to_new(tmp_path):
    import json
    from deskmemory.privacy import settings_path
    settings_path(tmp_path).write_text(json.dumps({"keep_keyframes_days": 365, "keep_text_days": 1825}))
    s = load_settings(tmp_path)
    assert (s.keep_keyframes_days, s.keep_text_days) == (1825, 0)


def test_key_screenshot_width_is_a_setting(tmp_path):
    from deskmemory.privacy import load_settings, save_settings
    s = Store(tmp_path / "t.db", KEY)
    a = shot(tmp_path, s, NOW - 10 * DAY)
    st = Settings()
    st.keyframe_width = 960
    save_settings(tmp_path, st)
    legacy = load_settings(tmp_path)
    legacy.smart_storage = False  # only legacy JPEG processing can resize
    retention.run(s, tmp_path, legacy, now=NOW)
    assert open_image(KEY, tmp_path / paths(s)[a]).width == 960
    assert retention.thumb_estimate(640) == retention.THUMB_ESTIMATE
    assert 2.5 < retention.thumb_estimate(1280) / retention.THUMB_ESTIMATE < 3.5


def test_manual_clean_does_not_block_readers_or_discard_new_favorites(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from deskmemory.web import Api
    from deskmemory import favs

    s = Store(tmp_path / "screenmemory.db", KEY, threads=True)
    cid = shot(tmp_path, s, DAY)
    other = shot(tmp_path, s, DAY * 2)
    api = Api(s, tmp_path)
    choice = {**api.storage_plan()["choices"][-1], "smart_storage": True}
    start, release = threading.Event(), threading.Event()
    original = retention.make_keyframe

    def slow(*args):
        start.set()
        assert release.wait(10)
        return original(*args)

    monkeypatch.setattr(retention, "make_keyframe", slow)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(api.storage_clean, choice)
            try:
                assert start.wait(5)
                state = api.clean_status()
                assert state["running"] and state["done"] == 0 and state["total"] == 2
                assert api.storage_clean(choice) == {"error": "busy", "busy_with": "clean"}
                assert s.lock.acquire(timeout=1)
                try:
                    favs.set_fav(s, cid, True)
                finally:
                    s.lock.release()
            finally:
                release.set()
            result = task.result(timeout=10)
        assert result["keyframes"] == 1
        assert not api.clean_status()["running"]
        assert paths(s)[cid] == f"shots/d/{DAY}.jpg.enc"
        assert retention.is_keyframe_path(paths(s)[other])
        assert (tmp_path / paths(s)[cid]).exists()
        assert not (tmp_path / f"shots/d/{DAY}.thumb.jpg.enc").exists()
    finally:
        s.close()
