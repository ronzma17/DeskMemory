"""Share measured WebP lengths and each day's selection only within one desktop cleanup preview."""
import io
import os
from datetime import timedelta

import pytest
from PIL import Image

from deskmemory import budget, crypto, delta, favs, keyframes
from test_smart_storage import OLD, TODAY, api, shot  # noqa: F401


@pytest.fixture
def edit(api):
    directory = f"shots/{OLD.date()}"
    base = f"{directory}/120000_000-{'a' * 20}.webp.enc"
    child = f"{directory}/120001_000-{'b' * 20}.dmd.enc"
    image = Image.new("RGB", (512, 320), "white")
    buf = io.BytesIO()
    image.save(buf, "WEBP", lossless=True)
    before = buf.getvalue()
    after = image.copy()
    after.putpixel((24, 30), (20, 50, 70))
    patch = delta.pack(base.split("/")[-1], before, image, after)
    assert patch
    store = api.store
    crypto.write_encrypted(store.key, api.data_dir / base, before)
    crypto.write_encrypted(store.key, api.data_dir / child, patch)
    fields = dict(dhash="7", app="Editor", window_title="Notes", text="notes", size=image.size)
    parent = store.add(ts=OLD.timestamp(), image_path=base, **fields)
    session = delta.Session(store)
    session.ref = parent, base
    store.add(ts=OLD.timestamp() + 1, image_path=child, smart_media=session, **fields)
    favs.set_fav(store, parent, True)  # The patch is the sole candidate for all choices.
    return api.data_dir / base, api.data_dir / child


@pytest.fixture
def expansions(monkeypatch):
    resolved = []
    original = delta.resolve

    def measure(key, src, raw):
        resolved.append(src)
        return original(key, src, raw)

    monkeypatch.setattr(delta, "resolve", measure)
    return resolved


def test_preview_shares_costs_but_cleanup_rechecks(api, edit, expansions):
    _, child = edit
    choices = api.storage_plan()["choices"]
    assert [c["keep"] for c in choices] == [7, 3, 1]
    assert all(c["shots"] == 1 for c in choices)
    assert expansions == [child]
    choices = api.storage_plan()["choices"]
    assert expansions == [child] * 2
    result = api.storage_clean({**choices[0], "smart_storage": True})
    assert result["keyframes"] == 1
    assert expansions == [child] * 4  # Independent confirmation and actual promotion.


@pytest.mark.parametrize("which", [0, 1], ids=["anchor", "patch"])
def test_atomic_replacement_with_same_size_and_time_invalidates_cost(api, edit, expansions, monkeypatch, which):
    source = edit[which]
    original = api._picture_plan

    def replace_after_first(settings, keep, now, **kwargs):
        plan = original(settings, keep, now, **kwargs)
        if keep == 7:
            st = source.stat()
            replacement = source.with_suffix(".tmp")
            replacement.write_bytes(source.read_bytes())
            os.utime(replacement, ns=(st.st_atime_ns, st.st_mtime_ns))
            replacement.replace(source)
        return plan

    monkeypatch.setattr(api, "_picture_plan", replace_after_first)
    api.storage_plan()
    assert expansions == [edit[1]] * 2


@pytest.fixture
def history(api, monkeypatch):
    """Five pictures on each of three days, two of which fit into a day's budget. And the days compared."""
    for days in (12, 5, 2):
        for i in range(5):
            shot(api, f"{days}-{i}", at=TODAY - timedelta(days=days, minutes=20 * i), title=f"Report {i}")
    monkeypatch.setattr(budget, "allocated", lambda path: 10_000_000)
    compared, select = [], keyframes.select

    def noted(conn, candidates, room, **kwargs):
        compared.append(candidates[0][0])
        return select(conn, candidates, room, **kwargs)
    monkeypatch.setattr(keyframes, "select", noted)
    return compared


def test_each_day_is_compared_once_for_all_choices(api, history):
    choices = api.storage_plan()["choices"]
    assert [c["shots"] for c in choices] == [5, 10, 15]
    assert len(history) == len(set(history)) == 3
    s = api._settings()
    for c in choices:                                 # the same pictures as each worked out by itself
        plan = api._picture_plan(s, c["keep"], c["preview_at"])
        assert len(plan.to_keyframe) == 2 * c["shots"] // 5 and api._plan_digest(plan, s) == c["preview"]
    assert len(history) == 3 + (1 + 2 + 3)


def test_the_choices_can_be_asked_for_one_at_a_time(api, history):
    whole = api.storage_plan()
    del history[:]
    first = api.storage_plan(0)
    assert [c["keep"] for c in first["choices"]] == [7] and first["more"] == [3, 1] and len(history) == 1
    at = first["preview_at"]
    second = api.storage_plan(3, at)
    assert [c["keep"] for c in second["choices"]] == [3] and second["more"] == [1] and len(history) == 2
    third = api.storage_plan(1, at)
    assert [c["keep"] for c in third["choices"]] == [1] and third["more"] == [] and len(history) == 3
    got = first["choices"] + second["choices"] + third["choices"]
    assert {c["preview_at"] for c in got} == {at}
    assert [(c["shots"], c["free"], c["preview"]) for c in got] == \
        [(c["shots"], c["free"], c["preview"]) for c in whole["choices"]]
    assert api._estimated == {"at": 0}                # nothing is kept once the last one is there
    assert api.storage_plan(3, at)["choices"][0]["preview"] == got[1]["preview"]     # nor needed
    result = api.storage_clean({**got[1], "smart_storage": True})
    assert (result["keyframes"], result["dropped"]) == (4, 6)


def test_only_the_choices_of_a_recent_preview(api, history):
    at = api.storage_plan(0)["preview_at"]
    for keep, when in ((5, at), (3, 0), (3, at - 3700), (3, at + 3700), (3, float("nan"))):
        with pytest.raises(ValueError):
            api.storage_plan(keep, when)
