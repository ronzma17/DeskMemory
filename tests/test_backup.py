import io
import json
import ntpath
import os
import zipfile

import pytest
from PIL import Image

from deskmemory import backup
from deskmemory.crypto import load_key, open_image, write_encrypted
from deskmemory.store import Store


@pytest.mark.parametrize("suffix", ["webp", "bands.dmr"])
def test_backup_can_read_anchor_before_closing_zip(tmp_path, monkeypatch, suffix):
    # Exercise Windows name normalization in zipfile even on POSIX CI.
    class WindowsPaths:
        path = ntpath
        sep, altsep = ntpath.sep, ntpath.altsep

        def __getattr__(self, name):
            return getattr(os, name)

    monkeypatch.setattr(zipfile, "os", WindowsPaths())
    key = bytes(range(32))
    rel = f"shots/day/102030_000-1234567890abcdef1234.{suffix}.enc"
    path = tmp_path / rel
    path.parent.mkdir(parents=True)
    write_encrypted(key, path, b"synthetic anchor")
    encrypted = path.read_bytes()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        backup._write_media(z, tmp_path, key, path, partial=False)
        # Export checks a delta against the archived anchor while still writing.
        assert z.read(rel) == encrypted
    with zipfile.ZipFile(buf) as z:
        assert z.namelist() == [rel]
        assert z.read(rel) == encrypted


def test_code_shape_and_forgiving_typing():
    code = backup.new_code()
    assert len(code) == 24 and code.count("-") == 4
    assert set(code.replace("-", "")) <= set(backup.ALPHABET)
    assert backup.new_code() != code
    # lower case, spaces, O for 0, I/L for 1: all mean the same code
    assert backup.normalize_code("7kqm 2wxp-h9dc-t4rb-mn3f") == "7KQM2WXPH9DCT4RBMN3F"
    assert backup.normalize_code("O1-IL") == backup.normalize_code("01-11")


def test_wrap_unwrap_and_wrong_code():
    master = bytes(range(32))
    code = backup.new_code()
    blob = backup.wrap_key(master, code)
    assert master not in blob
    assert backup.unwrap_key(blob, code.lower().replace("-", "")) == master
    with pytest.raises(ValueError, match="wrong recovery code"):
        backup.unwrap_key(blob, backup.new_code())


def make_data(d):
    """A small data folder like the real one: key, database, one screenshot, settings."""
    key = load_key(d)
    s = Store(d / "screenmemory.db")
    (d / "shots" / "2026-11-24").mkdir(parents=True)
    buf = io.BytesIO()
    Image.new("RGB", (8, 6), "blue").save(buf, "JPEG")
    rel = "shots/2026-11-24/120000_000.jpg.enc"
    write_encrypted(key, d / rel, buf.getvalue())
    s.add(ts=1.0, image_path=rel, dhash="0", app="x.exe", window_title="T", size=(8, 6),
          text="Container CMAU1234567")
    s.close()
    (d / "settings.json").write_text(json.dumps({"version": 2, "exclude_apps": ["Secret.exe"]}))
    return key, rel


def test_export_then_import_on_a_new_pc(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    key, rel = make_data(old)
    code = backup.new_code()
    with pytest.raises(RuntimeError, match="recovery code first"):
        backup.export_all(old, old / "screenmemory.db", key, tmp_path / "b.smbak")
    backup.save_recovery(old, key, code)
    r = backup.export_all(old, old / "screenmemory.db", key, tmp_path / "b.smbak")
    assert r["screenshots"] == 1
    raw = (tmp_path / "b.smbak").read_bytes()
    assert b"CMAU1234567" not in raw and b"Secret.exe" not in raw      # nothing readable

    with pytest.raises(ValueError):
        backup.import_all(tmp_path / "b.smbak", new, backup.new_code())  # wrong code
    assert not (new / "screenmemory.db").exists()                       # ...wrote nothing

    backup.import_all(tmp_path / "b.smbak", new, code)
    assert load_key(new) == key                                         # key works here now
    s = Store(new / "screenmemory.db")
    assert s.search("CMAU1234567")
    s.close()
    assert open_image(key, new / rel).size == (8, 6)
    assert "Secret.exe" in (new / "settings.json").read_text()
    with pytest.raises(RuntimeError, match="already has data"):         # never overwrites
        backup.import_all(tmp_path / "b.smbak", new, code)


def test_export_while_another_connection_writes(tmp_path):
    """The snapshot is consistent even if the recorder keeps writing."""
    d = tmp_path / "d"
    d.mkdir()
    key, _ = make_data(d)
    backup.save_recovery(d, key, "AAAA-BBBB-CCCC-DDDD-EEEE")
    writer = Store(d / "screenmemory.db")                 # stays open, like the recorder
    writer.add(ts=2.0, image_path="", dhash="0", app="x.exe", window_title="T", size=(1, 1),
               text="Booking ABC987654")
    backup.export_all(d, d / "screenmemory.db", key, tmp_path / "live.smbak")
    writer.close()
    backup.import_all(tmp_path / "live.smbak", tmp_path / "restored", "AAAA-BBBB-CCCC-DDDD-EEEE")
    s = Store(tmp_path / "restored" / "screenmemory.db")
    assert s.search("ABC987654")
    s.close()


def test_local_restore_migrates_old_windows_capture_paths(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    key, rel = make_data(old)
    s = Store(old / "screenmemory.db")
    with s.conn:
        s.conn.execute("UPDATE captures SET image_path = ?", (rel.replace("/", "\\"),))
    s.close()
    archive = tmp_path / "local.smbak"
    backup.export_all(old, old / "screenmemory.db", key, archive, with_recovery=False)
    assert backup.import_all(archive, new, master=key)["text_only"] == 0
    restored = Store(new / "screenmemory.db")
    try:
        assert restored.conn.execute("SELECT image_path FROM captures").fetchone()[0] == rel
        assert open_image(key, new / rel).size == (8, 6)
    finally:
        restored.close()


@pytest.mark.parametrize("bad", [r"shots\..\escape.enc", r"uploads\C:\outside", "/shots/a.enc",
                                 r"\\server\shots\a", "shots/../settings.json", "settings.json"])
def test_unsafe_media_path_is_never_migrated(tmp_path, bad):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    key, _ = make_data(old)
    s = Store(old / "screenmemory.db")
    with s.conn:
        s.conn.execute("UPDATE captures SET image_path = ?", (bad,))
    s.close()
    archive = tmp_path / "local.smbak"
    backup.export_all(old, old / "screenmemory.db", key, archive, with_recovery=False)
    with pytest.raises(ValueError, match="bad path"):
        backup.import_all(archive, new, master=key)


def test_auto_backup_due_and_rotation(tmp_path):
    from deskmemory.privacy import Settings
    d = tmp_path / "d"
    d.mkdir()
    key, _ = make_data(d)
    backup.save_recovery(d, key, "AAAA-BBBB-CCCC-DDDD-EEEE")
    s = Settings(backup_folder=str(tmp_path / "bk"), backup_every_days=7, backup_keep=2)
    store = Store(d / "screenmemory.db")
    assert not backup.backup_due(store, Settings(), 1e9)         # no folder = off
    assert backup.backup_due(store, s, 1e9)                      # never backed up yet
    (tmp_path / "bk").mkdir()
    (tmp_path / "bk" / "my-own-file.smbak").write_text("not ours")
    for day in range(4):
        backup.auto_backup(store, d, d / "screenmemory.db", s, now=1e9 + day * 7 * 86400)
    assert not backup.backup_due(store, s, 1e9 + 3 * 7 * 86400 + 86400)   # 1 day later
    names = sorted(p.name for p in (tmp_path / "bk").iterdir())
    autos = [n for n in names if n.startswith(backup.AUTO_PREFIX)]
    assert len(autos) == 2 and "my-own-file.smbak" in names   # keeps 2, never touches others
    store.close()


def test_days_command_lists_recorded_days(tmp_path, capsys):
    from datetime import datetime
    from deskmemory.__main__ import days_cmd
    from deskmemory.store import Store
    s = Store(tmp_path / "t.db", bytes(range(32)))
    t = datetime(2026, 11, 17, 9, 0).timestamp()
    for i, off in enumerate([0, 60, 120, 3 * 3600]):        # 2 min recorded, then a gap
        s.add(ts=t + off, image_path="", dhash=str(i), app="a", window_title="w",
              size=(1, 1), text=f"x{i}")
    s.add(ts=t + 86400, image_path="", dhash="z", app="a", window_title="w", size=(1, 1), text="y")
    assert days_cmd(s) == 0
    out = capsys.readouterr().out
    assert "2026-11-17 Tue  09:00  12:00     0.0 h        4" in out and "2 day(s)" in out
