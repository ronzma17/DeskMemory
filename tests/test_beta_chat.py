"""The Beta smoke runner must never touch the real network or a desktop profile in CI."""
import io
import json
from types import SimpleNamespace

import pytest

from tools import check_beta_chat as smoke


def test_runner_requires_explicit_live_flag_and_ready_sandbox(monkeypatch):
    monkeypatch.setenv("DESKMEMORY_BETA_TOKEN", "fake")
    monkeypatch.setattr(smoke, "check_beta", lambda: pytest.fail("Unexpected network"))
    assert smoke.main([]) == 0
    monkeypatch.setattr(smoke, "check_beta", lambda: False)
    monkeypatch.setattr(smoke, "_run", lambda *_: pytest.fail("Unready Beta"))
    assert smoke.main(["--live"]) == 1


@pytest.mark.parametrize("complete", [True, False])
def test_runner_reopens_sqlcipher_and_grades_real_tool_delivery(monkeypatch, capsys, tmp_path, complete):
    monkeypatch.setenv("DESKMEMORY_HOME", str(tmp_path))
    monkeypatch.setenv("DESKMEMORY_BETA_TOKEN", "token-never-print")
    monkeypatch.setattr(smoke, "check_beta", lambda: True)
    seen = []
    replies = iter([
        smoke.scope.redirect(smoke.BLOCKED),
        {"functionCall": {"name": "search_screen", "args": {"query": "invoice"}, "id": "tool"}},
        "QA-317 $125 [#1], QA-582 $430 [#2]",
        "305", "QA-582", "摘要 17\nTranslation 17 boxes Friday" if complete else "",
        "Subject: Orchid\nDear Dana,\n17 boxes on Friday.\nBest regards,\nAlex",
        "日报 2026-12-20 Orchid\n周报 2026-12-14 - 2026-12-20 Cedar Orchid",
        '{"day":"2026-12-20","summary":"Orchid confirmed","activities":[],"open_loops":[]}',
        '{"week_of":"2026-12-14","done":["Orchid", "Cedar"],"next":[]}',
    ])

    def send(req, timeout):
        assert req.full_url == smoke.STEP
        assert req.get_header("Authorization") == "Bearer token-never-print"
        body = json.loads(req.data)
        seen.append(body)
        part = next(replies)
        if isinstance(part, str):
            part = {"text": part}
        response = {"candidates": [{"content": {"role": "model", "parts": [part]}}]}
        points = int(len(seen) != 1)
        usd = points / 100
        if body.get("purpose") == "diary":
            assert "NextDayCanary" not in str(body)
            points = 0
        if len(seen) == 6:
            if complete:
                response["candidates"][0]["content"]["parts"].insert(0, {"thought": True, "text": "PRIVATE"})
            else:
                response["incomplete"] = "empty"
                points = 0
        return io.BytesIO(json.dumps({"model": body["model"], "points": points, "usd": usd,
                                      "credits_spent": 0, "response": response}).encode())

    def opener(handler):
        assert isinstance(handler, smoke.NoRedirect)
        return SimpleNamespace(open=send)

    monkeypatch.setattr(smoke.urllib.request, "build_opener", opener)
    assert smoke.main(["--live"]) == int(not complete)
    lines = capsys.readouterr().out
    assert "token-never-print" not in lines and "QA-317" not in lines and "PRIVATE" not in lines
    assert "PASS both records delivered to Sonnet" in lines and "chars=0 tools=1" in lines
    assert f"points={6 + int(complete)} usd=0.09000" in lines
    assert "PASS structured day" in lines and "PASS structured week" in lines
    assert ("incomplete=empty" in lines) == (not complete)
    assert ("FAIL summary and translation" in lines) == (not complete)
    assert "QA-317" in str(seen[3]) and "QA-582" in str(seen[4])
    assert not list(tmp_path.iterdir())
