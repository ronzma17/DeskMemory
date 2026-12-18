"""Activity icon requests only refer to locally observed applications."""
from unittest.mock import patch

from deskmemory import activity_icons as icons


def test_activity_sources_and_cache():
    cache = icons.ActivityIcons()
    for page in ({"facts": {"activities": [{"app": "EXCEL.EXE"}]}},
                 {"sessions": [{"app": "chrome.exe"}]},
                 {"monday": "2026-12-14", "acts": [{"app": "Finder"}],
                  "days": [{"periods": [{"parts": [{"app": "Mail"}]}]}]}):
        assert cache.observe(page) is page
    names = ["EXCEL.EXE", "chrome.exe", "Finder", "Mail"]
    processes = [("excel.exe", 1), ("EXCEL.EXE", 2), ("chrome.exe", 3),
                 ("Finder", 4), ("Mail", 5), ("Private", 6)]
    with patch.object(icons, "_running", return_value=processes) as running, \
            patch.object(icons, "source_icon", side_effect=lambda pid, app: str(pid)) as native:
        expected = dict(zip(names, ["1", "3", "4", "5"]))
        assert cache.resolve(names + ["Private", "Mail", None, {}]) == expected
        assert cache.resolve(names) == expected
        assert native.call_count == 4
        running.assert_called_once()


def test_optional_icons_retry_and_ignore_unobserved_names():
    cache = icons.ActivityIcons()
    cache.observe({"sessions": [{"app": "Editor"}]})
    with patch.object(icons, "_running", side_effect=PermissionError) as running:
        for invalid in (None, "Editor", ["Editor"] * 65, ["unknown.exe"], ["//server/icon"]):
            assert cache.resolve(invalid) == {}
        running.assert_not_called()
        assert cache.resolve(["Editor"]) == {}
    with patch.object(icons, "_running", return_value=[("Editor", 1)]), \
            patch.object(icons, "source_icon", return_value="png"):
        assert cache.resolve(["Editor"]) == {"Editor": "png"}
