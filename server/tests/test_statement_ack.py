"""The relay acknowledges a declaration without a paid step or a fabricated record."""

from server.tests.test_relay import auth, relay  # noqa: F401


def test_acknowledgements_are_local_on_the_relay_and_preserve_latest_fact(relay, monkeypatch):
    r, client, calls = relay
    monkeypatch.setenv("K_SERVICE", "screenmemory-relay-beta")
    headers = auth(r)
    rows = []
    for question, name, amount in [
        ("Project codename is Blue Harbor and amount is USD 100.00. Confirm.", "Blue Harbor", "USD 100.00"),
        ("Correction: codename is Silver Harbor, amount is USD 184.20. Confirm latest.", "Silver Harbor", "USD 184.20"),
    ]:
        rows.append({"role": "user", "parts": [{"text": question}]})
        body = {"contents": rows, "tools": [{"functionDeclarations": [{"name": "search_screen"}]}]}
        reply = client.post("/v1/step", headers=headers, json=body).json()
        assert reply["points"] == reply["points_used"] == reply["credits_spent"] == reply["usd"] == 0
        assert not calls
        text = reply["response"]["candidates"][0]["content"]["parts"][0]["text"]
        assert name in text and amount in text and "in this chat" in text
        rows.append({"role": "model", "parts": [{"text": text}]})

    rows.append({"role": "user", "parts": [{"text": "What is latest codename and amount?"}]})
    monkeypatch.setattr(r, "forward", lambda *_: (200, r._plain_response("Silver Harbor and USD 184.20")))
    result = client.post("/v1/step", headers=headers, json={"contents": rows}).json()
    assert result["points"] == 1 and not result["chat_diagnostics"]["guard_replaced"]
    assert "Silver Harbor" in str(result["response"])
