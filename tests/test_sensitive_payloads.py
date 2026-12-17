"""Only synthetic data. No real clipboard, OCR engine or network."""
import copy
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from deskmemory import ask, diary
from deskmemory.redact import redact, redact_data, redact_report, redact_snippet, sensitive_boxes


@pytest.mark.parametrize("code", [
    "您的驗證碼為 １２３－４５６", "OTP: 1 2 3 4 5 6", "123-456 is your verification code",
    "校驗碼 12 34 56", "安全碼：123 456", "OTP:\n123-456", "123456 是您的驗證碼",
])
def test_grouped_codes_and_ocr_echoes(code):
    masked, counts = redact(code + "\n123456\nCMAU1234567")
    assert counts == {"code": 2}
    assert masked.endswith("\n[CODE]\nCMAU1234567")
    assert not any(ch.isdecimal() for ch in masked.split("\n[CODE]\n")[0])


def test_box_all_engines_and_next_line_without_hiding_other_words():
    lines = [
        [("驗證碼", (1, 2, 3, 4))],
        [("123", (5, 6, 7, 8)), ("456", (15, 6, 7, 8))],
        [("123456", (6, 6, 14, 8)), ("shipment", (21, 6, 4, 8))],
        [("密碼：", (1, 25, 5, 3)), ("example!", (8, 25, 10, 3))],
    ]
    assert sensitive_boxes(lines, pad=0) == [
        (5, 6, 12, 14), (15, 6, 22, 14), (6, 6, 20, 14), (8, 25, 18, 28)
    ]


@pytest.mark.parametrize("name", ["password", "pwd", "api_key", "密碼", "密鑰"])
def test_quoted_passwords_keep_json_valid(name):
    text = json.dumps({name: '合成 "value", more', "item": "PO 7658"}, ensure_ascii=False)
    assert json.loads(redact(text)[0]) == {name: "[SECRET]", "item": "PO 7658"}
    assert redact("{'password': 'a b,c'}")[0] == "{'password': '[SECRET]'}"


def test_diagnostic_details_preserve_stack_positions():
    text = (
        r"""WinError 32: 'C:\\Users\\Demo User\\My Files\\report.txt'""" "\n"
        "at /Users/Test Account/Documents/quote.pdf:572:12\n"
        "at api (?t=sample-secret:3983:20)\n"
        "report to sample+test@example.org Authorization: Bearer fake-token-value\n"
        'OTP 111-222 {"password":"demo only"}'
    )
    out = redact_report(text)
    for secret in ("Demo", "My Files", "Test Account", "quote.pdf", "sample", "example.org",
                   "fake-token-value", "111", "222", "demo only"):
        assert secret not in out
    assert "WinError 32" in out and ":572:12" in out and ":3983:20" in out
    assert out == redact_report(out)


def test_redact_highlighted_results_and_cross_field_echoes_without_breaking_ids():
    assert redact_snippet('{"[password]": "secret example"}') == '{"password": "[SECRET]"}'
    data = {"window": "OTP 123-456", "lines": ["123456", "?t=sample-token-abc:12:55"], "id": 123456}
    safe = redact_data(data)
    assert safe["id"] == data["id"]
    assert safe["lines"] == ["[CODE]", "?t=[SECRET]:12:55"]
    assert data["lines"][0] == "123456"


def test_question_history_clipboard_tool_results_and_model_signatures():
    calls = []
    signature = "OpaqueSignatureForProvider012345"

    def step(system, contents, tools, **kwargs):
        calls.append(copy.deepcopy(contents))
        if len(calls) == 1:
            return {"role": "model", "parts": [{"text": "SIMPLE"}]}
        if len(calls) == 2:
            return {"role": "model", "parts": [
                {"text": "OTP 123 456"},
                {"functionCall": {"name": "search_notes", "args": {"query": "密碼：HiddenQuery"}},
                 "thoughtSignature": signature},
            ]}
        return {"role": "model", "parts": [{"text": "OTP 999-111 [#32]"}]}

    client = ask.Asker(None, NS(step=step), auto={"simple": "test", "hard": "test2"})
    client.clip_context = json.dumps([["Editor", '{"password":"Clip Secret, here"}']])
    client._run_tool = Mock(return_value={
        "window": "驗證碼 333-555", "note": '{"password": "Tool Secret, here"}',
        "path": r"C:\Users\Private Name\Desktop\sample.pdf",
    })
    answer = client.ask('Question: {"password":"User Secret, here"}',
                        history=[("驗證碼 811-622", "OTP: 554 122")])
    outgoing = json.dumps([calls, answer.sent], ensure_ascii=False)
    for raw in ("Clip Secret", "Tool Secret", "User Secret", "Private Name", "HiddenQuery",
                "123 456", "811-622", "554 122", "333-555"):
        assert raw not in outgoing
    assert len(calls) == 3 and signature in outgoing and "sample.pdf" in outgoing
    assert answer.text == "OTP [CODE] [#32]" and answer.sources == [32]


def test_redact_legacy_screen_before_paging(monkeypatch):
    monkeypatch.setattr(ask, "SCREEN_PAGE", 18)
    store = Mock()
    store.conn.execute.return_value.fetchone.return_value = (12345, "Editor", "Demo")
    store.capture_text.return_value = 'label "password":"MustNotLeak"\nend'
    client = ask.Asker(store, None)
    pages = [client._run_tool("read_screen", {"id": 1, "part": i})["text"] for i in (1, 2)]
    assert "".join(pages) == 'label "password":"[SECRET]"\nend'


def test_diary_json_digest_retry_and_saved_response():
    store = NS(capture_text=lambda _: '{"password":"Screen Secret, here"}')
    payload = diary.digest(store, {
        "day": "2026-12-17", "active_s": 60, "files": 1, "activities": [
            {"name": "驗證碼 222-333", "cover": 1, "app": "Editor", "seconds": 60, "spans": []}
        ]}, [])
    assert json.loads(payload)["activities"][0]["sample_text"] == '{"password":"[SECRET]"}'
    assert "222" not in payload
    provider = Mock()
    provider.step.side_effect = [
        {"parts": [{"text": 'broken {"password":"Retry Secret"'}]},
        {"parts": [{"text": '{"summary":"驗證碼 234 567"}'}]},
    ]
    assert diary._ask_json(provider, "summary", payload) == {"summary": "驗證碼 [CODE]"}
    assert "Retry Secret" not in str(provider.step.call_args_list)
