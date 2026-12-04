import io
import json
import urllib.error
import urllib.request

import pytest
from PIL import Image

from deskmemory.config import Config
from deskmemory.crypto import load_key, write_encrypted
from deskmemory.store import Store
from deskmemory.web import Api, WebUI

T0 = 1_795_000_000.0   # 2026-11-17, a fixed moment


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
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
        assert code == 200 and b"DeskMemory" in body
    finally:
        ui.stop()


def post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, json.loads(r.read())


def test_settings_me_and_post_ask(data, monkeypatch):
    from deskmemory import __main__ as cli
    from deskmemory.ask import Answer
    seen = {}

    class FakeAsker:
        auto = {"simple": "lite", "hard": "flash"}

        def __init__(self):
            self.provider = type("P", (), {"model": "lite", "spent": 2})()

        def ask(self, q, history=None):
            seen.update(q=q, model=self.provider.model, auto=self.auto)
            return Answer(text="ok", model=self.provider.model)
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (FakeAsker(), ""))
    ui = WebUI(Config(), port=18766).start()
    base, tok = f"http://127.0.0.1:{ui.port}", {"X-Token": ui.token}
    try:
        with pytest.raises(urllib.error.HTTPError) as e:              # POST needs the token too
            post(base + "/api/settings", {"lang": "zh-Hant"})
        assert e.value.code == 403
        assert json.loads(get(base + "/api/settings", tok)[1])["lang"] == "en"   # English first
        assert post(base + "/api/settings", {"lang": "zh-Hant"}, tok)[1]["lang"] == "zh-Hant"
        assert post(base + "/api/settings", {"lang": "klingon"}, tok)[1]["lang"] == "zh-Hant"
        me = json.loads(get(base + "/api/me", tok)[1])
        assert me["signed_in"] is False and me["login"]["running"] is False
        code, r = post(base + "/api/ask", {"q": "whose is CMAU1234567?", "c": "x1", "model": "flash",
                                           "attach": {"name": "list.csv", "text": "CMAU1234567,ACME"}}, tok)
        assert r["answer"] == "ok" and r["model"] == "flash"
        assert seen["auto"] is None and seen["model"] == "flash"        # picked model wins
        assert "[Attached file: list.csv]" in seen["q"] and "ACME" in seen["q"]
        assert ui.api.chats["x1"][0][0] == "whose is CMAU1234567?"      # history keeps the plain question
        with pytest.raises(urllib.error.HTTPError) as e:
            post(base + "/api/ask", {"q": "x" * 400_000}, tok)
        assert e.value.code == 413
    finally:
        ui.stop()


def test_summaries_follow_the_language(data, monkeypatch):
    from deskmemory import diary
    from deskmemory.privacy import Settings, save_settings
    tmp, _ = data
    st = Settings()
    st.ui_lang = "zh-Hant"
    save_settings(tmp, st)
    got = {}
    monkeypatch.setattr(diary, "summarize", lambda store, prov, d, lang="": got.update(lang=lang) or {})
    from deskmemory import __main__ as cli
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (type("A", (), {
        "auto": None, "provider": type("P", (), {"model": "m"})()})(), ""))
    Api(Store(tmp / "screenmemory.db"), tmp).today_summary("2026-11-17")
    assert got["lang"] == "Traditional Chinese"
