"""Store (MSIX) install detection (12-08). On the test machine we're never packaged."""
from deskmemory import packaged
from deskmemory.store import Store
from deskmemory.web import Api


def test_not_packaged_here():
    assert packaged.is_packaged() is False


def test_store_install_lets_the_store_do_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(packaged, "is_packaged", lambda: True)
    api = Api(Store(tmp_path / "db.sqlite", threads=True), tmp_path)
    assert api.update_check(force=True) == {"store": True}      # never asks GitHub
    assert api.changelog()["store"] is True
