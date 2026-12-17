"""Offline client quota checks. Only the relay decides which model is allowed."""
import pytest

from deskmemory.ask import ProviderError, RelayProvider


@pytest.mark.parametrize("period,limit", [("gift", 1000), ("month", 9000), ("credits", 0)])
def test_paid_balance_is_used_after_included_points(monkeypatch, period, limit):
    provider = RelayProvider("https://example.invalid", "test", model="entry")
    calls = []

    def reply(url, body):
        calls.append(body["model"])
        return {"model": "entry", "per": period, "points_limit": limit, "points_used": limit,
                "points": 1, "credits": 2 - len(calls), "response": {"round": len(calls)}}

    monkeypatch.setattr(provider, "_post", reply)
    assert provider._generate({}) == {"round": 1}
    assert not getattr(provider, "quota_reached", None)
    assert provider._generate({}) == {"round": 2}
    with pytest.raises(ProviderError) as exc:
        provider._generate({})
    assert exc.value.quota == "points" and provider.spent == 2
    assert calls == ["entry", "entry"]


def test_credits_do_not_extend_diary_or_change_model(monkeypatch):
    provider = RelayProvider("https://example.invalid", "test", model="entry")
    provider.purpose = "diary"
    monkeypatch.setattr(provider, "_post", lambda *a: {
        "diary_limit": 1, "diary_used": 1, "credits": 100,
        "points_limit": 1000, "points_used": 999, "response": {}})
    provider._generate({})
    with pytest.raises(ProviderError) as exc:
        provider._generate({})
    assert exc.value.quota == "diary" and provider.model == "entry"
