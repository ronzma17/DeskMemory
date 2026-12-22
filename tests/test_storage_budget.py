from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from deskmemory import budget
from deskmemory.privacy import Settings


def test_new_defaults_and_explicit_compact_budget():
    s = Settings()
    assert s.smart_storage
    assert (s.recent_budget_mb, s.key_budget_mb, s.storage_limit_gb) == (400, 25, 25)
    assert budget.project(s, every=1) == dict(
        effective_key_mb=25, projected_gb=16.285, budget_warning=False)
    small = replace(s, recent_budget_mb=400, key_budget_mb=20, storage_limit_gb=15)
    assert budget.project(small, every=1) == dict(
        effective_key_mb=20, projected_gb=14.5, budget_warning=False)


def test_projection_uses_cleanup_peak_and_avoids_double_counting():
    s = Settings(recent_budget_mb=650, key_budget_mb=40, smart_storage=True)
    assert budget.project(s, every=1) == dict(
        effective_key_mb=40, projected_gb=23.64, budget_warning=False)
    assert budget.project(s, every=7) == dict(
        effective_key_mb=33, projected_gb=24.843, budget_warning=True)
    # A larger-than-modeled database replaces the reserve, rather than adding to it.
    high = budget.project(s, every=1, db_bytes=5_220_000_000)
    assert high["effective_key_mb"] == 35
    assert high["projected_gb"] == 24.915
    assert high["budget_warning"]
    assert budget.project(s, every=1, other_bytes=5_220_000_000)["effective_key_mb"] == 34
    assert s.key_budget_mb == 40 and s.keep_screenshots_days == 7


def test_soft_limit_is_optional_and_does_not_zero_out_an_impossible_budget():
    s = Settings(recent_budget_mb=650, key_budget_mb=40, smart_storage=True, storage_limit_gb=15, keep_screenshots_days=30)
    limited = budget.project(s, every=1)
    assert limited["budget_warning"] and limited["projected_gb"] > 15
    assert limited["effective_key_mb"] == 30
    off = budget.project(replace(s, storage_limit_gb=0), every=1)
    assert not off["budget_warning"] and off["effective_key_mb"] == 40
    assert budget.project(Settings(smart_storage=False), every=1)["projected_gb"] is None


def test_permanent_disabled_or_short_retention():
    s = Settings(recent_budget_mb=650, key_budget_mb=40, smart_storage=True)
    permanent = budget.project(replace(s, keep_screenshots_days=0), every=1)
    assert permanent["projected_gb"] == 241.41 and permanent["budget_warning"]
    assert permanent == budget.project(s, every=0)
    assert budget.project(replace(s, keep_keyframes_days=0), every=1) == budget.project(s, every=1)
    # 7+1 days of recent pictures and 30-7 days of key images.
    for shorter in [replace(s, keep_keyframes_days=30), replace(s, keep_text_days=30)]:
        assert budget.project(shorter, every=1)["projected_gb"] == 10.28


def test_store_projection_uses_only_db_wal_and_non_shot_overhead(tmp_path, monkeypatch):
    import shutil
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage._replace(free=20_000_000_000))
    s = Settings(recent_budget_mb=650, key_budget_mb=40, smart_storage=True)
    store = SimpleNamespace(db_path=tmp_path / "test.db")
    monkeypatch.setattr(budget, "DB_RESERVE", 4096)
    monkeypatch.setattr(budget, "OTHER_RESERVE", 4096)
    for name in ["test.db", "test.db-wal", "clipboard.db", "uploads/1.enc",
                 "uploads/incomplete.tmp", "shots/2026-12-20/1.jpg.enc"]:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"test")
    original = budget.os.scandir
    scanned = []

    def scan(path):
        scanned.append(path)
        return original(path)

    monkeypatch.setattr(budget.os, "scandir", scan)
    result = budget.project_for_store(store, tmp_path, s, every=1)
    assert result == budget.project(s, every=1, db_bytes=8192, other_bytes=8192)
    assert set(scanned) == {tmp_path, tmp_path / "uploads"}


def test_recent_usage_counts_only_recorded_encrypted_files(tmp_path, monkeypatch):
    ts = datetime(2026, 12, 20, 16, 0).timestamp()
    monkeypatch.setattr(budget.time, "time", lambda: ts)
    assert budget.recent_today(tmp_path) == 0
    day = tmp_path / "shots" / "2026-12-20"
    day.mkdir(parents=True)
    for name in ["a.webp.enc", "b.avif.enc", "m2-c.jpg.enc", "sn_manual.jpg.enc",
                 "m2-up_upload.jpg.enc", "up_upload.jpg.enc", "d.thumb.webp.enc",
                 "e.thumb.jpg.enc", "f.thumb.avif.enc", "g.dmr.enc", "h.thumb.dmr.enc", "write.jpg.enc.tmp", "other.enc"]:
        (day / name).write_bytes(b"x" * 4096)
    (day / "folder.jpg.enc").mkdir()
    assert budget.recent_today(tmp_path) == 4 * 4096
    assert budget.allocated(day / "missing.jpg.enc") == 0
    assert budget.allocated(day / "folder.jpg.enc") == 0


def test_recent_cache_after_write_rollover_reset_and_external_deletes(tmp_path, monkeypatch):
    t = datetime(2026, 12, 20, 23, 59).timestamp()
    clock = [1000.]
    monkeypatch.setattr(budget.time, "monotonic", lambda: clock[0])
    counter = budget.RecentBudget()
    day = tmp_path / "shots" / "2026-12-20"
    day.mkdir(parents=True)
    (day / "a.webp.enc").write_bytes(b"a")
    counter.observe(tmp_path, t, 1)   # first call after save must not count the file twice
    assert counter.used(tmp_path, t) == 4096
    p = day / "b.avif.enc"
    p.write_bytes(b"b" * 4097)
    assert budget.allocated(p) == 8192
    counter.observe(tmp_path, t, 4097)
    assert counter.used(tmp_path, t) == 12288
    p.unlink()
    assert counter.used(tmp_path, t) == 12288  # a cache hit, no directory scan
    clock[0] += 601
    assert counter.used(tmp_path, t) == 4096
    assert counter.used(tmp_path, t + 120) == 0
    assert counter.used(tmp_path, t) == 4096
    assert counter.used(tmp_path / "other", t) == 0
    assert counter.used(tmp_path, t) == 4096
    (day / "a.webp.enc").unlink()
    counter.reset()
    assert counter.used(tmp_path, t) == 0


def test_linked_files_and_directories_are_not_counted(tmp_path):
    ts = datetime(2026, 12, 20).timestamp()
    shots = tmp_path / "shots"
    day = shots / "2026-12-20"
    day.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    p = outside / "foreign.jpg.enc"
    p.write_bytes(b"private")
    try:
        (day / "link.jpg.enc").symlink_to(p)
        (shots / "2026-12-21").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This account cannot create symlinks")
    assert budget.allocated(day / "link.jpg.enc") == 0
    assert budget.RecentBudget().used(tmp_path, ts) == 0
    assert budget.RecentBudget().used(tmp_path, ts + 86400) == 0


@pytest.mark.parametrize(("gb", "recent", "keys"), [(20, 400, 25), (6, 350, 25), (3, 300, 20)])
def test_disk_pressure_caps_are_transient_and_never_raise_user_choices(gb, recent, keys):
    prefs = Settings(smart_storage=True)
    adjusted = budget.pressure_adjusted(prefs, gb * budget.GB)
    assert (adjusted.recent_budget_mb, adjusted.key_budget_mb) == (recent, keys)
    assert (prefs.recent_budget_mb, prefs.key_budget_mb) == (400, 25)
    low = replace(prefs, recent_budget_mb=300, key_budget_mb=20)
    assert budget.pressure_adjusted(low, gb * budget.GB) == low
    assert budget.pressure_adjusted(prefs, None) == prefs
    legacy = Settings(smart_storage=False)
    assert budget.pressure_adjusted(legacy, gb * budget.GB) == legacy


def year(days, cleaned=(), *, today=date(2026, 12, 22), first=None, every=7, db=0, **more):
    s = Settings(smart_storage=True)
    names = {(today - timedelta(days=n)).isoformat(): size for n, size in days.items()}
    first = datetime.combine(today - timedelta(days=max(days, default=0) if first is None else first), datetime.min.time()).timestamp()
    return budget.likely_year(names, {(today - timedelta(days=n)).isoformat() for n in cleaned}, s, first=first, every=every, key_mb=25,
                              db_bytes=db, now=datetime.combine(today, datetime.min.time()).timestamp() + 50_000, **more)


def test_the_year_goes_by_what_the_days_really_take():
    """12-22: Settings told everybody 18.5 GB, the sum of all limits. Nobody reaches them."""
    MB, GB = budget.MB, budget.GB
    assert year({0: 90 * MB, 1: 90 * MB, 2: 90 * MB}) is None                       # today is not over: two whole days are too few
    assert year({n: 90 * MB for n in range(1, 9)}, every=0) is None                 # without clean-up it only grows
    # Office hours, five days a week for four weeks. 150 MB a day, 20 MB of it stay, 3 MB of text a day.
    week = [n for n in range(1, 29) if (date(2026, 12, 22) - timedelta(days=n)).weekday() < 5]
    days = {n: 20 * MB if n > 12 else 150 * MB for n in week}
    got = year(days, [n for n in week if n > 12], db=3 * MB * len(week), first=28)
    assert got == pytest.approx(5 / 7 * (14 * 150 + 351 * 20 + 365 * 3) * MB, rel=.01) and 7 * GB < got < 8 * GB
    # Every day of the week, nothing cleaned yet: the limit is what will be kept, or less if there is less.
    assert year({n: 300 * MB for n in range(1, 29)}) == pytest.approx((14 * 300 + 351 * 25) * MB, rel=.01)
    assert year({n: 10 * MB for n in range(1, 29)}, other_bytes=GB) == pytest.approx(3650 * MB + GB, rel=.01)


def test_the_text_of_a_busy_autumn_is_not_expected_every_month():
    MB = budget.MB
    days = {n: 100 * MB for n in range(1, 29)}
    pictures = (14 * 100 + 351 * 25) * MB
    assert year(days, db=280 * MB) == pytest.approx(pictures + 365 * 10 * MB, rel=.01)
    # 20,000 records in the database, 1,400 of them from the last two weeks: 100 a day, 14 KB each.
    assert year(days, db=280 * MB, records=(20_000, 1_400)) == pytest.approx(pictures + 365 * 1.4 * MB, rel=.01)


def test_the_first_days_are_not_taken_for_the_whole_year():
    MB = budget.MB
    # Three days in a row are no proof of 365 a year, and somebody who comes by once a week is not there every day.
    assert year({1: 100 * MB, 2: 100 * MB, 3: 100 * MB}) == pytest.approx(.81 * (14 * 100 + 351 * 25) * MB, rel=.03)
    assert year({n: 100 * MB for n in (3, 10, 17, 24)}, first=60) == pytest.approx(.19 * (14 * 100 + 351 * 25) * MB, rel=.03)
    # Folders that are no days, and the days of a clock that ran ahead, don't count.
    assert budget.likely_year({"2026-12-30": 9, "thumbs": 9, "": 9}, set(), Settings(), first=None, every=7, key_mb=25, db_bytes=0,
                              now=datetime(2026, 12, 22).timestamp()) is None
