"""Alternating approved surfaces in a single encrypted test archive."""
import pytest

from deskmemory import delta
from test_smart_delta import api, edit, forget, page, save, verify, T  # noqa: F401


def refs(api):
    return set(api.store.conn.execute("SELECT child,base FROM shot_refs"))


def test_switching_does_not_mix_similar_windows_or_depend_on_deleted_images(api, page):
    s = delta.Session(api.store)
    a, _ = save(api, s, page, view="A")
    b, path = save(api, s, edit(page, 2), 5, view="B")
    assert path.endswith(delta.LOSSLESS_SUFFIXES)  # Even with the same digest, B needs its own anchor.
    c, _ = save(api, s, edit(page, 3), 10, view="A")
    d, _ = save(api, s, edit(page, 4), 15, view="B")
    assert refs(api) == {(c, a), (d, b)}
    forget(api, a)
    assert refs(api) == {(d, b)}
    verify(api, c, edit(page, 3))
    verify(api, d, edit(page, 4))
    # A stale cached hint must never resurrect a deleted reference.
    e, path = save(api, s, edit(page, 5), 20, view="A")
    assert path.endswith(delta.LOSSLESS_SUFFIXES) and refs(api) == {(d, b)}
    verify(api, e, edit(page, 5))


def test_returning_to_a_surface_cannot_extend_age_or_reset_fanout(api, page):
    s = delta.Session(api.store)
    a, _ = save(api, s, page)
    for i in range(1, 17):
        save(api, s, edit(page, i + 32), 2*i - 1, view="Mail")
        _, path = save(api, s, edit(page, i), 2*i)
        assert path.endswith(".dmd.enc")
    assert sum(base == a for _, base in refs(api)) == 16
    save(api, s, edit(page, 60), 33, view="Mail")
    _, path = save(api, s, edit(page, 17), 34)
    assert path.endswith(delta.LOSSLESS_SUFFIXES)
    # Committing a patch at exactly ten minutes does not restart the clock.
    _, path = save(api, s, edit(page, 18), 634)
    assert path.endswith(".dmd.enc")
    _, path = save(api, s, edit(page, 19), 635)
    assert path.endswith(delta.LOSSLESS_SUFFIXES)


@pytest.mark.parametrize("seconds,motion", [(601, False), (-1, False), (4, True)])
def test_ineligible_return_cannot_use_a_cached_patch(api, page, seconds, motion):
    s = delta.Session(api.store)
    save(api, s, page, view="A")
    save(api, s, edit(page, 2), 2, view="B")
    assert s.candidate(edit(page), T + seconds, "A", motion) is None
    s.reset()
    assert s.candidate(edit(page), T + 5, "A", False) is None


def test_only_committed_saves_promote_or_evict_surfaces(api, page):
    s = delta.Session(api.store)
    n = s.MAX_SURFACES
    for i in range(n):
        save(api, s, edit(page, i+1), i, view=str(i))
    for i in range(n+1):
        assert s.candidate(edit(page, 40), T + n, "cancelled", False) is None
    _, path = save(api, s, edit(page, 41), n + 1, view="0")
    assert path.endswith(".dmd.enc")
    save(api, s, edit(page, 42), n + 2, view="new")
    assert len(list(s._anchors())) == n
    assert s.candidate(edit(page, 43), T + n + 3, "1", False) is None
    assert s.candidate(edit(page, 44), T + n + 4, "0", False)[0] == ".dmd"


def test_thin_column_spanning_every_row_can_use_a_patch(api, page):
    s = delta.Session(api.store)
    save(api, s, page)
    column = page.copy()
    column.paste("blue", (0, 0, 40, column.height))
    cid, path = save(api, s, column, 5)
    assert path.endswith(".dmd.enc")
    verify(api, cid, column)
