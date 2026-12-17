"""Privacy previews and confirmed deletion use the same synthetic history."""
import pytest

from deskmemory.browser import Download, Visit
from deskmemory.files import FileEvent
from deskmemory.store import Store
from deskmemory.web import Api


@pytest.fixture
def api(tmp_path):
    store = Store(tmp_path / "history.db", key=bytes(range(32)))
    try:
        instance = Api(store, tmp_path)
        instance._who = lambda: {"hello": False, "email": False, "to": "", "free": True}
        yield instance
    finally:
        store.close()


def check_purge(api, kind, value, expected):
    rule = dict(kind=kind, value=value)
    assert api.set_privacy(dict(rule, op="count")) == {"past": expected}
    assert api.set_privacy(dict(rule, op="add"))["deleted"] == 0
    assert api.set_privacy(dict(rule, op="count"))["past"] == expected
    with pytest.raises(PermissionError):
        api.set_privacy(dict(rule, op="add", purge=True))
    ticket = api.delete_ticket({})["ticket"]
    assert api.set_privacy(dict(rule, op="add", purge=True, ticket=ticket))["deleted"] == expected
    assert api.set_privacy(dict(rule, op="count"))["past"] == 0


def test_folder_source_only_and_downloads_show_up_in_preview(api, tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    public = tmp_path / "private-extra"
    actual = private / "example.pdf"
    actual.write_text("untouched", encoding="utf8")
    api.store.add_file_events([
        FileEvent(1, "moved", str(public / "moved.pdf"), src_path=str(private / "before.pdf")),
        FileEvent(2, "created", str(public / "keep.pdf")),
    ])
    api.store.add_web_downloads([
        Download(3, "Chrome", str(actual), "", "", 1),
        Download(4, "Chrome", str(public / "kept.pdf"), "", "", 1),
    ])
    check_purge(api, "folder", str(private), 2)
    assert actual.read_text(encoding="utf8") == "untouched"
    assert not api.store.find_files("before.pdf") and not api.store.find_files("example.pdf")
    assert api.store.find_files("keep.pdf") and api.store.find_files("kept.pdf")


@pytest.mark.parametrize("folder", ["D:/Private", "/Users/Example/Private"])
def test_folder_matches_both_ends_once_and_respects_path_boundaries(api, folder):
    inside = folder + "/nested"
    api.store.add_file_events([
        FileEvent(1, "moved", inside + "/b.pdf", src_path=inside + "/a.pdf"),
        FileEvent(2, "moved", inside + "/c.pdf", src_path=folder + "-copy/c.pdf"),
    ])
    api.store.add_web_downloads([
        Download(3, "Chrome", inside + "/d.pdf", "", "", 1),
        Download(4, "Chrome", folder + "-copy/d.pdf", "", "", 1),
    ])
    assert api.store.delete_file_events_under(folder) == 3
    assert api.store.conn.execute("SELECT COUNT(*) FROM web_downloads").fetchone()[0] == 1


def test_site_preview_counts_download_origin_and_page_without_visits(api):
    hidden = "https://files.Private.invalid.:8443/f"
    other = "https://notprivate.invalid/file"
    api.store.add_web_downloads([
        Download(1, "Chrome", "one.pdf", hidden, other, 1),
        Download(2, "Chrome", "two.pdf", other, "https://private.invalid/", 1),
        Download(3, "Chrome", "both.pdf", "blob:https://private.invalid/a", hidden, 1),
        Download(4, "Chrome", "blob.pdf", "blob:https://private.invalid", "", 1),
        Download(5, "Chrome", "keep.pdf", other, "https://private.invalid.example/", 1),
        Download(6, "Chrome", "broken.pdf", "https://[", other, 1),
    ])
    check_purge(api, "site", "https://www.private.invalid/path", 4)
    assert {p for p, in api.store.conn.execute("SELECT target_path FROM web_downloads")} == {"keep.pdf", "broken.pdf"}


def test_site_preview_counts_visits_and_downloads_without_parent_domain(api):
    api.store.add_web_visits([
        Visit(1, "Chrome", "https://sub.private.invalid/", "hidden", "sub.private.invalid", 0),
        Visit(2, "Chrome", "https://private.invalid/", "visible", "private.invalid", 0),
    ])
    api.store.add_web_downloads([Download(3, "Chrome", "sub.pdf", "https://sub.private.invalid/", "", 1)])
    check_purge(api, "site", "sub.private.invalid", 2)
    assert not api.store.search_web("hidden") and api.store.search_web("visible")
