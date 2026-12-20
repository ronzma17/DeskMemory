"""Share measured WebP lengths only within one desktop cleanup preview."""
import io
import os

import pytest
from PIL import Image

from deskmemory import crypto, delta, favs
from test_smart_storage import OLD, api  # noqa: F401


@pytest.fixture
def edit(api):
    api.storage_settings({"smart_storage": True})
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
