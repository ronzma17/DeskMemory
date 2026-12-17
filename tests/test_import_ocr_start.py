"""Cold-start image imports with fake native readers and a real encrypted local index."""
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from deskmemory import mac_native, ocr, web
from deskmemory.store import Store


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    store = Store(tmp_path / "screenmemory.db", bytes(range(32)))
    try:
        yield web.Api(store, tmp_path)
    finally:
        store.close()


def png():
    buf = io.BytesIO()
    Image.new("RGB", (32, 20), "blue").save(buf, format="PNG")
    return buf.getvalue()


def platform(monkeypatch, name):
    # Avoid changing the real platform for crypto, filesystem and test runner.
    for module in (web, ocr):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform=name))


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_first_import_searches_before_selecting_any_text(local, monkeypatch, system):
    platform(monkeypatch, system)
    opened = []

    class Reader:
        max_dim = 4096

        def __init__(self, language="multilingual"):
            self.language = language
            opened.append(language)

        def fit(self, image):
            return image

        async def read_bytes_async(self, raw):
            assert raw[:2] == b"BM"
            return "Receipt7251", [[("Receipt7251", (1, 1, 20, 6))]]

    monkeypatch.setattr(mac_native, "VisionOcr", Reader)
    monkeypatch.setattr(ocr, "WindowsOcr", Reader)
    local.upload("notes.txt", b"no OCR required", 1)
    assert not opened
    first = local.upload("first.png", png(), 2)
    assert first["kind"] == "picture"
    assert [hit["id"] for hit in local.search("Receipt7251")["hits"]] == [first["id"]]
    assert local.capture_words(first["id"])["lines"][0][0]["t"] == "Receipt7251"
    local.upload("second.png", png(), 3)
    assert opened == (["multilingual"] if system == "darwin" else ["en-US", "zh-Hans-CN", "zh-Hant-TW"])


def test_failed_vision_init_keeps_photo_private_and_retries(local, monkeypatch, capsys):
    platform(monkeypatch, "darwin")

    def unavailable():
        raise RuntimeError("test-secret@example.invalid")

    monkeypatch.setattr(mac_native, "VisionOcr", unavailable)
    first = local.upload("first.png", png(), 1)
    assert first["kind"] == "picture" and local.image(first["id"])
    assert local.capture(first["id"])["text"] == "first.png"
    assert local.capture_words(first["id"]) == {"error": "no_ocr", "lines": []}
    assert "test-secret" not in str(capsys.readouterr())
    monkeypatch.setattr(ocr, "MultiOcr", lambda: SimpleNamespace(recognize=lambda img: "Recovered123"))
    second = local.upload("second.png", png(), 2)
    assert "Recovered123" in local.capture(second["id"])["text"]
