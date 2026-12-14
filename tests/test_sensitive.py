"""12-14: private windows stay out of summaries, reports and the Today/Week lists."""
from deskmemory import diary
from deskmemory.privacy import Settings, skip_reason
from deskmemory.sensitive import is_private
from deskmemory.store import Store


def test_private_words_are_caught_without_false_alarms():
    assert is_private("chrome.exe", "Hot video - Pornhub.com - Google Chrome")
    assert is_private("chrome.exe", "xvideos.com")
    assert is_private("msedge.exe", "成人视频在线 - Microsoft Edge")
    assert is_private("tinder.exe", "Tinder")
    assert not is_private("outlook.exe", "Essex shipment - Message")
    assert not is_private("excel.exe", "Sussex invoices.xlsx")
    assert not is_private("chrome.exe", "Track & Trace | Maersk")


def test_private_browser_windows_are_skipped_in_normal_mode_too():
    assert skip_reason("msedge.exe", "New tab - [InPrivate] - Microsoft Edge", Settings()) == "private browser window"
    assert skip_reason("msedge.exe", "New tab - [InPrivate] - Microsoft Edge", Settings(record_private=True)) is None
    assert skip_reason("msedge.exe", "x [InPrivate]", Settings(record_private=True, safe_mode=True)) == "private browser window"


class FakeAI:
    model = "fake"

    def __init__(self):
        self.asked = []

    def generate(self, system, payload, *a, **k):
        self.asked.append(payload)
        return '{"summary": "ok", "activities": [], "open_loops": []}'


def test_private_windows_are_counted_but_never_named(tmp_path):
    s = Store(tmp_path / "x.db")
    t0 = 1797000000.0
    for k in range(30):
        s.add(ts=t0 + k * 60, image_path="", dhash="0", app="excel.exe", window_title="Quote.xlsx - Excel",
              size=(1, 1), text="freight quote")
    for k in range(30, 60):
        s.add(ts=t0 + k * 60, image_path="", dhash="0", app="chrome.exe",
              window_title="Some video - Pornhub.com - Google Chrome", size=(1, 1), text="I'll send it tomorrow")
    from datetime import datetime
    d = datetime.fromtimestamp(t0).strftime("%Y-%m-%d")
    f = diary.facts(s, d)
    names = " ".join(a["name"] for a in f["activities"])
    assert "Quote" in names and "Pornhub" not in names
    assert f["other_s"] >= 25 * 60                      # the time is still counted, as "other"
    assert all("Pornhub" not in p["parts"][0]["name"] for p in f["periods"])
    payload = diary.digest(s, f, diary.promise_lines(s, d))
    assert "Pornhub" not in payload and "tomorrow" not in payload
    w = diary.week_facts(s, d)
    assert "Pornhub" not in str(w)


def test_the_prompts_forbid_private_topics():
    for p in (diary.SYSTEM, diary.WEEK_SYSTEM, diary.CHECK_SYSTEM):
        assert "never mention adult or sexual content" in p
