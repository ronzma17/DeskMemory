"""End-to-end smart storage using encrypted test databases and artificial screens."""
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

import pytest
from PIL import Image

from deskmemory import budget, crypto, favs, packs, privacy, recorder, retention, uploads
from deskmemory.config import Config
from deskmemory.store import Store
from deskmemory.web import Api, WebUI

KEY = bytes(range(32))
TODAY = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
OLD = TODAY - timedelta(days=12)
SMART = privacy.Settings(smart_storage=True)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(crypto, "_unprotect", lambda _: KEY)
    (tmp_path / crypto.KEY_FILE).write_bytes(KEY)
    store = Store(tmp_path / "screenmemory.db", KEY, threads=True)
    try:
        yield Api(store, tmp_path)
    finally:
        store.close()


def shot(api, name="one", *, at=OLD, fmt="WEBP", title="Budget"):
    suffix = {"JPEG": "jpg", "WEBP": "webp", "AVIF": "avif"}[fmt]
    rel = f"shots/{at.date()}/{name}.{suffix}.enc"
    buf = io.BytesIO()
    picture = Image.new("RGB", (2500, 120), "white")
    picture.paste("blue", (444, 47, 445, 75))
    picture.save(buf, fmt)
    crypto.write_encrypted(KEY, api.data_dir / rel, buf.getvalue())
    cid = api.store.add(ts=at.timestamp(), image_path=rel, dhash="0", app="Calc",
                        window_title=title, size=picture.size, text="Total ABC009901 $155.12")
    return cid, rel, buf.getvalue()


def paths(api):
    return dict(api.store.conn.execute("SELECT id, image_path FROM captures"))


@pytest.mark.parametrize("fmt,ext", [("JPEG", "native.jpg"), ("WEBP", "webp"), ("AVIF", "avif")])
def test_key_image_preserves_native_bytes_and_dimensions(api, fmt, ext, monkeypatch):
    cid, rel, data = shot(api, fmt=fmt)
    root = api.data_dir
    old = (root / rel).read_bytes()
    plan = retention.make_plan(api.store, root, SMART)
    assert plan.to_keyframe == [(cid, rel)] and plan.bytes_now == plan.bytes_kept == len(old)
    r = retention.apply_plan(api.store, root, plan)
    assert r["bytes_after"] == r["bytes_before"] and not (root / rel).exists()
    saved = root / paths(api)[cid]
    assert saved.name == "one.thumb." + ext + ".enc"
    assert saved.read_bytes() == old and api.image(cid) == data
    assert not packs._uses_small_copy(paths(api)[cid])
    assert retention.make_plan(api.store, root, privacy.Settings()).empty()
    assert crypto.open_image(KEY, saved).size == (2500, 120)
    assert Image.open(io.BytesIO(api.thumb(cid, 240))).width == 240
    monkeypatch.setattr(Path, "home", lambda: root)
    monkeypatch.setattr("deskmemory.osopen.reveal", lambda *_: None)
    export = Path(api.save_capture({"id": cid})["path"])
    assert export.suffix == "." + ext.split(".")[-1] and export.read_bytes() == data


def test_day_limit_across_partial_cleanups_and_midnight(api, monkeypatch):
    cutoff = (TODAY - timedelta(days=7)).replace(hour=14)
    now = cutoff.timestamp() + 7 * retention.DAY
    a = shot(api, "early", at=cutoff - timedelta(hours=5))[0]
    b = shot(api, "late", at=cutoff + timedelta(hours=2), title="Invoice")[0]
    c = shot(api, "next", at=cutoff + timedelta(hours=13), title="Report")[0]
    monkeypatch.setattr(budget, "allocated", lambda path: 28_000_000)
    retention.run(api.store, api.data_dir, SMART, now=now)
    assert retention.is_keyframe_path(paths(api)[a])
    assert paths(api)[b].endswith("late.webp.enc")
    retention.run(api.store, api.data_dir, SMART, now=now + 2 * retention.DAY)
    assert paths(api)[b] == "" and retention.is_keyframe_path(paths(api)[c])
    assert api.search("ABC009901")["hits"]


def test_expiring_keys_release_budget(api, monkeypatch):
    cutoff = TODAY - timedelta(days=365)
    key = shot(api, "earlier.thumb", at=cutoff - timedelta(hours=2))[0]
    recent = shot(api, "later", at=cutoff + timedelta(hours=3))[0]
    monkeypatch.setattr(budget, "allocated", lambda path: 30_000_000)
    s = privacy.Settings(smart_storage=True, keep_keyframes_days=365)
    retention.run(api.store, api.data_dir, s, now=cutoff.timestamp() + retention.DAY * 365)
    assert paths(api)[key] == "" and retention.is_keyframe_path(paths(api)[recent])


@pytest.fixture
def day_of_25_mb(monkeypatch):
    monkeypatch.setattr(budget, "project_for_store", lambda *args: {"effective_key_mb": 25})      # on any disk


def test_an_evening_from_another_computer_keeps_a_few_pictures(api, day_of_25_mb, monkeypatch):
    """12-25: two computers' memories in one day. The key pictures of the first had used up the budget,
    and nothing was left of the evening on the other one."""
    monkeypatch.setattr(budget, "allocated", lambda path: 2_600_000 if path.name.startswith("desk") else 550_000)
    for i in range(12):
        shot(api, f"desk-{i}", at=OLD - timedelta(minutes=17 * i), title=f"Plan {i}")
    retention.run(api.store, api.data_dir, SMART)
    before = {cid for cid, rel in paths(api).items() if rel}
    assert len(before) == 9                                   # 23.4 of 25 MB
    evening = {}
    for i in range(60):
        at = OLD + timedelta(hours=6, minutes=3 * i)
        evening[shot(api, f"laptop-{i}", at=at, title=f"Trip {i}")[0]] = int(at.timestamp() // 1800)
    retention.run(api.store, api.data_dir, SMART)
    after = paths(api)
    kept = {cid for cid in evening if after[cid]}
    assert {evening[cid] for cid in kept} == set(evening.values())      # something of every half hour
    assert 9 <= len(kept) <= 12 and all(retention.is_keyframe_path(after[cid]) for cid in kept)
    assert before < {cid for cid, rel in after.items() if rel}          # and the first one's all stay
    assert len(api.store.conn.execute("SELECT 1 FROM captures").fetchall()) == 72
    retention.run(api.store, api.data_dir, SMART)
    assert paths(api) == after                                # the next clean-ups neither add nor remove


def test_pictures_of_a_covered_half_hour_do_not_get_more(api, day_of_25_mb, monkeypatch):
    monkeypatch.setattr(budget, "allocated", lambda path: 5_000_000 if path.name.startswith("desk") else 550_000)
    for i in range(5):
        shot(api, f"desk-{i}", at=OLD + timedelta(minutes=30 * i), title=f"Plan {i}")
    retention.run(api.store, api.data_dir, SMART)
    assert all(retention.is_keyframe_path(rel) for rel in paths(api).values())           # 25 of 25 MB
    same = {shot(api, f"laptop-{i}", at=OLD + timedelta(minutes=5 + 10 * i), title=f"Trip {i}")[0] for i in range(14)}
    assert {cid for cid, _ in retention.make_plan(api.store, api.data_dir, SMART).to_drop} == same


def test_what_another_computer_adds_to_a_day_is_limited(api, day_of_25_mb, monkeypatch):
    size = {"desk": 25_000_000, "laptop": 1_900_000, "huge": 11_000_000}
    monkeypatch.setattr(budget, "allocated", lambda path: size[path.name.split("-")[0]])
    shot(api, "desk-0", at=OLD - timedelta(hours=3))
    retention.run(api.store, api.data_dir, SMART)
    for i in range(20):
        shot(api, f"laptop-{i}", at=OLD + timedelta(minutes=30 * i), title=f"Trip {i}")
    shot(api, "huge-0", at=OLD + timedelta(hours=10, minutes=30), title="Map")
    plan = retention.make_plan(api.store, api.data_dir, SMART)
    assert len(plan.to_keyframe) == 5 and len(plan.to_drop) == 16       # 9.5 MB: at most 10 more than the 25


def test_stale_plan_preserves_favorites_kept_and_reassigned_images(api):
    first, one, _ = shot(api)
    second, two, _ = shot(api, "two")
    last, three, _ = shot(api, "three")
    fourth, four, _ = shot(api, "other")
    plan = retention.Plan(smart=True, to_keyframe=[(first, one)], to_drop=[(second, two), (last, three)],
                          old_captures=[first, second])
    favs.set_fav(api.store, first, True)
    uploads.keep_shots(api.store, [second])
    with api.store.conn:
        api.store.conn.execute("UPDATE captures SET image_path=? WHERE id=?", (four, last))
    r = retention.apply_plan(api.store, api.data_dir, plan)
    assert not any(r.values())
    assert paths(api) == {first: one, second: two, last: four, fourth: four}
    assert all((api.data_dir / rel).exists() for rel in (one, two, three, four))


def test_rollback_and_colliding_destination(api):
    cid, rel, data = shot(api)
    root = api.data_dir
    collision = (root / rel).with_name("one.thumb.webp.enc")
    collision.write_bytes(b"unrelated")
    plan = retention.make_plan(api.store, root, SMART)
    api.store.conn.execute("CREATE TRIGGER fail BEFORE UPDATE ON captures BEGIN SELECT RAISE(ABORT,'fail'); END")
    with pytest.raises(Exception, match="fail"):
        retention.apply_plan(api.store, root, plan)
    assert paths(api)[cid] == rel and api.image(cid) == data
    assert collision.read_bytes() == b"unrelated" and len(list(collision.parent.iterdir())) == 2
    assert not packs.missing(api.store, root)
    api.store.conn.execute("DROP TRIGGER fail")
    retention.apply_plan(api.store, root, plan)
    assert collision.read_bytes() == b"unrelated" and api.image(cid) == data
    assert set(packs.missing(api.store, root)) == {paths(api)[cid]}


def test_truncated_picture_stops_cleanup_before_drop(api):
    cid, rel, _ = shot(api)
    other, rel2, _ = shot(api, "other")
    (api.data_dir / rel).write_bytes(b"broken")
    plan = retention.Plan(smart=True, to_keyframe=[(cid, rel)], to_drop=[(other, rel2)])
    with pytest.raises(Exception):
        retention.apply_plan(api.store, api.data_dir, plan)
    assert paths(api) == {cid: rel, other: rel2}
    assert (api.data_dir / rel2).exists()


def _disk_free(monkeypatch, free):
    import shutil
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage._replace(total=usage.used + free, free=free))


@pytest.mark.parametrize("free,days", [(0, 1), (15 * budget.GB - 1, 1), (15 * budget.GB, 3),
                                       (50 * budget.GB - 1, 3), (50 * budget.GB, 7)])
def test_storage_schedule_matches_recommendation_and_next_date(api, monkeypatch, free, days):
    _disk_free(monkeypatch, free)
    state = api.storage()
    assert state["every_auto"] is True
    assert state["every"] == state["recommended_every"] == days
    last = float(api.store.get_meta(retention.LAST_AUTO))
    assert state["tidy_next"] == last + days * retention.DAY
    retention.fit_to_disk(api.store, api.data_dir)
    assert not retention.auto_due(api.store, now=state["tidy_next"] - 1)
    assert retention.auto_due(api.store, now=state["tidy_next"] + 1)


def test_fixed_schedule_and_return_to_auto_with_disk_failure(api, monkeypatch):
    import shutil
    _disk_free(monkeypatch, 20 * budget.GB)
    fixed = api.storage_settings({"every": 7})
    assert not fixed["every_auto"] and fixed["every"] == 7 and fixed["recommended_every"] == 3
    for patch in ({"every_auto": False}, {"every_auto": 1}, {"every_auto": True, "every": 14}):
        with pytest.raises(ValueError):
            api.storage_settings({**patch, "keep_shots": 3})
    assert api._settings().keep_screenshots_days == 7
    assert api.storage_auto({"on": False})["tidy_next"] == 0
    assert not api.storage_auto({"on": True})["every_auto"]
    auto = api.storage_settings({"every_auto": True})
    assert auto["every_auto"] and auto["every"] == 3 and auto["recommended_every"] == 3
    retention.fit_to_disk(api.store, api.data_dir)

    def unavailable(path):
        raise OSError("disk unavailable")

    monkeypatch.setattr(shutil, "disk_usage", unavailable)
    retention.fit_to_disk(api.store, api.data_dir)
    api._storage = None
    unknown = api.storage()
    assert unknown["recommended_every"] is None and unknown["every_auto"] and unknown["every"] == 3


def test_storage_controls_preserve_retention_and_user_cadence(api, monkeypatch):
    _disk_free(monkeypatch, 80 * budget.GB)
    retention.default_on(api.store)
    on = api.storage()
    assert on["smart_storage"]
    assert (on["every"], on["keep_shots"], on["keep_keys"], on["keep_text"]) == (7, 7, 1825, 0)
    assert not on["storage_over_target"]
    path = privacy.settings_path(api.data_dir)
    assert not privacy.STORAGE_PREFS.keys() & json.loads(path.read_text("utf8")).keys()

    api.storage_settings({"every": 3, "keep_shots": 14, "keep_keys": 1095, "keep_text": 365})
    api.set_settings({"capture_every": 10})
    api.storage_auto({"on": False})
    cid, rel, raw = shot(api, fmt="JPEG")
    old = dict(json.loads(path.read_text("utf8")), smart_storage=False, storage_limit_gb=15,
               recent_budget_mb=650, key_budget_mb=40)
    path.write_text(json.dumps(old), encoding="utf8")
    s = api._settings()
    assert (s.smart_storage, s.storage_limit_gb, s.recent_budget_mb, s.key_budget_mb) == (True, 25, 400, 25)
    assert s.capture_every == 10
    manual = api.storage_settings({"warn_low": False})
    assert not manual["tidy"]
    assert (manual["every"], manual["keep_shots"], manual["keep_keys"], manual["keep_text"]) == (3, 14, 1095, 365)
    assert retention.make_plan(api.store, api.data_dir, s, now=TODAY.timestamp()).empty()
    assert paths(api)[cid] == rel and api.image(cid) == raw
    privacy.save_settings(api.data_dir, s)
    assert not privacy.STORAGE_PREFS.keys() & json.loads(path.read_text("utf8")).keys()


@pytest.mark.parametrize("field,value", [("smart_storage", 1), ("key_budget_mb", False),
                                         ("recent_budget_mb", 0), ("storage_limit_gb", "25"),
                                         ("smart_storage", False), ("smart_storage", True),
                                         ("recent_budget_mb", 600), ("storage_limit_gb", 15),
                                         ("key_budget_mb", 40), ("storage_limit_gb", []), ("every", 2)])
def test_invalid_settings_do_not_change_retention(api, field, value):
    with pytest.raises(ValueError):
        api.storage_settings({"keep_shots": 3, field: value})
    assert api._settings().keep_screenshots_days == 7
    path = privacy.settings_path(api.data_dir)
    path.write_text(json.dumps({**json.loads(path.read_text("utf8")), field: value}), encoding="utf8")
    s = api._settings()
    assert (s.smart_storage, s.storage_limit_gb, s.recent_budget_mb, s.key_budget_mb) == (True, 25, 400, 25)


def test_manual_cleanup_requires_matching_preview(api):
    old = (OLD - timedelta(days=2000)).replace(minute=2)
    a = shot(api, "one", at=old)[0]
    b = shot(api, "copy", at=old + timedelta(seconds=10))[0]
    original = paths(api)
    preview = api.storage_plan()["choices"][0]
    assert preview["shots"] == 2 and preview["free"] == (api.data_dir / original[b]).stat().st_size
    api.storage_settings({"keep_keys": 1095})
    with pytest.raises(ValueError):
        api.storage_clean({**preview, "smart_storage": True})
    assert paths(api) == original
    current = api.storage_plan()["choices"][0]
    result = api.storage_clean({**current, "smart_storage": True})
    assert result["freed"] == current["free"] and result["captures_deleted"] == 0
    assert result["keyframes"] == result["dropped"] == 1
    assert set(paths(api)) == {a, b} and api.search("ABC009901")["hits"]
    with pytest.raises(ValueError):
        api.storage_clean({**current, "smart_storage": True})


def test_symlinked_shots_directory_is_not_a_save_destination(tmp_path):
    cfg = Config(tmp_path)
    outside = tmp_path / "other"
    outside.mkdir()
    try:
        cfg.shots_dir.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Cannot create directory links here")
    with pytest.raises(ValueError):
        recorder._write_shot(b"test", ".webp", cfg, OLD.timestamp(), KEY)
    assert not list(outside.iterdir())


@pytest.mark.parametrize("fmt", ["WEBP", "AVIF"])
def test_http_native_and_legacy_decoding(api, fmt):
    cid, _, raw = shot(api, fmt=fmt)
    ui = WebUI(Config(api.data_dir), port=19658).start()
    try:
        url = f"http://127.0.0.1:{ui.port}/api/image/{cid}"
        mime = "image/" + fmt.lower()
        for accept, expected in [(mime, mime), ("image/png", "image/png"),
                                 (mime + ";q=0, image/jpeg", "image/png"), ("*/*", mime)]:
            with urlopen(Request(url, headers={"Accept": accept, "X-Token": ui.token}), timeout=5) as res:
                data = res.read()
                assert res.headers.get_content_type() == expected
                assert "no-store" in res.headers.get("Cache-Control", "")
                assert Image.open(io.BytesIO(data)).size == (2500, 120)
                if expected == mime:
                    assert data == raw
    finally:
        ui.stop()


def test_cancelled_schedule_preserves_input_even_after_conversion(api):
    cid, rel, data = shot(api)
    root = api.data_dir

    def disabled():
        raise RuntimeError("disabled")

    with pytest.raises(RuntimeError, match="disabled"):
        retention.run(api.store, root, SMART, guard=disabled)
    assert paths(api) == {cid: rel}
    assert api.image(cid) == data
    assert list((root / "shots").rglob("*.enc")) == [root / rel]


def test_missing_windows_avif_viewer_retries_as_png(api, monkeypatch):
    import tempfile
    from types import SimpleNamespace
    from deskmemory import __main__ as cli, osopen
    cid, rel, _ = shot(api, fmt="AVIF")
    seen = []

    def viewer(p):
        seen.append(p)
        if p.suffix == ".avif":
            error = OSError("no association")
            error.winerror = 1155
            raise error
        with Image.open(p) as img:
            assert img.format == "PNG" and img.size == (2500, 120)

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(api.data_dir))
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cli, "VIEW_SECONDS", 0)
    monkeypatch.setattr(osopen, "open_path", viewer)
    assert cli.show_cmd(Config(api.data_dir), api.store, cid, rel) == 0
    assert [p.suffix for p in seen] == [".avif", ".png"]
    assert not any(p.exists() for p in seen)


def test_selector_preview_does_not_enable_or_apply_cleanup(api):
    api.storage_auto({"on": False})
    a = shot(api)[0]
    shot(api, "same", at=OLD + timedelta(seconds=3))
    marked = shot(api, "marked", at=OLD + timedelta(seconds=4), title="Private")[0]
    favs.set_fav(api.store, marked, True)
    shot(api, "too-old", at=OLD - timedelta(days=4))
    before = paths(api)
    settings = api._settings()
    changes = api.store.conn.total_changes
    result = retention.preview_recent(api.store, api.data_dir, settings, TODAY.timestamp())
    assert result == [dict(day=OLD.date().isoformat(), candidates=2, old=1, smart=1,
                           before=8192, after=4096)]
    assert api.store.conn.total_changes == changes
    assert api._settings().smart_storage and api.store.get_meta(retention.CONFIRMED) == "0"
    assert paths(api) == before and api.image(a) and api.image(marked)
