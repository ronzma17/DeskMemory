from deskmemory.store import Store
from deskmemory.web import Api, page_html

from test_web import T0, data  # noqa: F401  (fixture)


def api_of(tmp_path, verify="ok"):
    a = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    a.verify = lambda: verify
    a.lock.setup("4821", "pin")
    real = a.forget

    def forget(body, ticket_ok=False):                 # tests: fetch a ticket like the page does
        if not body.get("preview") and not ticket_ok and "ticket" not in body:
            body = {**body, "ticket": a.delete_ticket({"secret": "4821"})["ticket"]}
        return real(body, ticket_ok)
    a.forget = forget
    return a


def test_delete_one_screen_removes_picture_and_text(data):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    assert api.forget({"ids": [a], "preview": True}) == {"screens": 1}
    r = api.forget({"ids": [a]})
    assert r == {"deleted": 1, "pictures": 1}
    assert not (tmp_path / "shots/d/a.jpg.enc").exists()
    assert api.capture(a) is None
    assert api.search("CMAU1234567")["hits"]          # b still has the same line


def test_delete_some_hours_takes_screens_files_and_day_notes(data):
    tmp_path, (a, b, c) = data
    api = api_of(tmp_path)
    from datetime import datetime
    d = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")
    api.store.set_meta("diary:" + d, "{}")
    assert api.forget({"start": T0, "end": T0 + 120, "preview": True})["screens"] == 2
    api.forget({"start": T0, "end": T0 + 120})
    assert not api.search("CMAU1234567")["hits"]
    assert api.search("Booking")["hits"]              # c is later: kept
    assert api.store.get_meta("diary:" + d) is None   # the summary was written from them


def test_delete_everything_keeps_settings(data):
    tmp_path, ids = data
    api = api_of(tmp_path)
    api.set_settings({"theme": "dark"})
    assert api.forget({"all": True, "preview": True})["screens"] == 3
    api.forget({"all": True})
    assert api.store.stats()["captures"] == 0
    assert not api.search("Booking")["hits"] and not (tmp_path / "shots").exists()
    assert api.settings()["theme"] == "dark"


def test_delete_everything_leaves_no_table_out(data):
    """A row in each of them, also in those that come with a later version: Store.delete_everything has to know it."""
    from deskmemory import uploads
    tmp_path, ids = data
    api = api_of(tmp_path)
    uploads.ensure(api.store)
    conn = api.store.conn
    tables = [name for name, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
              if name != "meta" and "_fts" not in name and not name.startswith("sqlite_")]
    assert {"captures", "chats", "projects", "project_items", "memories", "talks"} < set(tables)
    for table in tables:
        kinds = [row[2] for row in conn.execute(f"PRAGMA table_info({table})")]
        conn.execute(f"INSERT OR IGNORE INTO {table} VALUES ({','.join('?' * len(kinds))})",
                     [ids[0] if kind in ("INTEGER", "REAL") else "{}" for kind in kinds])
    conn.commit()
    assert all(conn.execute(f"SELECT 1 FROM {table}").fetchone() for table in tables)
    api.forget({"all": True})
    assert [table for table in tables if conn.execute(f"SELECT 1 FROM {table}").fetchone()] == []


def test_exclude_an_app_and_delete_its_past(data):
    tmp_path, ids = data
    api = api_of(tmp_path)
    p = api.privacy()
    assert {x["app"] for x in p["seen"]} >= {"excel.exe", "chrome.exe"} or p["seen"] == []
    assert api.set_privacy({"op": "count", "kind": "app", "value": "EXCEL"})["past"] == 2
    r = api.set_privacy({"op": "add", "kind": "app", "value": "EXCEL", "purge": True,
                         "ticket": api.delete_ticket({"secret": "4821"})["ticket"]})
    assert r["apps"] == ["EXCEL.exe"] and r["deleted"] == 2
    assert not api.search("CMAU1234567")["hits"]
    api.set_privacy({"op": "add", "kind": "site", "value": "https://www.chase.com/login"})
    assert api.privacy()["sites"] == ["chase.com"]
    assert api.set_privacy({"op": "remove", "kind": "app", "value": "excel.exe"})["apps"] == []


def test_font_size_reaches_the_page_before_it_draws(tmp_path):
    api = api_of(tmp_path)
    assert api.set_settings({"font": "xl"})["font"] == "xl"
    assert b'data-font="xl"' in page_html(tmp_path)
    assert api.set_settings({"font": "huge"})["font"] == "xl"


def test_deleting_needs_the_pin_each_time(data):
    import pytest
    tmp_path, (a, b, c) = data
    api = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    api._who = lambda: {"hello": True, "email": False, "to": "", "free": False}
    with pytest.raises(PermissionError):
        api.forget({"ids": [a]})                              # no ticket
    assert api.delete_ticket({})["error"] == "no_pin"         # the page helps set one first
    api.lock.setup("4821", "pin")
    assert api.delete_ticket({"secret": "0000"})["error"] == "wrong"
    tk = api.delete_ticket({"secret": "4821"})["ticket"]
    api.forget({"ids": [a], "ticket": tk})
    with pytest.raises(PermissionError):
        api.forget({"ids": [b], "ticket": tk})                # one ticket, one deletion
    tk = api.delete_ticket({"secret": "4821"})["ticket"]
    assert api.forget({"ranges": [[T0 - 10, T0 + 30], [T0 + 30, T0 + 10 ** 6]], "ticket": tk})["deleted"] == 2


def test_chat_rename_and_export(tmp_path, monkeypatch):
    api = api_of(tmp_path)
    with api.store.lock, api.store.conn:
        api.store.conn.execute("INSERT INTO chats (id, title, updated, turns) VALUES ('c1', 'old', 1, '[]')")
    assert api.chat_rename({"id": "c1", "title": "  Q4   report "})["chats"][0]["title"] == "Q4 report"
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    (tmp_path / "Downloads").mkdir()
    p1 = api.export_text({"name": "Q4: report?", "text": "hi"})["path"]
    p2 = api.export_text({"name": "Q4: report?", "text": "hi"})["path"]
    assert p1.endswith("Q4 report.md")
    assert p1 != p2 and open(p2, encoding="utf-8").read() == "hi"


def test_no_pin_and_nothing_to_check_with_typing_is_enough(data):
    tmp_path, (a, b, c) = data
    api = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    api._who = lambda: {"hello": False, "email": False, "to": "", "free": True}
    tk = api.delete_ticket({})["ticket"]                     # not signed in, no Windows Hello
    assert api.forget({"ids": [a], "ticket": tk})["deleted"] == 1
    api.lock.setup("4821", "pin")                             # but a PIN, once set, is asked for
    assert api.delete_ticket({})["error"] == "wrong"


def test_picked_programs_and_editing_the_lists(tmp_path):
    import pytest
    from deskmemory.web import program_of
    assert program_of(r"C:\Program Files\Tencent\WeChat\WeChat.exe") == "WeChat.exe"
    with pytest.raises(ValueError):
        program_of(r"C:\Users\me\notes.txt")
    api = api_of(tmp_path)
    api.set_privacy({"op": "add", "kind": "app", "value": r"C:\Program Files\Tencent\WeChat\WeChat.exe"})
    private = tmp_path / "Private"
    private.mkdir()
    api.set_privacy({"op": "add", "kind": "folder", "value": str(private) + "\\"})
    api.set_privacy({"op": "add", "kind": "title", "value": "Bank"})
    api.set_privacy({"op": "add", "kind": "title", "value": "Chase"})
    p = api.privacy()
    assert p["apps"] == ["WeChat.exe"] and p["folders"] == [str(private)]
    p = api.set_privacy({"op": "rename", "kind": "title", "value": "Bank", "to": "Bank of America"})
    assert p["titles"] == ["Bank of America", "Chase"]
    p = api.set_privacy({"op": "rename", "kind": "title", "value": "Chase", "to": "bank of america"})
    assert p["titles"] == ["Bank of America"]                  # the same as another: merged


def _roomy_disk(monkeypatch):
    import shutil
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage._replace(total=usage.used + 80_000_000_000, free=80_000_000_000))


def test_shortcuts_and_storage(data, monkeypatch):
    _roomy_disk(monkeypatch)
    tmp_path, ids = data
    api = api_of(tmp_path)
    assert api.settings()["shortcuts"] == {}
    assert api.set_settings({"shortcuts": {"palette": "Ctrl+J", "search": ""}})["shortcuts"] == {"palette": "Ctrl+J", "search": ""}
    st = api.storage()
    assert st["bytes"] > 0 and st["tidy"] is False and st["keep_shots"] == 7
    r = api.storage_auto({"on": True})
    assert r["tidy"] is True and r["tidy_next"] > __import__("time").time() + 6 * 86400   # 12-10: weekly by default
    from deskmemory import retention
    assert not retention.auto_due(api.store)                       # first one a week from now
    assert retention.auto_due(api.store, now=__import__("time").time() + 15 * 86400)
    assert api.storage_auto({"on": False})["tidy"] is False


def test_a_renamed_excluded_folder_is_followed(tmp_path):
    from deskmemory.files import FileEvent, FileWatcher, renamed_exclusions
    from deskmemory.privacy import load_settings, save_settings
    s = load_settings(tmp_path); s.exclude_folders = [str(tmp_path / "Private")]; save_settings(tmp_path, s)
    ev = [FileEvent(1.0, "moved", str(tmp_path / "Secret"), src_path=str(tmp_path / "Private"), is_dir=True),
          FileEvent(1.0, "moved", str(tmp_path / "b.txt"), src_path=str(tmp_path / "a.txt"))]
    assert renamed_exclusions(ev, s.exclude_folders) == [(str(tmp_path / "Private"), str(tmp_path / "Secret"))]
    store = Store(tmp_path / "screenmemory.db")
    w = FileWatcher(tmp_path / "screenmemory.db", [tmp_path], exclude_folders=s.exclude_folders)
    w._follow_renames(ev, store)
    assert load_settings(tmp_path).exclude_folders == [str(tmp_path / "Secret")]
    assert w.exclude_folders == [str(tmp_path / "Secret")]
    import json
    n = json.loads(store.get_meta("notices"))
    assert n[-1]["kind"] == "folder" and n[-1]["args"][1] == str(tmp_path / "Secret")


def test_one_click_clean_up(tmp_path, monkeypatch):
    import subprocess, sys
    home = tmp_path / "home"
    # Keep demo dates fixed for marketing screenshots, but use recent days here.
    subprocess.run([sys.executable, "-c",
                    "from tools import make_demo_data as demo; "
                    "demo.DAY0 = demo.datetime.now() - demo.timedelta(days=3); "
                    "raise SystemExit(demo.main())", str(home)], check=True, capture_output=True)
    from deskmemory.config import Config
    monkeypatch.setenv("DESKMEMORY_HOME", str(home))
    cfg = Config()
    api = Api(Store(cfg.db_path, threads=True), cfg.data_dir)
    try:
        st = api.storage()
        assert st["shots_full"] > 0 and st["shots_key"] == 0
        p = api.storage_plan()
        by = {c["keep"]: c for c in p["choices"]}
        assert set(by) == {7, 3, 1} and by[7]["shots"] == 0 and by[1]["shots"] > 0 and by[1]["free"] > 0
        r = api.storage_clean({**by[1], "smart_storage": True})
        assert r["tidy"] is False and r["shots_full"] < st["shots_full"]   # once; no automatic clean-up
        assert api.search("DMOU4471180")["hits"]          # text stays searchable
        assert api.storage_plan()["choices"][-1]["shots"] == 0
    finally:
        api.store.close()


def test_only_new_entries_show_on_the_privacy_page(tmp_path, monkeypatch):
    import time as _t
    api = api_of(tmp_path)
    api.set_privacy({"op": "add", "kind": "title", "value": "Old"})
    d = api._priv_added(); d["title|old"] -= 2 * 86400
    api.store.set_meta("privacy_added", __import__("json").dumps(d))
    api.set_privacy({"op": "add", "kind": "title", "value": "New"})
    p = api.privacy()
    assert p["titles"] == ["Old", "New"] and p["recent"]["title"] == ["New"]
    assert api.storage()["disk"] > 0


def test_storage_settings(data):
    import pytest
    tmp_path, ids = data
    api = api_of(tmp_path)
    r = api.storage_settings({"every": 7, "keep_shots": 14, "keep_keys": 1095, "keep_text": 365, "warn_low": False})
    assert r["every"] == 7 and r["keep_shots"] == 14 and r["keep_keys"] == 1095 and r["keep_text"] == 365 and r["warn_low"] is False
    with pytest.raises(ValueError):
        api.storage_settings({"every": 2})
    from deskmemory import retention
    api.storage_auto({"on": True})
    assert not retention.auto_due(api.store, now=__import__("time").time() + 6 * 86400)
    assert retention.auto_due(api.store, now=__import__("time").time() + 8 * 86400)
    assert all(len(d["day"]) == 10 for d in r["top_days"])


def test_view_as_admins_only(data):
    import pytest
    tmp_path, ids = data
    api = api_of(tmp_path)
    with pytest.raises(PermissionError):
        api.set_preview({"state": "free"})
    api.store.set_meta("dev:preview", "max")
    assert not api.set_preview({"state": "off"})["preview"]      # anyone can leave a preview
    api.store.set_meta("dev:admin", "1")
    me = api.set_preview({"state": "guest"})
    assert me["signed_in"] is False and me["can_preview"] and me["preview"] == "guest"
    assert api.set_preview({"state": "free"})["plan"] == "free"
    assert not api.set_preview({"state": "off"})["preview"]
    with pytest.raises(ValueError):
        api.set_preview({"state": "nope"})


def test_cleanup_on_by_default_for_new_installs_only(tmp_path, data, monkeypatch):
    """12-10: a brand-new install starts with weekly automatic clean-up; one with data from before stays off."""
    from deskmemory import retention
    _roomy_disk(monkeypatch)
    (tmp_path / "new").mkdir()
    fresh = api_of(tmp_path / "new")
    S = fresh.storage()
    assert S["tidy"] and S["every"] == 7
    assert not retention.auto_due(fresh.store)                  # the first one is a week away
    old_dir, _ = data                                           # already has screenshots, never chose
    old = api_of(old_dir)
    assert not old.storage()["tidy"]
    old.storage_auto({"on": False}); old.storage_auto({"on": True})
    assert old.storage()["tidy"]                                # the user's choice sticks


def test_clean_up_can_run_every_day_or_every_3_days(data):
    """12-10: for computers short on space."""
    import time
    from deskmemory import retention
    tmp_path, ids = data
    api = api_of(tmp_path)
    api.storage_auto({"on": True})
    now = time.time()
    for days in (1, 3):
        assert api.storage_settings({"every": days})["every"] == days
        api.store.set_meta(retention.LAST_AUTO, str(now))
        assert not retention.auto_due(api.store, now=now + days * 86400 - 60)
        assert retention.auto_due(api.store, now=now + days * 86400 + 60)
