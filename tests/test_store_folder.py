"""Where the Microsoft Store version keeps the memory (12-25).

What a Store app creates in AppData lands in the app's private storage, and uninstalling deletes
it. So the Store version starts a new memory in the user's own folder, and never renames the
website version's folder in AppData to a new name there.
"""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from deskmemory import __main__, config, instance, packaged, restore
from deskmemory.files import is_ignored


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A made-up user folder; pc(True) = this is the Store version, pc(False) = the website's."""
    for name in ("DESKMEMORY_HOME", "SCREENMEMORY_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    (tmp_path / "AppData" / "Local").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))

    def version(store: bool) -> Path:
        monkeypatch.setattr(packaged, "is_packaged", lambda: store)
        return config.default_data_dir()
    version.website = tmp_path / "AppData" / "Local" / "DeskMemory"
    version.old_name = tmp_path / "AppData" / "Local" / "ScreenMemory"
    version.store = tmp_path / "DeskMemory Data" / "DeskMemory"
    return version


def memory(folder: Path, marker: str) -> Path:
    folder.mkdir(parents=True)
    (folder / "screenmemory.db").write_text(marker)
    return folder


def marker(folder: Path) -> str:
    return (folder / "screenmemory.db").read_text()


def ready_restore(data_dir: Path, text: str) -> Path:
    target = restore.start_fresh(data_dir)
    memory(target, text)
    restore.finish_prepare(data_dir, target, {"from": "test"})
    return target


def test_each_version_starts_a_new_memory_in_its_own_place(pc):
    assert pc(False) == pc.website
    assert pc(True) == pc.store
    pc.website.mkdir()                                  # a folder without a memory doesn't count
    pc.store.mkdir(parents=True)
    assert pc(False) == pc.website and pc(True) == pc.store


def test_the_only_memory_on_the_pc_is_used_by_both(pc):
    memory(pc.website, "from the website version")
    assert pc(False) == pc(True) == pc.website
    os.replace(pc.website, pc.website.with_name("gone"))
    memory(pc.store, "from the Store version")
    assert pc(False) == pc(True) == pc.store


def test_two_memories_stay_apart(pc):
    memory(pc.website, "website")
    memory(pc.store, "store")
    assert pc(False) == pc.website and pc(True) == pc.store


def test_the_store_version_leaves_the_old_name_as_it_is(pc):
    memory(pc.old_name, "2026-11")
    assert pc(True) == pc.old_name
    assert config.migrate_old_name() == "" and marker(pc.old_name) == "2026-11"
    assert pc(False) == pc.old_name
    assert "DeskMemory" in config.migrate_old_name()    # the website version still renames it
    assert pc(True) == pc.website


@pytest.mark.parametrize("name", ["website", "old_name"])
def test_a_restore_in_the_store_version_moves_out_of_appdata(pc, name):
    here = memory(getattr(pc, name), "before")
    (here / "applock.json").write_text("{}")
    (here / "opened" / "1").mkdir(parents=True)         # an uploaded file somebody looked at
    assert pc(True) == here
    target = ready_restore(here, "restored")
    base = pc.store.parent
    assert target.parent == base                        # nothing new in AppData, which is redirected
    assert "restored test" in restore.apply_pending(here)
    assert marker(pc.store) == "restored" and (pc.store / "applock.json").exists()
    old = Path(restore.take_done(pc.store)["old"])
    assert old.parent == base and marker(old) == "before" and not (old / "opened").exists()
    assert [p.name for p in here.parent.iterdir()] == [f".{here.name}.access.lock"]
    assert pc(True) == pc(False) == pc.store            # and the website version finds it
    assert restore.apply_pending(pc.store) is None


def test_a_restore_elsewhere_stays_where_it_is(pc, monkeypatch, tmp_path):
    here = memory(pc(False), "website")                 # the website version
    ready_restore(here, "new")
    assert restore.apply_pending(here) and marker(pc.website) == "new" and not pc.store.exists()
    os.replace(pc.website, tmp_path / "away")
    here = memory(pc(True), "store")                    # the Store version in its own place
    assert here == pc.store
    ready_restore(here, "new")
    assert restore.apply_pending(here) and marker(pc.store) == "new" and not pc.website.exists()
    chosen = memory(tmp_path / "chosen", "mine")        # a folder somebody chose
    monkeypatch.setenv("DESKMEMORY_HOME", str(chosen))
    assert pc(True) == chosen
    ready_restore(chosen, "new")
    assert restore.apply_pending(chosen) and marker(chosen) == "new"


def test_a_failed_swap_never_goes_back_to_appdata(pc, monkeypatch):
    here = memory(pc.website, "before")
    pc(True)
    target = ready_restore(here, "restored")
    pc.store.mkdir()                                    # files without a memory are kept too
    (pc.store / "settings.json").write_text("{}")
    original = os.replace

    def fail(src, dst):
        if src == target:
            raise PermissionError("in use")
        original(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail)
        assert "trying again" in restore.apply_pending(here)
    assert pc(True) == pc(False) == pc.store and marker(pc.store) == "before"
    assert restore.is_ready(pc.store)["from"] == "test"
    assert restore.apply_pending(pc.store) and marker(pc.store) == "restored"
    kept = sorted(p.name for p in pc.store.parent.glob("DeskMemory.before-restore-*"))
    assert len(kept) == 2 and kept[1].endswith("-other")


def test_a_restore_waits_while_either_place_is_open(pc):
    here = memory(pc.website, "before")
    pc(True)
    ready_restore(here, "restored")
    for folder in (here, pc.store):
        with instance.data_access(folder):
            assert restore.apply_pending(here) is None
        assert marker(here) == "before"
    assert restore.apply_pending(here) and marker(pc.store) == "restored"


def test_the_start_after_a_restore_opens_the_new_place(pc, monkeypatch):
    here = memory(pc.website, "before")
    pc(True)
    ready_restore(here, "restored")
    opened = []
    monkeypatch.setattr(__main__, "_run", lambda cfg, args: opened.append(cfg.data_dir) or 0)
    assert __main__.main(["tray"]) == 0
    assert opened == [pc.store]
    assert (pc.store.parent / ".DeskMemory.access.lock").exists()


def test_the_start_after_a_restore_stays_in_the_package(pc, monkeypatch):
    """Uninstalling the Store version only closes what runs in the package's own job."""
    away, flags = 0x01000000, []
    monkeypatch.setattr(restore.sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", away, raising=False)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: flags.append(kw["creationflags"]))
    for store in (True, False):
        pc(store)
        restore.relaunch()
    assert [bool(f & away) for f in flags] == [False, True]


def test_our_own_files_are_not_file_activity(pc):
    assert is_ignored(str(pc.store / "shots" / "2026-12-25" / "a.jpg.enc"))
    assert is_ignored(str(pc.store) + ".before-restore-20261225-040431" + os.sep + "screenmemory.db")
    assert not is_ignored(str(pc.store.parent.parent / "Documents" / "DeskMemory Data.docx"))



@pytest.mark.skipif(sys.platform != "win32", reason="Windows file attributes")
def test_windows_search_does_not_read_inside(pc):
    """It never looks in AppData, but it reads the user's own folder, and a few of our files are
    not encrypted."""
    def unread(*paths):
        return all(p.stat().st_file_attributes & stat.FILE_ATTRIBUTE_NOT_CONTENT_INDEXED for p in paths)

    def letter(folder):
        (folder / "opened" / "1").mkdir(parents=True)
        (folder / "opened" / "1" / "letter.txt").write_text("sample")
        return folder, folder / "opened", folder / "opened" / "1" / "letter.txt"

    with instance.data_access(pc(True)):
        pass
    assert unread(pc.store.parent, *letter(pc.store)) and not unread(pc.store.parent.parent)
    shutil.rmtree(pc.store.parent)

    here = memory(pc.website, "before")                 # a restore moves this one in
    (here / "deskmemory.log").write_text("sample")
    assert not unread(*letter(here)) and pc(True) == here
    target = ready_restore(here, "restored")
    assert unread(target.parent, target)
    assert restore.apply_pending(here)
    old = Path(restore.take_done(pc.store)["old"])
    assert unread(pc.store, old, old / "deskmemory.log", old / "screenmemory.db")
