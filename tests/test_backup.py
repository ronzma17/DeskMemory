import io
import json

import pytest
from PIL import Image

from screenmemory import backup
from screenmemory.crypto import load_key, open_image, write_encrypted
from screenmemory.store import Store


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
