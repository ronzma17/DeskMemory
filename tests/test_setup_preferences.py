import sys
import pytest
from deskmemory.config import installer_language
from deskmemory.privacy import load_settings

@pytest.mark.parametrize("lang", ["en", "zh-Hans"])
def test_installed_first_run(tmp_path, monkeypatch, lang):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "program" / "DeskMemory.exe"))
    marker = tmp_path / "DeskMemory.setup"
    marker.write_text(lang, encoding="ascii")
    assert installer_language() == lang
    data = tmp_path / "data"
    data.mkdir()
    assert load_settings(data).ui_lang == lang
    marker.write_text("en" if lang != "en" else "zh-Hans", encoding="ascii")
    assert load_settings(data).ui_lang == lang

def test_no_setup_marker_for_portable_build(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "program" / "DeskMemory.exe"))
    assert installer_language() is None
    (tmp_path / "DeskMemory.setup").write_text("bad", encoding="ascii")
    assert installer_language() is None
