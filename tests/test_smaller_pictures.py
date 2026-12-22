"""12-22: "给用户提供一个选项放到设置内存里就是图片清晰度". Kept screenshots stay as they were taken, unless the
user chooses smaller ones. Then every one is replaced by a copy that can still be read."""
import io
import json
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from test_cloud import fake_cloud  # noqa: F401
from test_packs import memory
from test_smart_storage import KEY, TODAY, api, paths  # noqa: F401

from deskmemory import cloud, crypto, favs, jobs, packs, privacy, retention, shotcodec, uploads

SMALL = privacy.Settings(kept_pictures="small")


def screen(n, size=(1600, 1000)):
    """A window with a few hundred words and a photo."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    for y in range(40, size[1] - 40, 40):
        d.text((60, y), " ".join(f"{(y * 7 + x * 13 + n) % 9973:04d} invoice" for x in range(8)), fill="#223", font_size=18)
    photo = Image.radial_gradient("L").resize((480, 320)).convert("RGB")
    photo = Image.blend(photo, Image.effect_noise((480, 320), 60).convert("RGB"), .35)
    img.paste(photo, (1050, 500 + n % 150))
    return img


def kept(api, at, n=1, name=None, img=None, key=KEY):
    """A screenshot as clean-up leaves it: at its original size, with .thumb. in its name."""
    ext, data = shotcodec.encode(img or screen(n))
    ext = ".bands.dmr" if data.startswith(b"DMB1") else ext
    rel = f"shots/{at.date()}/{name or f'{at:%H%M%S}_{n}'}.thumb{ext}.enc"
    (api.data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    crypto.write_encrypted(key, api.data_dir / rel, data)
    return api.store.add(ts=at.timestamp(), image_path=rel, dhash=str(n), app="Mail", window_title=f"Offer {n}",
                         size=(1600, 1000), text=f"ABC{n:06d}"), rel


def ago(days, minutes=0):
    return TODAY - timedelta(days=days) + timedelta(minutes=minutes)


def test_original_pictures_unless_the_user_chooses(api):
    from deskmemory.web import Api
    path = privacy.settings_path(api.data_dir)
    assert privacy.Settings().kept_pictures == api.storage()["kept_pictures"] == "original"
    assert api.storage_settings({"kept_pictures": "small"})["kept_pictures"] == "small"
    assert privacy.load_settings(api.data_dir).kept_pictures == "small"
    for wrong in ("tiny", True, None, 1):
        with pytest.raises(ValueError):
            api.storage_settings({"kept_pictures": wrong})
    path.write_text(json.dumps({**json.loads(path.read_text("utf8")), "kept_pictures": "huge"}), "utf8")
    assert Api(api.store, api.data_dir)._settings().kept_pictures == "original"      # a file from another version


def test_as_many_pictures_for_half_the_space(api, monkeypatch):
    from deskmemory import budget
    for i in range(12):
        ext, data = shotcodec.encode(screen(i))
        rel = f"shots/{ago(9).date()}/{i}{'.bands' * data.startswith(b'DMB1')}{ext}.enc"
        crypto.write_encrypted(KEY, api.data_dir / rel, data)
        api.store.add(ts=ago(9, i).timestamp(), image_path=rel, dhash=f"{i * 977:016x}", app="Mail", window_title=f"Offer {i}",
                      size=(1600, 1000), text=f"Total ABC{i:06d} ${i}5.10")
    every = privacy.Settings(kept_pictures="original")
    assert budget.project(every, every=7)["effective_key_mb"] == 25 and budget.project(SMALL, every=7)["effective_key_mb"] == 12
    now = TODAY.timestamp()
    monkeypatch.setattr(budget, "MB", 300_000)                          # a small day, so 0.3 MB for pictures instead of 12
    full = retention.make_plan(api.store, api.data_dir, every, now, key_mb=1)
    small = retention.make_plan(api.store, api.data_dir, SMALL, now, key_mb=1)
    assert 0 < len(full.to_keyframe) <= .6 * len(small.to_keyframe)
    retention.apply_plan(api.store, api.data_dir, small)                # quick: as they are. Then, in the background:
    done = retention.shrink_keys(api.store, api.data_dir)
    left = [rel for rel in paths(api).values() if rel]
    assert done["made"] == len(left) == len(small.to_keyframe) and all(rel.endswith(retention.SMALL) for rel in left)
    assert done["bytes_after"] < .5 * done["bytes_before"]
    assert retention.make_plan(api.store, api.data_dir, SMALL, now, key_mb=1).empty()
    assert not retention.keys_to_shrink(api.store)


def test_the_newest_first_then_the_past_then_only_what_is_new(api, monkeypatch):
    old = [kept(api, ago(d, d), d) for d in (40, 30, 20)]
    tiny, _ = kept(api, ago(25), 5, img=Image.new("RGB", (900, 700), "white"))      # nothing to gain
    starred, star = kept(api, ago(22), 6)
    favs.set_fav(api.store, starred, True)
    order, real = [], retention._smaller
    monkeypatch.setattr(retention, "_smaller", lambda key, src: order.append(src.name) or real(key, src))
    before = {rel: api.image(cid) for cid, rel in old}
    done = retention.shrink_keys(api.store, api.data_dir)
    assert done["made"] == 3 and done["bytes_after"] < .6 * done["bytes_before"]
    now = paths(api)
    assert now[starred] == star and not now[tiny].endswith(retention.SMALL)
    assert [name.split("_")[1].split(".")[0] for name in order] == ["20", "5", "30", "40"]
    for cid, rel in old:
        assert now[cid].endswith(retention.SMALL) and not (api.data_dir / rel).exists()
        with crypto.open_image(KEY, api.data_dir / now[cid]) as img:
            assert img.size == (1440, 900) and img.format == "AVIF"
        assert api.image(cid) != before[rel] and api.store.search(f"ABC{int(api.store.capture_text(cid)[-2:]):06d}")
    assert json.loads(api.store.get_meta(retention.SHRUNK)) == [0, ago(20, 20).timestamp()]
    # A week later. The past isn't gone through again.
    order.clear()
    cid, rel = kept(api, ago(8), 8)
    assert retention.keys_to_shrink(api.store) and retention.shrink_keys(api.store, api.data_dir)["made"] == 1
    assert order == [rel.split("/")[-1]] and paths(api)[cid].endswith(retention.SMALL)
    assert not retention.keys_to_shrink(api.store) and not retention.shrink_keys(api.store, api.data_dir)["made"]
    assert not list(api.data_dir.rglob("*.tmp"))


def test_it_steps_aside_and_carries_on(api):
    ids = [kept(api, ago(9, n), n)[0] for n in range(4)]
    turns = iter([False, False, True])
    assert retention.shrink_keys(api.store, api.data_dir, stop=lambda: next(turns))["made"] == 2
    busy, go = threading.Event(), threading.Event()

    def cleaning():
        with jobs.heavy("clean"):
            busy.set()
            go.wait(5)
    worker = threading.Thread(target=cleaning)
    worker.start()
    busy.wait(5)
    try:
        assert retention.shrink_keys(api.store, api.data_dir)["made"] == 0      # a clean-up is running
    finally:
        go.set()
        worker.join(5)
    assert retention.shrink_keys(api.store, api.data_dir)["made"] == 2
    assert all(paths(api)[cid].endswith(retention.SMALL) for cid in ids)


def test_a_click_waits_for_the_picture_in_hand_instead_of_failing():
    started, done = threading.Event(), []

    def step():
        with jobs.step() as mine:
            assert mine and not jobs.running()              # nobody is told that something is still running
            started.set()
            done.append(threading.Event().wait(.3))
    worker = threading.Thread(target=step)
    worker.start()
    started.wait(5)
    with jobs.heavy("delete", wait=False):
        assert done and jobs.running() == "delete"
        other = []
        inner = threading.Thread(target=lambda: other.append(jobs.step().__enter__()))
        inner.start()
        inner.join(5)
        assert other == [False]
    worker.join(5)


@pytest.mark.parametrize("change", ["favorite", "keep", "delete", "damage", "commit"])
def test_whatever_happens_meanwhile_no_picture_is_lost(api, monkeypatch, change):
    cid, rel = kept(api, ago(9), 1)
    other, _ = kept(api, ago(10), 2)
    data, real = api.image(cid), retention._smaller

    def meanwhile(key, src):
        out = real(key, src)
        if src.name == rel.split("/")[-1]:
            if change == "favorite":
                favs.set_fav(api.store, cid, True)
            elif change == "keep":
                uploads.keep_shots(api.store, [cid])
            elif change == "delete":
                with api.store.conn:
                    for gone in api.store.delete_captures([cid]):
                        (api.data_dir / gone).unlink()
        return out
    monkeypatch.setattr(retention, "_smaller", meanwhile)
    if change == "damage":
        (api.data_dir / rel).write_bytes(b"broken")
    if change == "commit":
        api.store.conn.execute("CREATE TRIGGER fail BEFORE UPDATE ON captures BEGIN SELECT RAISE(ABORT,'fail'); END")
        with pytest.raises(Exception, match="fail"):
            retention.shrink_keys(api.store, api.data_dir)
        api.store.conn.execute("DROP TRIGGER fail")
        assert paths(api)[cid] == rel and api.image(cid) == data
        assert retention.shrink_keys(api.store, api.data_dir)["made"] == 1          # the other one. This one had its turn
        assert paths(api)[other].endswith(retention.SMALL)
    else:
        assert retention.shrink_keys(api.store, api.data_dir)["made"] == 1
        assert paths(api)[other].endswith(retention.SMALL)
        if change in ("favorite", "keep"):
            assert paths(api)[cid] == rel and api.image(cid) == data
        elif change == "damage":
            assert paths(api)[cid] == rel and (api.data_dir / rel).read_bytes() == b"broken"
        else:
            assert cid not in paths(api)
    on_disk = {p.relative_to(api.data_dir).as_posix() for p in (api.data_dir / "shots").rglob("*") if p.is_file()}
    assert on_disk == {p for p in paths(api).values() if p}                         # nothing left over, nothing missing


def test_a_picture_open_in_the_viewer_is_deleted_a_moment_later(api, monkeypatch):
    """Windows doesn't delete a file that is being read."""
    cid, rel = kept(api, ago(9), 1)
    real, tries = type(api.data_dir).unlink, []

    def unlink(self, missing_ok=False):
        if self.name == rel.split("/")[-1]:
            tries.append(1)
            if len(tries) < 3:
                raise PermissionError(13, "in use")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(type(api.data_dir), "unlink", unlink)
    assert retention.shrink_keys(api.store, api.data_dir)["made"] == 1 and len(tries) == 3
    assert not (api.data_dir / rel).exists() and paths(api)[cid].endswith(retention.SMALL)


def test_drive_gets_each_picture_once_and_small(tmp_path, fake_cloud):
    files, _ = fake_cloud
    d, key, s = memory(tmp_path)
    here = SimpleNamespace(store=s, data_dir=d)
    old, _ = kept(here, ago(12), 1, key=key)
    retention.shrink_keys(s, d)
    now = TODAY.timestamp()
    new, waiting = kept(here, ago(8), 2, key=key)
    s.set_meta(retention.LAST_AUTO, str(now - 600))
    assert retention.just_kept(s, now) == {waiting}

    def up(settings, at, **kw):
        cloud.cloud_backup(s, d, d / "screenmemory.db", settings, now=now + at, **kw)
        return set(packs.uploaded(s))
    first = up(SMALL, 0)
    assert first == {paths(here)[old]}                                  # clean-up was just now: the other one is about to shrink
    retention.shrink_keys(s, d)
    assert up(SMALL, 7200) == set(paths(here).values()) and all(x.endswith(retention.SMALL) for x in paths(here).values())
    # Back up now, or no time for it in days: the big one goes up rather than none.
    third, big = kept(here, ago(7), 3, key=key)
    assert big not in up(SMALL, 14400) and big in up(SMALL, 21600, gentle=False)
    fourth, huge = kept(here, ago(7, 5), 4, key=key)
    assert huge in up(SMALL, 3 * 86400)
    retention.shrink_keys(s, d)
    up(SMALL, 4 * 86400)
    text = {cid: rel for cid, rel in paths(here).items()}
    s.close()
    out = cloud.restore(tmp_path / "new", "tok", "url", SMALL)          # a new computer gets them all
    assert out["screenshots"] == 4 and all((tmp_path / "new" / rel).is_file() for rel in text.values())


def test_pictures_from_another_computer_get_their_turn(api, tmp_path):
    from deskmemory import merge
    from deskmemory.store import Store
    kept(api, ago(9), 1)
    retention.shrink_keys(api.store, api.data_dir)
    there = tmp_path / "other"
    there.mkdir()
    src = Store(there / "screenmemory.db", KEY)
    try:
        cid, rel = kept(SimpleNamespace(store=src, data_dir=there), ago(60), 3)
        merge.merge(src, there, api.store, api.data_dir)
    finally:
        src.close()
    assert retention.keys_to_shrink(api.store) and retention.shrink_keys(api.store, api.data_dir)["made"] == 1
    assert all(rel.endswith(retention.SMALL) for rel in paths(api).values())


def test_small_grey_print_can_still_be_read():
    """At quality 30 the "10 hours ago" under a headline couldn't. Measured as contrast that is left."""
    img = Image.new("RGB", (2560, 1440), "white")
    d = ImageDraw.Draw(img)
    for y in range(100, 1300, 30):
        d.text((200, y), "10 hours ago · to me · 09:45 · 交付 2026-12-22 · " * 3, fill="#6b7785", font_size=16)
    small = Image.open(io.BytesIO(shotcodec.readable(img))).convert("L")
    assert small.size == (1600, 900)
    wide = img.convert("L").resize(small.size, Image.Resampling.LANCZOS)
    area = (125, 60, 1000, 800)
    from PIL import ImageChops, ImageStat
    lost = ImageStat.Stat(ImageChops.difference(small.crop(area), wide.crop(area))).rms[0]
    assert lost < .45 * ImageStat.Stat(wide.crop(area)).stddev[0]
    upright = Image.open(io.BytesIO(shotcodec.readable(Image.new("RGB", (1440, 2560), "red"))))
    assert upright.size == (900, 1600)
    assert Image.open(io.BytesIO(shotcodec.readable(Image.new("RGB", (640, 400), "red")))).size == (640, 400)
