"""Exercise the CLI against a synthetic memory. No viewer or OS keychain."""
import io
from random import Random
import tempfile
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import __main__ as cli
from deskmemory import crypto, osopen, privacy, retention
from deskmemory.config import Config
from deskmemory.store import Store


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    (tmp_path / crypto.KEY_FILE).write_bytes(bytes(range(32)))
    monkeypatch.setattr(crypto, "_unprotect", lambda key: key)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    return Config(tmp_path)


def test_stats_mixed_formats_and_text_only(cfg, capsys):
    store = Store(cfg.db_path)
    try:
        for ts, name in enumerate(["full.jpg.enc", "full.avif.enc", "key.thumb.webp.enc", "old.jpg", ""], 1):
            rel = f"shots/day/{name}" if name else ""
            if name:
                path = cfg.data_dir / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bytes(250_000))
            store.add(ts=ts, image_path=rel, dhash=str(ts), app="Editor",
                      window_title="Document", size=(100, 50), text="Example")
        (cfg.shots_dir / "day/unfinished.jpg.enc.tmp").write_bytes(bytes(200_000))
    finally:
        store.close()
    assert cli._run(cfg, SimpleNamespace(cmd="stats")) == 0
    assert "1.0 MB  (3 full, 1 key, 1 text only)" in capsys.readouterr().out


@pytest.mark.parametrize(("fmt", "suffix"), [("JPEG", ".jpg"), ("WEBP", ".webp"), ("AVIF", ".avif")])
def test_show_uses_image_bytes_and_cleans_up(cfg, monkeypatch, fmt, suffix):
    viewer = cfg.data_dir / "DeskMemory-view"
    viewer.mkdir()
    for name in ["1.jpg", "2-test.webp", "3-test.avif"]:
        (viewer / name).write_bytes(b"stale")
    raw = io.BytesIO()
    Image.new("RGB", (100, 50), "navy").save(raw, fmt)
    rel = "shots/day/unknown.thumb.jpg.enc"
    key = bytes(range(32))
    crypto.write_encrypted(key, cfg.data_dir / rel, raw.getvalue())
    opened = []

    def inspect(path):
        assert path.suffix == suffix and path.read_bytes() == raw.getvalue()
        opened.append(path)

    def unavailable(path):
        raise OSError("no viewer")

    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(cli, "VIEW_SECONDS", 0)
    monkeypatch.setattr(osopen, "open_path", inspect)
    assert cli.show_cmd(cfg, SimpleNamespace(key=key), 7, rel) == 0
    assert len(opened) == 1 and not list(viewer.iterdir())
    monkeypatch.setattr(osopen, "open_path", unavailable)
    with pytest.raises(OSError, match="no viewer"):
        cli.show_cmd(cfg, SimpleNamespace(key=key), 7, rel)
    assert not list(viewer.iterdir())


def test_keep_reports_active_rule_and_effective_budget(cfg, capsys, monkeypatch):
    import shutil
    usage = shutil.disk_usage(".")
    monkeypatch.setattr(shutil, "disk_usage", lambda _: usage._replace(free=20_000_000_000))
    privacy.save_settings(cfg.data_dir, privacy.Settings(smart_storage=True, recent_budget_mb=650,
                                                       key_budget_mb=40))
    store = Store(cfg.db_path)
    try:
        args = SimpleNamespace(what=None)
        cli.keep_cmd(cfg, args, store)
        assert "Automatic cleanup is off" in capsys.readouterr().out
        store.set_meta(retention.CONFIRMED, "1")
        store.set_meta(retention.EVERY, "7")
        cli.keep_cmd(cfg, args, store)
        out = capsys.readouterr().out
        assert "650 MB/day" in out and "40 MB/day" in out and "25 GB" in out
        assert "effective key budget 33 MB/day" in out and "10 min" not in out
        cli.keep_cmd(cfg, SimpleNamespace(what="width", days=960), store)
        assert "only when smart storage is off" in capsys.readouterr().out
        settings = privacy.load_settings(cfg.data_dir)
        settings.smart_storage = False
        privacy.save_settings(cfg.data_dir, settings)
        cli.keep_cmd(cfg, args, store)
        out = capsys.readouterr().out
        assert "10 min" in out and "960 px" in out and "MB/day" not in out
    finally:
        store.close()


def test_smart_cleanup_previews_real_file_size_and_preserves_data(cfg, monkeypatch, capsys):
    privacy.save_settings(cfg.data_dir, privacy.Settings(smart_storage=True))
    store = Store(cfg.db_path)
    try:
        store.set_meta(retention.EVERY, "1")
        rel = "shots/day/frame.webp.enc"
        buf = io.BytesIO()
        image = Image.frombytes("RGB", (320, 180), Random(87).randbytes(320 * 180 * 3))
        image.save(buf, "WEBP", lossless=True)
        crypto.write_encrypted(store.key, cfg.data_dir / rel, buf.getvalue())
        mb = (cfg.data_dir / rel).stat().st_size / 1e6
        cid = store.add(ts=time.time() - 10 * retention.DAY, image_path=rel, dhash="11",
                        app="Editor", window_title="Note", size=image.size, text="Saved")
        monkeypatch.setattr(retention, "thumb_estimate", lambda _: pytest.fail("JPEG estimate"))
        monkeypatch.setattr("builtins.input", lambda: "no")
        assert cli.cleanup_cmd(cfg, store, SimpleNamespace(yes=False)) == 0
        assert f"{mb:.1f} MB -> {mb:.1f} MB (selected at original resolution)" in capsys.readouterr().out
        assert store.get(cid)[1] == rel
        assert cli.cleanup_cmd(cfg, store, SimpleNamespace(yes=True)) == 0
        assert "Automatic cleanup runs daily." in capsys.readouterr().out
        path = cfg.data_dir / store.get(cid)[1]
        assert path.name == "frame.thumb.webp.enc"
        assert crypto.decrypt_bytes(store.key, path.read_bytes()) == buf.getvalue()
    finally:
        store.close()
