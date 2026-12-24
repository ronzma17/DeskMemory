import json

from deskmemory.ask import Asker, flash_candidates
from deskmemory.store import Store

KEY = bytes(range(32))


class FakeGemini:
    """Plays the AI: first searches, then reads a screen, then answers with a citation."""

    def __init__(self):
        self.seen = []

    def step(self, system, contents, tools, **kw):
        self.seen.append(json.loads(json.dumps(contents)))
        n = sum(1 for c in contents if c["role"] == "model")
        if n == 0:
            return {"role": "model", "parts": [
                {"functionCall": {"name": "search_screen", "args": {"query": "flat rack"}},
                 "thoughtSignature": "SIG-A"},
                {"functionCall": {"name": "search_screen", "args": {"query": "大件"}}}]}
        if n == 1:
            last = contents[-1]["parts"][0]["functionResponse"]["response"]["result"]
            cid = json.loads(last)["results"][0]["id"]
            return {"role": "model", "parts": [
                {"functionCall": {"name": "read_screen", "args": {"id": cid}}, "thoughtSignature": "SIG-B"}]}
        cid = json.loads(contents[-1]["parts"][0]["functionResponse"]["response"]["result"])["id"]
        return {"role": "model", "parts": [{"text": f"It's TGHU8841230, a flat rack of 28,500 KG [#{cid}]."}]}


def test_ask_loop_tools_citations_and_what_was_sent(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    s.add(ts=1.0, image_path="", dhash="0", app="excel.exe", window_title="Open shipments",
          size=(1, 1), text="NB2611-027 TGHU8841230 40FR 28,500")
    big = s.add(ts=2.0, image_path="", dhash="1", app="outlook.exe", window_title="RE: Machine",
                size=(1, 1), text="must go on a FLAT RACK, over-width\ncard 4111 1111 1111 1111")
    fake = FakeGemini()
    stages = []
    asker = Asker(s, fake)
    asker.on_stage = stages.append
    a = asker.ask("有一单好像是很大件的？")
    assert stages == ["request", "search_screen", "search_screen", "review", "read_screen", "review"]
    assert a.sources == [big] and "TGHU8841230" in a.text and a.steps == 3
    # the model's turns go back exactly as received, signatures included
    assert fake.seen[2][1]["parts"][0]["thoughtSignature"] == "SIG-A"
    # what left the computer is listed, and it was redacted
    whats = [x["what"] for x in a.sent]
    assert whats[0] == "question" and any(w.startswith("read_screen") for w in whats)
    blob = json.dumps(a.sent)
    assert "4111 1111 1111 1111" not in blob and "[CARD]" in blob


def test_picks_newest_plain_flash_first():
    models = ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.1-flash-image",
              "gemini-3.6-flash", "gemini-2.5-pro", "gemini-3.1-flash-live-preview", "text-embedding-004"]
    assert flash_candidates(models)[:3] == ["gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]


def test_timeouts_and_busy_models_become_clear_errors(monkeypatch):
    import urllib.request

    import pytest

    from deskmemory import ask
    calls = []

    def slow(*a, **k):
        calls.append(1)
        raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(urllib.request, "urlopen", slow)
    monkeypatch.setattr("time.sleep", lambda s: None)
    p = ask.GeminiProvider("k", "gemini-3.7-flash", timeout=1)
    p.fallbacks = []                # no other model to switch to in this test
    with pytest.raises(ask.ProviderError) as e:
        p.step("s", [{"role": "user", "parts": [{"text": "hi"}]}], None)
    assert e.value.code == 504 and "didn't answer" in str(e.value)
    assert len(calls) == 3          # tried, then retried twice before giving up


def test_busy_model_switches_to_another(monkeypatch):
    import io
    import urllib.error
    import urllib.request

    from deskmemory import ask
    monkeypatch.setattr("time.sleep", lambda s: None)
    used = []

    def fake(req, timeout=0):
        url = req.full_url
        if url.endswith("/models?pageSize=200"):
            body = {"models": [{"name": f"models/{m}", "supportedGenerationMethods": ["generateContent"]}
                               for m in ("gemini-3.8-flash", "gemini-2.5-flash-lite", "gemini-3.5-flash-lite", "gemini-3.6-flash")]}
            return io.BytesIO(json.dumps(body).encode())
        model = url.split("/models/")[1].split(":")[0]
        used.append(model)
        if model == "gemini-3.8-flash":
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b'{"error":{"message":"high demand"}}'))
        return io.BytesIO(json.dumps({"candidates": [{"content": {"role": "model",
                                      "parts": [{"text": "ok"}]}}]}).encode())

    class Ctx(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=0: Ctx(fake(req, timeout).getvalue()))
    p = ask.GeminiProvider("k", "gemini-3.8-flash")
    switched = []
    p.on_switch = lambda a, b: switched.append((a, b))
    r = p.step("s", [{"role": "user", "parts": [{"text": "hi"}]}], None, retries=1)
    assert r["parts"][0]["text"] == "ok"
    assert switched == [("gemini-3.8-flash", "gemini-3.5-flash-lite")] and p.model == "gemini-3.5-flash-lite"


def test_search_results_carry_nearby_lines_and_a_hint_when_empty(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    s.add(ts=1.0, image_path="", dhash="0", app="outlook.exe", window_title="RE: Machine",
          size=(1, 1), text="Our ref NB2611-027, container TGHU8841230\nlashing\nGross weight 28,500 KG")
    a = Asker(s, None)
    r = a._run_tool("search_screen", {"query": "28,500"})
    assert "TGHU8841230" in r["results"][0]["context"]
    assert a._run_tool("search_screen", {"query": "大件"})["hint"]


def test_citations_in_any_bracket_style():
    from deskmemory.ask import cited_ids
    assert cited_ids("箱号为 TGHU8841230 [#9, #13]。延误 [#26]") == [9, 13, 26]
    assert cited_ids("no sources, #5 alone doesn't count") == []


def test_login_flow_pkce_state_and_code_exchange(monkeypatch):
    """The browser part is simulated: 'opening' the URL immediately calls our local
    server back, the way Google would after you pick your account."""
    import io
    import urllib.parse
    import urllib.request
    from deskmemory import login
    seen = {}

    def fake_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        seen.update(q)
        back = q["redirect_uri"][0] + "/?" + urllib.parse.urlencode({"state": q["state"][0], "code": "CODE1"})
        import threading
        threading.Thread(target=lambda: urllib.request.urlopen(back).read(), daemon=True).start()

    real = urllib.request.urlopen

    class Resp(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, *a, **k):
        url = req if isinstance(req, str) else req.full_url
        if url.startswith("http://127.0.0.1"):
            return real(req, *a, **k)
        form = urllib.parse.parse_qs(req.data.decode())
        import hashlib
        import base64
        chal = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"][0].encode()).digest()).rstrip(b"=").decode()
        assert form["code"] == ["CODE1"] and chal == seen["code_challenge"][0]   # PKCE matches
        return Resp(json.dumps({"id_token": "ID-TOKEN"}).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert login.google_id_token("cid", "secret", open_browser=fake_browser) == "ID-TOKEN"
    assert seen["scope"] == ["openid email"] and seen["code_challenge_method"] == ["S256"]


def test_date_range_search_and_the_no_dates_baseline(tmp_path):
    from datetime import datetime
    s = Store(tmp_path / "t.db", KEY)
    ts = lambda d: datetime.strptime(d, "%Y-%m-%d %H:%M").timestamp()
    early = s.add(ts=ts("2026-11-14 10:00"), image_path="", dhash="0", app="a", window_title="t",
                  size=(1, 1), text="ZIMUSNH1 before last week")
    inside = s.add(ts=ts("2026-11-22 23:30"), image_path="", dhash="1", app="a", window_title="t",
                   size=(1, 1), text="ZIMUSNH2 last Sunday night")
    s.add(ts=ts("2026-11-23 09:00"), image_path="", dhash="2", app="a", window_title="t",
          size=(1, 1), text="ZIMUSNH3 this week")
    a = Asker(s, FakeGemini())
    r = a._run_tool("search_screen", {"query": "ZIMUSNH", "since": "2026-11-16", "until": "2026-11-22"})
    assert [x["id"] for x in r["results"]] == [inside]          # until is inclusive
    assert len(a._run_tool("search_screen", {"query": "ZIMUSNH"})["results"]) == 3
    assert a._run_tool("search_screen", {"query": "ZIMUSNH", "since": "2026-12-01"})["results"] == []
    assert a._run_tool("search_screen", {"query": "ZIMUSNH", "since": "bad"})["results"]  # ignored
    # baseline: the tool has no date fields, the prompt has no date rule, dates are ignored
    b = Asker(s, FakeGemini(), dates=False)
    assert "since" not in b.tools[0]["parameters"]["properties"]
    assert "since" in a.tools[0]["parameters"]["properties"]      # the shared TOOLS untouched
    r = b._run_tool("search_screen", {"query": "ZIMUSNH", "since": "2026-11-16"})
    assert {x["id"] for x in r["results"]} >= {early, inside}


def test_search_says_how_many_sightings_in_all(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    for i in range(20):   # 20 sightings far apart in time (not merged)
        s.add(ts=1000.0 + i * 3600, image_path="", dhash=str(i), app="a", window_title="t",
              size=(1, 1), text=f"CMAU{i:07d}")
    r = Asker(s, FakeGemini())._run_tool("search_screen", {"query": "CMAU"})
    assert r["showing"] == 10 and r["total"] == 20


def test_read_screen_near_a_word_and_in_parts(tmp_path):
    from deskmemory import ask
    s = Store(tmp_path / "t.db", KEY)
    lines = [f"line {i:03d} filler text" for i in range(400)]
    lines[200] = "Container CMAU7654321 on hold"
    cid = s.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1),
                text="\n".join(lines))
    a = Asker(s, FakeGemini())
    near = a._run_tool("read_screen", {"id": cid, "query": "cmau7654321"})
    assert near["text"].splitlines() == lines[197:204]            # 3 lines either side
    p1 = a._run_tool("read_screen", {"id": cid})
    assert len(p1["text"]) == ask.SCREEN_PAGE and p1["part"] == 1 and p1["of_parts"] > 1
    p2 = a._run_tool("read_screen", {"id": cid, "part": 2})
    assert p2["text"] and p2["text"] != p1["text"]
    miss = a._run_tool("read_screen", {"id": cid, "query": "nothing here"})
    assert "isn't on this screen" in miss["note"]


def test_auto_mode_sorts_the_question_then_picks_the_model(tmp_path):
    s = Store(tmp_path / "t.db", KEY)
    s.add(ts=1.0, image_path="", dhash="0", app="a", window_title="t", size=(1, 1), text="x")

    class Sorter:
        model = ""

        def __init__(self, verdict):
            self.verdict, self.models = verdict, []

        def step(self, system, contents, tools, **kw):
            self.models.append(self.model)
            if tools is None and "SIMPLE or HARD" in system:
                return {"role": "model", "parts": [{"text": self.verdict}]}
            return {"role": "model", "parts": [{"text": "done [#1]"}]}

    auto = {"simple": "lite", "hard": "flash"}
    p = Sorter("HARD")
    a = Asker(s, p, auto=auto).ask("前天我主要在处理哪几票货？")
    assert p.models == ["lite", "flash"] and a.model == "flash"
    p = Sorter("SIMPLE.")
    assert Asker(s, p, auto=auto).ask("APHU7371099 是谁的？").model == "lite"


def test_auto_models_choice():
    from deskmemory.__main__ import auto_models
    info = {"gemini-3.5-flash-lite": {"relative": 1}, "gemini-3.8-flash": {"relative": 5},
            "gemini-4-carbon": {"relative": 13}}
    assert auto_models(list(info), info) == {"simple": "gemini-3.5-flash-lite",
                                             "hard": "gemini-3.8-flash"}
    assert auto_models(["gemini-3.5-flash-lite"], info)["hard"] == "gemini-3.5-flash-lite"


def test_questions_about_deskmemory_itself_use_fixed_facts_and_links():
    """12-08: "is my data safe?" is answered from PRODUCT_FACTS with the privacy link,
    never guessed and never searched for in the user's screens."""
    from deskmemory.ask import PRODUCT_FACTS, SITE, SYSTEM
    text = SYSTEM.format(today="2026-12-08 Tuesday")          # still formats (no stray braces)
    assert "Questions about DeskMemory itself" in text and PRODUCT_FACTS in text
    for must in (f"{SITE}/privacy.html", f"{SITE}/terms.html", "encrypted", "US$20/month", "Manage subscription"):
        assert must in text


def test_answer_lists_the_files_and_sites_it_talks_about(tmp_path):
    """12-10: so the chat can offer "Jump to" that file or site."""
    from deskmemory.files import FileEvent
    from types import SimpleNamespace as NS
    s = Store(tmp_path / "t.db", KEY)
    s.add_file_events([FileEvent(10.0, "created", r"C:\Users\me\Desktop\quote final.xlsx", size=1),
                       FileEvent(11.0, "created", r"C:\Users\me\Desktop\other.txt", size=1)])
    s.add_web_downloads([])

    class Fake:
        def step(self, system, contents, tools, **kw):
            if sum(1 for c in contents if c["role"] == "model") == 0:
                return {"role": "model", "parts": [{"functionCall": {"name": "search_files", "args": {"query": "quote"}}}]}
            return {"role": "model", "parts": [{"text": "It's quote final.xlsx on your Desktop."}]}
    a = Asker(s, Fake()).ask("where is the quote?")
    assert [f["name"] for f in a.files] == ["quote final.xlsx"] and a.files[0]["path"].endswith("quote final.xlsx")
    assert a.sites == []


def test_last_round_returns_then_stops_without_calling_model_again(monkeypatch):
    import pytest
    from deskmemory.ask import RelayProvider, ProviderError
    for kind in ("points", "diary"):
        provider = RelayProvider("https://example.invalid", "test")
        provider.purpose = "diary" if kind == "diary" else ""
        calls = []
        def post(*args):
            calls.append(1)
            return {"points_limit": 1, "points_used": 1, "diary_limit": 1, "diary_used": 1,
                    "response": {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}}
        monkeypatch.setattr(provider, "_post", post)
        assert provider.step("", [], None)["parts"][0]["text"] == "ok"
        with pytest.raises(ProviderError) as e:
            provider.step("", [], None)
        assert e.value.quota == kind and len(calls) == 1


def test_relay_limits_are_not_provider_throttling(monkeypatch):
    import io
    import pytest
    import urllib.error
    import urllib.request
    from deskmemory.ask import RelayProvider, ProviderError
    provider = RelayProvider("https://example.invalid", "test")
    for purpose, body, expected in [
        ("", {"detail": "this month's 9000 points are used up (resets on the 1st, UTC)"}, "points"),
        ("diary", {"detail": "daily AI organization limit reached (resets at 00:00 UTC)"}, "diary"),
        ("diary", {"error": {"message": "upstream busy"}}, None),
    ]:
        provider.purpose = purpose
        def fail(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 429, "", {}, io.BytesIO(json.dumps(body).encode()))
        monkeypatch.setattr(urllib.request, "urlopen", fail)
        with pytest.raises(ProviderError) as e:
            provider.step("", [], None, retries=0)
        assert getattr(e.value, "quota", None) == expected


def test_the_assistant_waits_for_its_answer_and_tries_once_more(monkeypatch):
    """The server keeps the line open with spaces while the AI works, so an error comes inside the reply."""
    import http.client
    import io
    import urllib.request
    import pytest
    from deskmemory.ask import ProviderError, RelayProvider
    ok = b"    " + json.dumps({"response": {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}, "points": 3,
                               "sent": {"length": 0, "keep": 300, "as": "x"}}).encode()
    busy = b"  " + json.dumps({"status": 503, "error": {"code": 503, "message": "overloaded"}}).encode()
    slept, sent = [], []
    monkeypatch.setattr("time.sleep", slept.append)

    def ask(*replies):
        replies, provider = list(replies), RelayProvider("https://example.invalid", "test", "claude-opus-5-6")
        provider.assistant, provider.lengths = True, [{"skip": 0, "head": "", "warm": {}}]
        slept.clear(), sent.clear()

        def urlopen(req, timeout):
            sent.append(json.loads(req.data))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return io.BytesIO(reply)
        monkeypatch.setattr(urllib.request, "urlopen", urlopen)
        return provider, provider.step("s", [{"role": "user", "parts": [{"text": "hi \ud83d"}]}], None, retries=1)

    provider, reply = ask(ok)
    assert reply["parts"][0]["text"] == "ok" and provider.sent["keep"] == 300 and provider.spent == 3
    assert sent[0]["assistant"] and sent[0]["keep_alive"] and sent[0]["lengths"] == provider.lengths and not slept
    # Busy, or the reply got lost on the way: once more, a moment later, with the same model.
    for first in (busy, b"     ", TimeoutError("timed out"), http.client.IncompleteRead(b" "), ConnectionResetError()):
        provider, reply = ask(first, ok)
        assert reply["parts"][0]["text"] == "ok" and slept == [3] and [s["model"] for s in sent] == ["claude-opus-5-6"] * 2
        with pytest.raises(ProviderError):
            ask(first, first, ok)
        assert len(sent) == 2
    # What another try can't change comes back at once.
    for body, code, quota in [({"status": 402, "detail": "AI features need Pro"}, 402, None),
                              ({"status": 429, "detail": "this month's 9000 points are used up (resets on the 1st, UTC)"}, 429, "points"),
                              ({"status": 413, "detail": "request too large"}, 413, None)]:
        with pytest.raises(ProviderError) as e:
            ask(json.dumps(body).encode(), ok)
        assert (e.value.code, getattr(e.value, "quota", None), len(sent)) == (code, quota, 1)
