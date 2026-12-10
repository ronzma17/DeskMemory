"""12-09: the Files page, favorites, and "file names containing" in Never record."""
from datetime import datetime
from types import SimpleNamespace as NS

from deskmemory.files import FileEvent, apply_folder_exclusion
from deskmemory.privacy import name_excluded

from test_forget import api_of
from test_web import T0, data  # noqa: F401  (fixture)

DAY = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")


def _events(api):
    st = api.store
    st.add_file_events([
        FileEvent(T0 + 1, "created", r"C:\Users\me\Desktop\quote.xlsx", size=10),
        FileEvent(T0 + 5, "modified", r"C:\Users\me\Desktop\quote.xlsx", size=12),
        FileEvent(T0 + 9, "moved", r"C:\Users\me\Desktop\quote final.xlsx", src_path=r"C:\Users\me\Desktop\quote.xlsx"),
        FileEvent(T0 + 20, "created", r"C:\Users\me\Desktop\~$quote.xlsx"),             # Office lock file: noise
        FileEvent(T0 + 30, "deleted", r"C:\Users\me\Desktop\old.txt"),
    ])
    st.add_web_downloads([NS(ts=T0 + 40, browser="chrome", target_path=r"C:\Users\me\Downloads\BL-123.pdf",
                             url="https://files.maersk.com/x/BL-123.pdf", page_url="https://www.maersk.com/b", size=999)])
    st.add_file_events([FileEvent(T0 + 41, "created", r"C:\Users\me\Downloads\BL-123.pdf", size=999),
                        FileEvent(T0 + 60, "moved", r"C:\Users\me\Docs\BL-123.pdf", src_path=r"C:\Users\me\Downloads\BL-123.pdf")])


def test_files_day_one_row_per_file(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    r = api.files_day(DAY)
    by = {f["name"]: f for f in r["files"]}
    assert set(by) == {"quote final.xlsx", "old.txt", "BL-123.pdf"}        # rename followed, noise left out
    assert by["quote final.xlsx"]["kinds"] == ["created", "modified", "renamed"]
    assert by["quote final.xlsx"]["was"].endswith("quote.xlsx") and by["quote final.xlsx"]["kind"] == "created"
    assert by["BL-123.pdf"]["kind"] == "downloaded" and by["BL-123.pdf"]["site"] == "files.maersk.com"
    assert by["BL-123.pdf"]["kinds"] == ["downloaded", "moved"]             # its "created" is the download
    assert by["old.txt"]["kind"] == "deleted"
    assert DAY in r["days"]


def test_downloads_follow_moves(data):
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    d = api.downloads_all()["downloads"]
    assert d[0]["path"] == r"C:\Users\me\Docs\BL-123.pdf" and d[0]["saved_as"].endswith(r"Downloads\BL-123.pdf")
    assert api.downloads_all("maersk")["downloads"] and not api.downloads_all("nothing")["downloads"]


def test_open_only_known_files(data):
    import pytest
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    with pytest.raises(ValueError):
        api.file_open({"path": r"C:\Windows\System32\calc.exe"})
    assert api.file_open({"path": r"C:\Users\me\Docs\BL-123.pdf"}) in ({"error": "missing"}, {"ok": True})


def test_favorites_and_cleanup_skips_them(data):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    r = api.favs_set({"id": a, "on": True, "note": "the quote"})
    assert [f["id"] for f in r["favs"]] == [a] and r["favs"][0]["note"] == "the quote"
    from deskmemory import retention
    from deskmemory.privacy import Settings
    plan = retention.make_plan(api.store, tmp_path, Settings(keep_screenshots_days=1, keep_keyframes_days=1,
                                                            keep_text_days=1), now=T0 + 400 * 86400)
    assert a not in [x[0] for x in plan.to_keyframe + plan.to_drop] and a not in plan.old_captures
    assert b in plan.old_captures
    api.forget({"ids": [a]})                     # deleted on purpose: gone from favorites too
    assert api.favs_list()["favs"] == []


def test_file_name_rule(data):
    assert name_excluded(r"C:\x\Salary 2026.xlsx", ["salary"]) and not name_excluded(r"C:\salary\a.txt", ["salary"])
    ev = [FileEvent(T0, "created", r"C:\x\Salary.xlsx"), FileEvent(T0, "created", r"C:\x\a.txt")]
    assert [e.path for e in apply_folder_exclusion(ev, [], ["salary"])] == [r"C:\x\a.txt"]
    tmp_path, _ = data
    api = api_of(tmp_path)
    _events(api)
    assert api.set_privacy({"op": "count", "kind": "file", "value": "BL-123"})["past"] == 3
    t = api.delete_ticket({"secret": "4821"})["ticket"]
    r = api.set_privacy({"op": "add", "kind": "file", "value": "BL-123", "purge": True, "ticket": t})
    assert r["files"] == ["BL-123"] and r["deleted"] == 3
    assert "BL-123.pdf" not in {f["name"] for f in api.files_day(DAY)["files"]}
