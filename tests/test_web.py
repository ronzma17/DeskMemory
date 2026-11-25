import io
import json
import urllib.error
import urllib.request

import pytest
from PIL import Image

from screenmemory.config import Config
from screenmemory.crypto import load_key, write_encrypted
from screenmemory.store import Store
from screenmemory.web import Api, WebUI

T0 = 1_795_000_000.0   # 2026-11-17, a fixed moment


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SCREENMEMORY_HOME", str(tmp_path))
    key = load_key(tmp_path)
    s = Store(tmp_path / "screenmemory.db")
    (tmp_path / "shots" / "d").mkdir(parents=True)
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(buf, "JPEG")
    write_encrypted(key, tmp_path / "shots/d/a.jpg.enc", buf.getvalue())
    a = s.add(ts=T0, image_path="shots/d/a.jpg.enc", dhash="0", app="excel.exe",
              window_title="Book1", size=(40, 30), text="Container CMAU1234567")
    b = s.add(ts=T0 + 60, image_path="", dhash="1", app="excel.exe", window_title="Book1",
              size=(40, 30), text="Container CMAU1234567\nweight 28,000 kg")
    c = s.add(ts=T0 + 900, image_path="", dhash="2", app="chrome.exe", window_title="Gmail",
              size=(40, 30), text="Booking ABC")
    s.close()
    return tmp_path, (a, b, c)


def test_api_search_capture_image_day(data):
    d, (a, b, c) = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    r = api.search("CMAU1234567")
    assert len(r["hits"]) == 1 and r["hits"][0]["frames"] == 2 and "[CMAU1234567]" in r["hits"][0]["snippet"]
    cap = api.capture(b)
    assert cap["prev"] == a and cap["next"] == c and "28,000" in cap["text"] and cap["image"] == ""
    assert Image.open(io.BytesIO(api.image(a))).size == (40, 30)   # decrypted in memory
    assert api.image(b) is None                                      # no image (keep rules)
    from datetime import datetime
    day = api.day(datetime.fromtimestamp(T0).strftime("%Y-%m-%d"))
    assert [x["count"] for x in day["sessions"]] == [2, 1]           # excel x2, then chrome
    assert day["sessions"][0]["cover"] == a


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read()


def test_http_needs_token_and_local_host(data):
    ui = WebUI(Config(), port=18765).start()
    base = f"http://127.0.0.1:{ui.port}"
    try:
        with pytest.raises(urllib.error.HTTPError) as e:              # no token
            get(base + "/api/stats")
        assert e.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as e:              # wrong token
            get(base + "/api/stats?t=guess")
        assert e.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as e:              # DNS rebinding: evil host
            get(base + f"/api/stats?t={ui.token}", {"Host": f"evil.com:{ui.port}"})
        assert e.value.code == 403
        code, body = get(base + f"/api/search?q=CMAU1234567&t={ui.token}")
        assert code == 200 and json.loads(body)["hits"]
        code, body = get(base + "/", {"X-Token": ui.token})
        assert code == 200 and b"ScreenMemory" in body
    finally:
        ui.stop()
