"""12-10: the speaker says when DeskMemory slowed down or paused, and why; strictly rarely."""
import json

from deskmemory import pace


class Meta:
    def __init__(self):
        self.m = {}

    def get_meta(self, k):
        return self.m.get(k)

    def set_meta(self, k, v):
        self.m[k] = v

    def notes(self):
        return json.loads(self.m.get("notices") or "[]")


DAY = 86400


def test_once_a_day_at_most_and_never_while_one_is_unread():
    s, t = Meta(), 1e9
    assert pace.announce(s, "fullscreen", t)
    assert not pace.announce(s, "battery", t + 60)               # same day
    assert not pace.announce(s, "battery", t + DAY + 60)         # next day, but the first is unread
    notes = s.notes()
    notes[0]["read"] = True
    s.set_meta("notices", json.dumps(notes))
    assert pace.announce(s, "battery", t + DAY + 60)
    assert [n["args"] for n in s.notes()] == [["fullscreen"], ["battery"]]


def test_the_same_reason_once_a_week_at_most():
    s, t = Meta(), 1e9
    for day in range(14):
        s.set_meta("notices", json.dumps([dict(n, read=True) for n in s.notes()]))   # the user read them
        for hour in range(0, 24, 2):                              # a game every two hours, all day
            pace.announce(s, "fullscreen", t + day * DAY + hour * 3600)
    assert len(s.notes()) == 2                                   # two weeks: twice


def test_unknown_reasons_are_never_said():
    s = Meta()
    assert not pace.announce(s, "whatever", 1e9) and s.notes() == []


def test_the_recorder_says_it_once_after_two_minutes(tmp_path, monkeypatch):
    import test_capture_timing as ct
    from deskmemory import recorder
    said = []
    monkeypatch.setattr(recorder, "announce", lambda store, why: said.append(why))
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))             # noqa: E731
    ct.run(tmp_path, monkeypatch, 5, still, 100, sensors=lambda t: (0.0, (60, False), False))
    assert said == []                                            # under two minutes: nothing
    ct.run(tmp_path, monkeypatch, 5, still, 400, sensors=lambda t: (0.0, (60, False), False))
    assert said == ["battery"]                                   # once, not every screenshot
