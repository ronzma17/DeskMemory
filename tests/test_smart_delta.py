"""Recorder-to-viewer checks for encrypted, bounded, native-size change regions."""
from io import BytesIO
from pathlib import Path
from datetime import timedelta
from random import Random

from PIL import Image, ImageChops, ImageDraw
import pytest

from deskmemory import budget, crypto, delta, favs, preview, privacy, recorder, retention
from deskmemory.config import Config
from deskmemory.pacing import DailyPacer
from test_smart_storage import api, OLD, SMART, TODAY, paths  # noqa: F401

T = OLD.timestamp()
CAP = 400 * budget.MB


@pytest.fixture(scope="module")
def page():
    img = Image.new("RGB", (1280, 720), "white")
    draw = ImageDraw.Draw(img)
    for j in range(32):
        for i in range(6):
            draw.text((10+i*210, 4+j*22), f"Ref {i+23*j:05d}    USD {j*i:04d}.25", fill="#15376f", font_size=15)
    # Something incompressible: a patch must be clearly smaller than the whole picture.
    img.paste(Image.frombytes("RGB", (120, 60), Random(71).randbytes(120 * 60 * 3)), (0, 300))
    return img


def edit(page, n=1):
    other = page.copy()
    other.putpixel((0, 0), (n, 100, 137))
    other.putpixel((1279, 715), (0, 255, n))
    return other


def save(api, media, img, sec=0, *, view="Calc", commit=True, remaining=CAP, pacing=None):
    rel = recorder._smart_shot(img, Config(api.data_dir), T+sec, api.store.key, remaining, False,
                               lambda: None, media=media, surface=view, pacing=pacing, cap=CAP)
    if not commit or not rel:
        return rel
    cid = add(api, media, rel, img.size, sec)
    media.committed(cid, rel)
    return cid, rel


def add(api, media, rel, size, sec, guard=None):
    return api.store.add(ts=T+sec, image_path=rel, dhash=str(sec), app="Calc", size=size,
                         window_title="Invoices", text=f"Invoice payment confirmed, USD {sec}.25",
                         smart_media=media, before_commit=guard)


def verify(api, cid, want):
    with Image.open(BytesIO(api.image(cid))) as img:
        assert img.size == want.size and ImageChops.difference(img.convert("RGB"), want).getbbox() is None


def forget(api, cid):
    for rel in api.store.delete_captures([cid]):
        (api.data_dir / rel).unlink()


def pair(api, page):
    session = delta.Session(api.store)
    a = save(api, session, page)
    b = save(api, session, edit(page), 3)
    assert b[1].endswith(".dmd.enc")
    return session, a, b


def test_single_pixel_changes_never_reused_and_viewer_is_native(api, page, monkeypatch):
    s, a, b = pair(api, page)
    root = api.data_dir
    assert delta._sample(page) == delta._sample(edit(page))
    assert budget.allocated(root / b[1]) < budget.allocated(root / a[1])
    assert api.store.conn.execute("SELECT * FROM shot_refs").fetchall() == [(b[0], a[0])]
    assert not (root / b[1]).read_bytes().startswith(b"DMD1")
    verify(api, b[0], edit(page))
    with monkeypatch.context() as m:
        m.setattr(delta, "resolve", lambda *a: pytest.fail("thumbnail re-encoded a full image"))
        assert Image.open(BytesIO(api.thumb(b[0], 200))).width == 200
    forget(api, a[0])
    assert not (root / a[1]).exists()
    assert not api.store.conn.execute("SELECT * FROM shot_refs").fetchall()
    verify(api, b[0], edit(page))
    assert crypto.decrypt_bytes(api.store.key, (root / b[1]).read_bytes()).startswith(b"RIFF")


def test_external_patch_registration_survives_forget_and_privacy_rollback(api, page):
    s = delta.Session(api.store)
    a = save(api, s, page)
    rel = save(api, s, edit(page), 3, commit=False)
    def cancel():
        raise recorder._FrameCancelled()
    with pytest.raises(recorder._FrameCancelled):
        add(api, s, rel, page.size, 3, cancel)
    assert not api.store.conn.execute("SELECT * FROM shot_refs").fetchall()
    b = add(api, None, rel, page.size, 3)
    forget(api, a[0])
    verify(api, b, edit(page))


def test_anchor_retires_between_write_and_insert(api, page):
    s = delta.Session(api.store)
    a = save(api, s, page)
    rel = save(api, s, edit(page), 3, commit=False)
    assert rel.endswith(".dmd.enc")
    rev = recorder._revision(api.data_dir / rel)
    forget(api, a[0])
    with pytest.raises(ValueError, match="anchor retired"):
        add(api, s, rel, page.size, 3)
    assert recorder._check_failed_write(api.store, Config(api.data_dir), rel, rev) is None
    assert s.anchor is None and not (api.data_dir / rel).exists()
    assert not paths(api)


def test_patch_limits_and_wrong_anchor(api, page):
    s, a, b = pair(api, page)
    data = crypto.decrypt_bytes(api.store.key, (api.data_dir / b[1]).read_bytes())
    assert delta.base_name(data) == Path(a[1]).name
    for bad in (data[:-1], data+b"x", data.replace(Path(a[1]).name.encode()[:6], b"../abc", 1)):
        with pytest.raises((ValueError, OSError)):
            delta.decode(api.store.key, api.data_dir / b[1], bad)
    for when, view, moving in [(T+601, "Calc", False), (T+10, "Other", False), (T+6, "Calc", True),
                               (T+86400, "Calc", False)]:
        assert s.candidate(edit(page), when, view, moving) is None
    s.anchor = (*s.anchor[:3], 16)
    assert s.candidate(edit(page), T+8, "Calc", False) is None
    with pytest.raises(ValueError):
        delta.check_base(data, b"unrelated")


def test_same_day_and_cross_day_links_charged_and_independent(api, page):
    s = delta.Session(api.store)
    a = save(api, s, page)
    b = save(api, s, page, 7)
    root = api.data_dir
    if not s.reuse:
        pytest.skip("filesystem does not support hardlinks")
    cost = budget.allocated(root/a[1])
    assert s.link_cost == budget.BLOCK
    assert budget.RecentBudget().used(root, T) == cost + budget.BLOCK
    fresh = delta.Session(api.store)
    sec = (OLD + timedelta(days=1)).timestamp() - T
    c = save(api, fresh, page, sec)
    assert fresh.reuse and budget._round(fresh.link_cost) == cost
    assert (root / c[1]).samefile(root / a[1])
    assert budget.RecentBudget().used(root, T+sec) == cost
    forget(api, a[0])
    forget(api, b[0])
    verify(api, c[0], page)


def test_link_unsupported_cannot_bypass_charge(api, page, monkeypatch):
    s = delta.Session(api.store)
    a = save(api, s, page)
    def unsupported(*a, **kw):
        raise NotImplementedError()
    monkeypatch.setattr(delta.os, "link", unsupported)
    assert save(api, s, page, 2, remaining=budget.BLOCK) == ""
    b = save(api, s, page, 4, pacing=DailyPacer(api.store))
    assert not s.reuse and not (api.data_dir / b[1]).samefile(api.data_dir / a[1])
    verify(api, b[0], page)


def test_existing_key_link_not_discounted_on_automatic_ledger(api, page):
    s = delta.Session(api.store)
    a = save(api, s, page)
    retention.apply_plan(api.store, api.data_dir, retention.Plan(to_keyframe=[a], smart=True))
    assert budget.RecentBudget().used(api.data_dir, T) == 0
    assert save(api, s, page, 3, remaining=budget.BLOCK) == ""


def test_key_promotion_expands_patch_and_accounts_for_entire_webp(api, page):
    _, a, b = pair(api, page)
    plan = retention.make_plan(api.store, api.data_dir, SMART, now=TODAY.timestamp())
    assert b in plan.to_keyframe
    assert plan.expanded_cost[b[0]] > budget.allocated(api.data_dir / b[1])
    retention.apply_plan(api.store, api.data_dir, retention.Plan(to_drop=[a], to_keyframe=[b], smart=True))
    rel = paths(api)[b[0]]
    assert rel.endswith(".thumb.webp.enc")
    assert budget.allocated(api.data_dir / rel) == plan.expanded_cost[b[0]]
    assert not (api.data_dir / a[1]).exists()
    verify(api, b[0], edit(page))


def test_parent_promotion_skips_unwanted_bad_patch_and_protects_new_favorite(api, page):
    s, a, b = pair(api, page)
    c = save(api, s, edit(page, 2), 6)
    plan = retention.Plan(to_keyframe=[a], to_drop=[b, c], smart=True)
    (api.data_dir / b[1]).write_bytes(b"unreadable")
    favs.set_fav(api.store, c[0], True)
    result = retention.apply_plan(api.store, api.data_dir, plan)
    assert (result["keyframes"], result["dropped"]) == (1, 1)
    assert paths(api)[b[0]] == "" and not (api.data_dir / b[1]).exists()
    verify(api, c[0], edit(page, 2))
    verify(api, a[0], page)


def test_bad_live_patch_aborts_parent_removal_and_rolls_back(api, page):
    _, a, b = pair(api, page)
    root = api.data_dir
    crypto.write_encrypted(api.store.key, root / b[1], b"DMD1")
    with pytest.raises(ValueError):
        forget(api, a[0])
    assert paths(api) == dict([a, b]) and (root / a[1]).is_file()
    assert api.store.conn.execute("SELECT * FROM shot_refs").fetchall() == [(b[0], a[0])]
    (root / b[1]).unlink()
    forget(api, a[0])
    assert paths(api) == {b[0]: ""} and api.store.search("Invoice")


def test_aborted_cleanup_retains_all_dependencies(api, page):
    _, a, b = pair(api, page)
    plan = retention.Plan(to_keyframe=[a], to_drop=[b], smart=True)
    def abort():
        raise RuntimeError("paused")
    with pytest.raises(RuntimeError, match="paused"):
        retention.apply_plan(api.store, api.data_dir, plan, guard=abort)
    assert paths(api) == dict([a, b])
    assert not list(api.data_dir.rglob("*.thumb.*"))
    verify(api, b[0], edit(page))


def test_context_preview_excluded_after_disabling_smart_mode_and_in_forecast(api, page):
    _, a, b = pair(api, page)
    rel = recorder._write_shot(preview.encode(page), ".preview.webp", Config(api.data_dir), T+6, api.store.key)
    cid = add(api, None, rel, (384, 216), 6)
    for settings in (SMART, privacy.Settings()):
        plan = retention.make_plan(api.store, api.data_dir, settings, now=TODAY.timestamp())
        assert (cid, rel) in plan.to_drop and (cid, rel) not in plan.to_keyframe
    row, = retention.preview_recent(api.store, api.data_dir, SMART, TODAY.timestamp())
    assert row["candidates"] == 2 and row["before"] == sum(budget.allocated(api.data_dir / x[1]) for x in (a,b))
    assert row["after"] > row["before"]
