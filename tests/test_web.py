import io
import json
import time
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
    dd = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")
    found = api.day_find(dd, "CMAU1234567")                          # words inside the screens
    # The newest frame represents the sighting. The previous image remains
    # available as the nearest surviving picture of the same window.
    assert [h["id"] for h in found["hits"]] == [b] and "[CMAU1234567]" in found["hits"][0]["snippet"]
    assert (found["hits"][0]["ts"], found["hits"][0]["last_ts"]) == (T0, T0 + 60)
    assert r["hits"][0]["id"] == b and r["hits"][0]["near"]["id"] == a
    assert api.day_find(dd, "")["hits"] == []
    assert api.day_find("2001-01-01", "CMAU1234567")["hits"] == []   # only that day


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
        kept = ui.api.chat_get("x1")                                    # kept for the Chats page
        assert kept["title"] == "whose is CMAU1234567?" and kept["turns"][0]["q"] == "whose is CMAU1234567?"
        assert kept["turns"][0]["att"] == "list.csv" and "sent" not in kept["turns"][0]
        assert ui.api.chat_list()["chats"][0]["id"] == "x1"
        assert ui.api.chat_delete({"id": "x1"})["chats"] == []
        assert ui.api.flag("welcomed")["on"] is False                  # the welcome plays once
        assert ui.api.set_flag({"name": "welcomed"})["on"] is True and ui.api.flag("welcomed")["on"] is True
        assert "error" in ui.api.set_flag({"name": "anything"})        # only known names
        assert ui.api.set_flag({"name": "luck", "value": "2026-12-08"})["value"] == "2026-12-08"   # the stamp's day
        assert ui.api.set_flag({"name": "bored", "value": "2026-12-24"})["value"] == "2026-12-24"  # a thousand clicks: the same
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


def test_settings_page_does_what_the_tray_menu_did(data):
    tmp, _ = data

    class Rec:
        paused = False

        def state(self):
            return {"status": "recording", "paused": self.paused, "kept": 7}

        def pause(self, on):
            self.paused = on
    api = Api(Store(tmp / "screenmemory.db"), tmp, Rec())
    sys_ = api.system()
    assert sys_["recorder"]["kept"] == 7 and sys_["safe_mode"] is False and sys_["recovery"] is False
    sys_ = api.set_system({"safe_mode": True, "paused": True})
    assert sys_["safe_mode"] is True and sys_["recorder"]["paused"] is True
    assert api.backup_now() == {"error": "no_backup_place"}      # nowhere to back up yet
    with pytest.raises(ValueError):
        api.open_thing({"what": "C:/Windows"})                      # only our folder or our log
    assert Api(Store(tmp / "screenmemory.db"), tmp).system()["recorder"] is None   # no tray


def test_password_sign_in_keeps_the_token_away_from_the_page(data, monkeypatch):
    from deskmemory import ask
    tmp, _ = data
    api = Api(Store(tmp / "screenmemory.db"), tmp)
    seen = []
    monkeypatch.setattr(api, "_relay_post", lambda path, body: seen.append((path, body)) or
                        {"user": "a@x.com", "token": "T.1.sig"})
    r = api.auth("login", {"email": "a@x.com", "password": "pw pw pw pw", "evil": "x"})
    assert r == {"user": "a@x.com"}                                   # no token in the answer
    assert seen[0] == ("/v1/auth/login", {"email": "a@x.com", "password": "pw pw pw pw"})
    assert ask.load_ai_key(tmp, ask.RELAY_TOKEN_FILE) == "T.1.sig"    # kept on this PC, encrypted
    assert api._settings().ai_provider == "relay"
    with pytest.raises(ValueError):
        api.auth("delete-everything", {})


def test_two_step_setup_qr_is_drawn_on_this_pc(data, monkeypatch):
    tmp, _ = data
    api = Api(Store(tmp / "screenmemory.db"), tmp)
    monkeypatch.setattr(api, "_relay_post", lambda path, body: {
        "secret": "ABCDEFGH", "uri": "otpauth://totp/DeskMemory:a%40x.com?secret=ABCDEFGH&issuer=DeskMemory"})
    r = api.auth("2fa-setup", {})
    assert r["secret"] == "ABCDEFGH" and r["qr"].startswith("<svg") and "uri" not in r


def test_problems_are_logged_never_returned_as_page_errors(data):
    tmp, _ = data
    api = Api(Store(tmp / "screenmemory.db"), tmp)
    api.add_problem({"where": "today-summary", "message": "Expecting ',' delimiter" + "x" * 2000})
    p = api.problem_list()["problems"][0]
    assert p["where"] == "today-summary" and len(p["message"]) == 600
    assert api.set_settings({"skip_login": True})["skip_login"] is True


def test_viewer_gets_a_film_strip_and_small_thumbnails(data):
    import io as _io
    tmp, ids = data
    api = Api(Store(tmp / "screenmemory.db"), tmp)
    c = api.capture(ids[1])                                         # the middle one of three
    assert [x["id"] for x in c["strip"]] == list(ids)
    assert c["id"] in [x["id"] for x in c["strip"]]                  # this screen is in its own strip
    assert [x["ts"] for x in c["strip"]] == sorted(x["ts"] for x in c["strip"])
    with_pic = next(x for x in c["strip"] if x["image"])
    small = api.thumb(with_pic["id"], 120)
    assert Image.open(_io.BytesIO(small)).width <= 120
    assert api.thumb(with_pic["id"], 120) is small                    # cached


def test_gallery_lists_pictures_only_and_week_knows_its_range(data):
    from datetime import datetime as _dt
    tmp, (a, b, c) = data
    api = Api(Store(tmp / "screenmemory.db"), tmp)
    day = _dt.fromtimestamp(T0).strftime("%Y-%m-%d")
    g = api.gallery(day)
    assert [x["id"] for x in g["shots"]] == [a]          # b and c have no picture left
    assert g["days"] == [day]
    w = api.week(day)
    assert w["first_day"] == w["last_day"] == day        # the page stops one empty week either side


def test_rating_is_asked_rarely_and_never_again_once_answered(tmp_path, monkeypatch):
    import time as _t
    from deskmemory.crypto import load_key as _lk
    _lk(tmp_path)
    s = Store(tmp_path / "screenmemory.db")
    api = Api(s, tmp_path)
    now = _t.time()
    s.add(ts=now - 3 * 86400, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text="x")
    assert api.rating_status(now)["due"] is False                      # new user: not yet
    for k in range(4, 13):                                             # 9 more days, first 12 days ago
        s.add(ts=now - k * 86400, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text="x")
    assert api.rating_status(now)["due"] is True
    api.rating_answer({"action": "shown"})
    assert api.rating_status(now + 86400)["due"] is False              # just asked: not tomorrow
    assert api.rating_status(now + 46 * 86400)["due"] is True          # ...but after 45 days
    sent = []
    monkeypatch.setattr(api, "_relay_post", lambda path, body: sent.append(body) or {"ok": True})
    api.rating_answer({"action": "rated", "rating": 5, "text": "great", "contact": "user@example.org"})
    assert sent[0]["contact"] == "user@example.org"
    assert sent[0]["rating"] == 5 and sent[0]["topic"] == "rating"
    assert api.rating_status(now + 400 * 86400)["due"] is False        # rated: never again


def test_preview_states_change_only_what_the_page_sees(data):
    """12-08: `deskmemory preview pro86` etc. for checking the pages by eye."""
    d, _ = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    api.store.set_meta("dev:preview", "free")
    me = api.me()
    assert me["preview"] == "free" and me["ai"] is False and me["signed_in"] is True
    assert api._ai_ok() is False                                    # Today shows the local summary
    api.store.set_meta("dev:preview", "out")
    assert api.me()["points_used"] == api.me()["points_limit"] == 2500
    assert api.billing()["credits"]                                  # buttons enabled in preview
    api.store.set_meta("dev:preview", "update")
    assert api.update_check(force=True)["newer"] is True
    api.store.set_meta("dev:preview", "")
    assert not api.me()["preview"]


def test_subscription_assets_are_shared_and_available_offline(tmp_path):
    from deskmemory import web
    page = web.page_html(tmp_path)
    site = web.PAGE.parents[2] / "site"
    home = (site / "index.html").read_bytes()
    for asset in ("plans.js", "plans.css"):
        assert asset.encode() in home
        tag = b"script" if asset.endswith(".js") else b"style"
        assert b"<" + tag + b">" + (site / asset).read_bytes() + b"</" + tag + b">" in page
        assert b"../../site/" + asset.encode() not in page


def test_theme_is_saved_and_reaches_the_page_before_it_draws(tmp_path):
    from deskmemory import web
    from deskmemory.privacy import load_settings, save_settings
    st = load_settings(tmp_path); save_settings(tmp_path, st)
    assert b'data-theme="system"' in web.page_html(tmp_path)
    st.theme = "dark"; save_settings(tmp_path, st)
    assert b'<html data-theme="dark" data-font="m" lang=' in web.page_html(tmp_path)
    st.theme = "neon"; save_settings(tmp_path, st)                  # nonsense: follow Windows
    assert b'data-theme="system"' in web.page_html(tmp_path)


def test_find_todos_switch_is_remembered(tmp_path):
    from deskmemory.privacy import load_settings, save_settings
    st = load_settings(tmp_path); assert st.auto_todos is True          # on by default
    st.auto_todos = False; save_settings(tmp_path, st)
    assert load_settings(tmp_path).auto_todos is False


def test_the_speaker_keeps_what_you_were_told(tmp_path):
    # 12-09: answered prompts are kept as read (no red dot); unanswered ones stay unread
    api = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    a = api.notice_op({"op": "add", "kind": "signin"})["id"]
    b = api.notice_op({"op": "add", "kind": "whatsnew", "args": ["0.2.0"]})["id"]
    assert api.notices()["unread"] == 2
    api.notice_op({"op": "read", "ids": [a]})                          # you clicked "Not now"
    n = api.notices()
    assert n["unread"] == 1 and [x["id"] for x in n["items"]] == [b, a]     # newest first
    api.notice_op({"op": "read", "all": True})                          # you opened the speaker
    assert api.notices()["unread"] == 0
    import pytest
    with pytest.raises(ValueError):
        api.notice_op({"op": "add", "kind": "spam"})


def test_a_question_is_kept_the_moment_it_is_sent(tmp_path, monkeypatch):
    # 12-09: send, switch to another page, come back: the chat is there, "answering…"
    from deskmemory import __main__ as cli
    from deskmemory.ask import Answer, ProviderError
    api = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    during = {}

    class FakeAsker:
        auto = None
        provider = type("P", (), {"model": "lite", "spent": 1})()

        def ask(self, q, history=None):
            c = api.chat_list()["chats"][0]
            during.update(busy=c["busy"], title=c["title"], pending=api.chat_get("c1")["turns"][-1].get("pending"))
            if q == "boom":
                raise ProviderError("server said 500")
            return Answer(text="here it is", model="lite")
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (FakeAsker(), ""))
    api.ask("what did I download?", "c1")
    assert during == {"busy": True, "title": "what did I download?", "pending": True}
    t = api.chat_get("c1")["turns"]
    assert len(t) == 1 and t[0]["answer"] == "here it is" and "pending" not in t[0]
    assert api.chat_list()["chats"][0]["busy"] is False
    api.ask("boom", "c1")                                     # an error replaces "answering…"
    t = api.chat_get("c1")["turns"]
    assert len(t) == 2 and t[1]["error"] and "pending" not in t[1]
    api._save_turn("c1", "old", {"q": "old", "ts": 1.0, "pending": True})   # app closed while waiting
    assert "interrupted" in api.chat_get("c1")["turns"][-1]["error"]


def test_a_question_may_take_many_minutes(tmp_path, monkeypatch):
    """Only an answer that nobody is working on any more was interrupted."""
    from deskmemory import __main__ as cli
    from deskmemory.ask import Answer
    api = Api(Store(tmp_path / "screenmemory.db", threads=True), tmp_path)
    monkeypatch.setattr(Api, "PENDING_MAX", -1)                          # every wait is a long one
    api._save_turn("c1", "old", {"q": "old", "ts": time.time() - 5, "pending": True, "_request": "of an app that was closed"})
    during = {}

    class FakeAsker:
        auto = None
        provider = type("P", (), {"model": "lite", "spent": 1})()

        def ask(self, q, history=None):
            during.update(turns=api.chat_get("c1")["turns"], busy=api.chat_list()["chats"][0]["busy"])
            return Answer(text="here it is", model="lite")
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (FakeAsker(), ""))
    api.ask("a hard one", "c1")
    old, new = during["turns"]
    assert "interrupted" in old["error"] and new.get("pending") and during["busy"]
    assert not api.chat_list()["chats"][0]["busy"] and api.chat_get("c1")["turns"][1]["answer"] == "here it is"
    api.store.close()


def test_a_cleaned_up_screenshot_shows_a_nearby_picture_of_the_same_window(data):
    """12-11: clean-up removed b's picture (text only). It's shown with the closest picture still
    kept of the same window (a, a minute before); c (another window, nothing near) gets none."""
    d, (a, b, c) = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    assert api.capture(b)["image"] == "" and api.capture(b)["near"] == {"id": a, "ts": T0}
    assert api.capture(c)["near"] is None and api.capture(a)["near"] is None
    from deskmemory.web import with_near
    got = with_near(api.store.conn, [{"id": b, "ts": T0 + 60, "image": "", "app": "excel.exe", "title": "Book1"},
                                     {"id": b, "ts": T0 + 60 + 3600, "image": "", "app": "excel.exe", "title": "Book1"}])
    assert got[0]["near"]["id"] == a and got[1]["near"] is None              # over half an hour away: none
    # an answer saved earlier, when b still had its picture: reopened, it says so now
    with api.store.lock, api.store.conn:
        api.store.conn.execute("INSERT INTO chats VALUES ('x', 'x', 1, 1, ?)",
                               (json.dumps([{"q": "q", "answer": "see [#%d]" % b, "sources": [{"id": b, "ts": T0 + 60, "image": "full",
                                                                                                 "app": "excel.exe", "title": "Book1"}]}]),))
    src = api.chat_get("x")["turns"][0]["sources"][0]
    assert src["image"] == "" and src["near"]["id"] == a


def test_diary_choice_is_separate_sorted_and_plan_bound(data, monkeypatch):
    from deskmemory import ask
    from deskmemory.privacy import load_settings, save_settings
    d, _ = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    s = load_settings(d)
    s.ai_provider, s.ai_enabled, s.ai_relay_url = "relay", True, "http://relay"
    s.ai_model = "old-selection"
    save_settings(d, s)
    monkeypatch.setattr(ask, "load_ai_key", lambda *a: "token")
    info = {"plan": "pro", "models": ["sonnet", "haiku"],
            "all_models": {"opus": {"usd_per_m_in": 4, "plan": "max"},
                           "sonnet": {"usd_per_m_in": 2}, "haiku": {"usd_per_m_in": 0.1}}}
    monkeypatch.setattr(ask.RelayProvider, "me", lambda self: info)
    assert [m["id"] for m in api.me()["models"]] == ["haiku", "sonnet", "opus"]
    assert api.set_settings({"diary_model": "opus"})["diary_model"] == ""
    assert api.set_settings({"diary_model": "sonnet"})["diary_model"] == "sonnet"
    assert load_settings(d).ai_model == "old-selection"
    provider, _ = api._diary_provider()
    assert provider.purpose == "diary" and provider.model == "sonnet"
    seen = []
    def answer(self, body):
        seen.append(self.model)
        return {"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]}}]}
    monkeypatch.setattr(ask.RelayProvider, "_generate", answer)
    api.ask("hello", "chat1", "haiku")
    assert seen == ["haiku"] and api._diary_provider()[0].model == "sonnet"
    assert api.set_settings({"diary_model": ""})["diary_model"] == ""
    assert api._diary_provider("week")[0].diary_task == "week"
    assert api.set_settings({"diary_model": "sonnet"})["diary_model"] == "sonnet"
    # The server moves a model on to a newer version: choices stay, the newer one is shown and asked.
    info.update(newer_models={"sonnet": "sonnet-2"}, auto_model="haiku", assistant_model="sonnet-2")
    me = api._me_real()
    assert [(m["id"], m.get("name")) for m in me["models"]] == [("haiku", None), ("sonnet", "sonnet-2"), ("opus", None)]
    assert me["auto_model"] == "sonnet-2" and me.get("chat") is None
    assert api._diary_provider()[0].model == "sonnet-2" and api._settings().diary_model == "sonnet"
    seen.clear()
    api.ask("hello", "chat1", "sonnet")
    assert seen == ["sonnet-2"]
    for key in ("newer_models", "assistant_model"):
        del info[key]
    info.update(plan="welcome", auto_model="haiku")
    assert api.me()["auto_model"] == "haiku"
    assert [m["id"] for m in api.me()["models"] if not m["locked"]] == ["haiku", "sonnet"]
    assert api.set_settings({"diary_model": "haiku"})["diary_model"] == "sonnet"
    assert api._diary_provider()[0].model == ""
    api.store.close()


def test_diary_refresh_guard(data, monkeypatch):
    from unittest.mock import Mock
    from deskmemory import diary, web
    clock = Mock(wraps=web.time)
    clock.monotonic.return_value = 100.0
    monkeypatch.setattr(web, "time", clock)
    d, _ = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    monkeypatch.setattr(api, "_diary_provider", lambda task: (object(), ""))
    def summarize(*args):
        assert api.today_summary("2026-12-01") == {"refresh_busy": True}
        return {"summary": "done"}
    monkeypatch.setattr(diary, "summarize", summarize)
    assert api.today_summary("2026-12-01")["summary"]["summary"] == "done"
    assert api.today_summary("2026-12-01")["retry_after"] == 60
    clock.monotonic.return_value = 159.75
    assert api.today_summary("2026-12-01")["retry_after"] == 1
    clock.monotonic.return_value = 160.0
    assert api.today_summary("2026-12-01")["summary"]["summary"] == "done"
    api.store.close()


def test_interrupted_chat_keeps_question_and_charge(data, monkeypatch):
    from types import SimpleNamespace
    from deskmemory import __main__ as cli
    from deskmemory.ask import ProviderError
    d, _ = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    def ask(*args, **kwargs):
        fake.on_stage("search_notes")
        fake.on_stage("review")
        assert api.chat_progress("c") == {"stage": "review", "last": "search_notes", "tools": 1, "taken": 0}
        assert api.chat_progress("other") == {}
        error = ProviderError("quota reached", 429)
        error.quota = "points"
        raise error
    fake = SimpleNamespace(provider=SimpleNamespace(spent=7), ask=ask, auto=None)
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (fake, ""))
    assert api.ask("remember this", "c")["quota"] == "points"
    assert api.chat_progress("c") == {}
    saved = api.chat_get("c")["turns"][-1]
    assert saved["points"] == 7 and saved["quota"] == "points"
    assert saved["q"] == "remember this" and not saved.get("pending")
    api.store.close()


def test_organization_last_run_and_denials_are_separate_from_chat(data, monkeypatch):
    from types import SimpleNamespace
    from deskmemory import diary
    from deskmemory.ask import ProviderError
    d, _ = data
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    provider = SimpleNamespace(quota_reached="diary", usage=(9000, 9000))
    monkeypatch.setattr(api, "_diary_provider", lambda task: (provider, ""))
    monkeypatch.setattr(api, "_settings", lambda: SimpleNamespace(ui_lang="en", auto_todos=True))
    monkeypatch.setattr(diary, "summarize", lambda *a: {"summary": "kept"})
    day = api.today_summary("2026-12-01")
    assert day["summary"]["summary"] == "kept" and day["quota"] == "diary"

    def full(*args):
        e = ProviderError("daily limit", 429)
        e.quota = "diary"
        raise e
    monkeypatch.setattr(diary, "write_week", full)
    monkeypatch.setattr(diary, "check_loops", full)
    for result in (api.week_report("2026-12-01"), api.check_loops()):
        assert result["quota"] == "diary" and result["error"]
    api.store.close()


def test_an_expired_sign_in_says_sign_in_instead_of_failing(data, monkeypatch):
    from datetime import datetime
    """12-14: with a token the server no longer accepts, Today and the week say "sign in",
    and writing returns signin instead of a failure."""
    from deskmemory import ask
    from deskmemory.privacy import load_settings, save_settings
    d, _ = data
    st = load_settings(d)
    st.ai_provider, st.ai_enabled, st.ai_relay_url = "relay", True, "https://relay.example"
    save_settings(d, st)
    ask.save_relay_token(d, "old-token")

    def gone(self, *a, **k):
        raise ask.ProviderError("Relay 401 (sign in again): bad token", 401)
    monkeypatch.setattr(ask.RelayProvider, "_post", gone)
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    assert api._ai_ok() is False
    assert api.me()["signed_in"] is False and api.me()["expired"] is True
    day = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")
    r = api.today(day)
    assert r["can_write"] is False and r["signin"] is True
    assert api.week(day)["signin"] is True
    assert api.today_summary(day).get("signin") is True


def test_an_unreachable_server_is_not_mistaken_for_signed_out(data, monkeypatch):
    from datetime import datetime
    from deskmemory import ask
    from deskmemory.privacy import load_settings, save_settings
    d, _ = data
    st = load_settings(d)
    st.ai_provider, st.ai_enabled, st.ai_relay_url = "relay", True, "https://relay.example"
    save_settings(d, st)
    ask.save_relay_token(d, "token")

    def down(self, *a, **k):
        raise ask.ProviderError("can't reach the DeskMemory server: offline")
    monkeypatch.setattr(ask.RelayProvider, "_post", down)
    api = Api(Store(d / "screenmemory.db", threads=True), d)
    day = datetime.fromtimestamp(T0).strftime("%Y-%m-%d")
    assert api.today(day)["signin"] is False


def test_shortcut_busy_is_not_a_pin_challenge(data, monkeypatch):
    from deskmemory import privacy

    privacy.load_settings(data[0])
    ui = WebUI(Config(), port=18765).start()
    def busy(*args):
        raise privacy.SettingsBusy("settings_busy")
    try:
        monkeypatch.setattr(privacy, "save_settings", busy)
        with pytest.raises(urllib.error.HTTPError) as exc:
            post(f"http://127.0.0.1:{ui.port}/api/settings", {"shortcuts": {"quick": "Ctrl+K"}},
                 {"X-Token": ui.token})
        assert exc.value.code == 409
        assert json.loads(exc.value.read()) == {"error": "settings_busy"}
    finally:
        ui.stop()


def test_storage_location_resolves_temporary_directory(tmp_path, monkeypatch):
    import tempfile
    from deskmemory import web
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "temp"))
    monkeypatch.setattr(web.sys, "platform", "darwin")
    assert web._data_location(tmp_path / "temp" / "tmp.example") == "temporary"
    assert web._data_location(tmp_path / "temp-other") == "custom"
    assert web._data_location(web.Path.home() / "Library/Application Support/DeskMemory") == "default"


def test_diagnostics_local_permission(data, monkeypatch):
    from deskmemory import diagnostics
    sent = []
    monkeypatch.setattr(diagnostics, "_post", lambda event: sent.append(event) or True)
    ui = WebUI(Config()).start()
    url = f"http://127.0.0.1:{ui.port}/api/diagnostics"
    headers = {"X-Token": ui.token}
    try:
        with pytest.raises(urllib.error.HTTPError):
            post(url, {"enabled": True})
        assert json.loads(get(url, headers)[1]) == {"enabled": None}
        assert post(url + "/prompt", {"action": "open"}, headers)[1] == {"due": False}
        assert json.loads(get(url, headers)[1]) == {"enabled": None}
        assert post(url, {"enabled": True}, headers)[1]["enabled"]
        post(url + "/script", {"message": "secret"}, headers)
        diagnostics.flush(data[0])
        assert sent[0]["module"] == "script" and "secret" not in str(sent)
        assert not post(url, {"enabled": False}, headers)[1]["enabled"]
        post(url + "/script", {}, headers)
        diagnostics.flush(data[0])
        assert len(sent) == 1
    finally:
        ui.stop()


def test_public_web_ask_keeps_context_local_and_persists_citations(data, monkeypatch):
    from deskmemory import __main__ as cli
    from deskmemory.ask import Asker, RelayProvider
    folder, _ = data
    api = Api(Store(folder / "screenmemory.db", threads=True), folder)
    provider = RelayProvider("https://relay.example.org", "test")
    seen = []
    candidate = {"content": {"parts": [{"text": "Example#NA1 ranked Gold."}]},
                 "groundingMetadata": {
                     "groundingChunks": [{"web": {"uri": "https://example.org/match", "title": "Match"}},
                                         {"web": {"uri": "javascript:alert(1)"}},
                                         {"web": {"uri": "https://unrelated.example"}}],
                     "groundingSupports": [{"groundingChunkIndices": [0, 1, 0, -1, 10]}],
                     "searchEntryPoint": {"renderedContent": "<div>Google Search</div>"}}}

    def send(url, body):
        seen.append((url, body))
        return {"response": {"candidates": [candidate]}, "points": 15, "model": "gemini-3.5-flash-lite"}
    monkeypatch.setattr(provider, "_post", send)
    monkeypatch.setattr(cli, "make_asker", lambda *a, **k: (Asker(api.store, provider), ""))
    api._save_turn("abc", "private", {"q": "private", "answer": "do not share", "ts": T0})
    api.clips = object()  # accessing clipboard history would fail
    q = "Valorant Example#NA1 rank"
    assert api.ask(q, attach={"text": "private"}, online=True)["error"]
    result = api.ask(q, "abc", online=True)
    assert seen == [("https://relay.example.org/v1/web-search",
                     {"query": q, "confirmed": True, "pricing": "per_query_v1", "allow_pause": True})]
    assert result["points"] == 15 and result["online"]
    assert [s["url"] for s in result["sites"]] == ["https://example.org/match"]
    assert api.chat_get("abc")["turns"][-1]["sites"] == result["sites"]
    candidate["content"]["parts"][0]["text"] = "Example#EU1 ranked Gold."
    assert "Gold" not in api.ask(q, online=True)["answer"]
    candidate.pop("groundingMetadata")
    assert "Gold" not in api.ask(q, online=True)["answer"]


def test_recent_game_ids_only_from_local_game_frames(data, monkeypatch):
    from deskmemory import consent
    from deskmemory.privacy import load_settings, save_settings
    import time
    folder, _ = data
    api = Api(Store(folder / "screenmemory.db", threads=True), folder)
    now = time.time() + 10000
    monkeypatch.setattr(time, "time", lambda: now)
    consent.configure(folder, True)
    now += 8000
    cfg = load_settings(folder)
    cfg.ai_enabled = True
    save_settings(folder, cfg)
    for age, text in [(5, "Valorant Example#NA1 Example#NA1"), (10, "mail Private#1234"),
                      (25, "Valorant password Secret#999"), (7800, "Valorant Older#123")]:
        api.store.add(ts=now-age, image_path="s.webp", dhash="1", app="game", window_title="Private",
                      size=(40, 30), text=text)
    assert api.recent_players() == ["Example#NA1"]
    consent.configure(folder, False)
    assert api.recent_players() == []


def test_web_intent_and_player_disambiguation():
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    page = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text(encoding="utf8")
    js = page[page.index("const rankQuery ="):page.index("function checkWebQuery(")]
    subprocess.run(["node"], input=js + """
const check = require('node:assert/strict');
check(wantsWeb("帮我搜上把这个人的段位"));
check(vaguePlayer("帮我搜上把这个人的段位"));
check(!vaguePlayer("上把这个人的段位 Valorant Example#NA1"));
check(!vaguePlayer("上局段位 ID: player"));
check(wantsWeb("Search the web for today's prices"));
check(wantsWeb("查一下今天的天气"));
check(wantsWeb("今日新闻"));
check(wantsWeb("今天有什么新聞？"));
check(wantsWeb("Today's headlines"));
check(!wantsWeb("我今天看了哪些新闻"));
check(!wantsWeb("我看过的今日新闻"));
check(!wantsWeb("只查本地今日新闻"));
check(!wantsWeb("What news did I read today?"));
check(!wantsWeb("帮我搜一下昨天的作业"));
check(!wantsWeb("不要联网查我的段位"));
""", text=True, encoding="utf8", check=True, timeout=10)


def test_news_direct_key_uses_local_date_and_filters_sources(monkeypatch):
    from datetime import datetime
    from deskmemory.ask import Asker, GeminiProvider
    provider = GeminiProvider("test", "auto")
    calls = []
    source = {"uri": "https://www.bbc.com/news/item", "title": "BBC"}
    def reply(body):
        calls.append(body)
        return {"candidates": [{"content": {"parts": [{"text": "Report"}]}, "groundingMetadata": {
            "groundingChunks": [{"web": source}], "groundingSupports": [{"groundingChunkIndices": [0]}]}}]}
    monkeypatch.setattr(provider, "_generate", reply)
    asker = Asker(None, provider)
    assert asker.online("Today's news").text == "Report"
    assert datetime.now().date().isoformat() in calls[0]["contents"][0]["parts"][0]["text"]
    source.update(uri="https://unverified.example/feed", title="bbc.com")
    answer = asker.online("今日新闻", "zh-Hans")
    assert not answer.sites and "没找到可靠" in answer.text
    assert len(calls) == 2
