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
    monkeypatch.setattr(recorder, "announce", lambda store, why, *, interval: said.append((why, interval)))
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))             # noqa: E731
    ct.run(tmp_path, monkeypatch, 5, still, 100, sensors=lambda t: (0.0, (60, False), False))
    assert said == []                                            # under two minutes: nothing
    ct.run(tmp_path, monkeypatch, 5, still, 400, sensors=lambda t: (0.0, (60, False), False))
    assert said == [("battery", 10)]                             # once, not every screenshot


def test_notices_save_custom_intervals_but_not_paused_infinity():
    for reason in ("fullscreen", "battery"):
        store = Meta()
        assert pace.announce(store, reason, 1e9, interval=30)
        assert store.notes()[0]["args"] == [reason, "30"]
    store = Meta()
    assert pace.announce(store, "paused", 1e9, interval=pace.PAUSE)
    assert store.notes()[0]["args"] == ["paused"]


def test_slow_notice_only_mentions_observed_low_memory(monkeypatch):
    from types import SimpleNamespace
    import psutil

    for available, total, extra in [(9, 100, ["low_memory"]), (10, 100, []),
                                    (80, 100, []), (0, 0, []), (None, 100, [])]:
        memory = SimpleNamespace(available=available, total=total)
        monkeypatch.setattr(psutil, "virtual_memory", lambda: memory)
        store = Meta()
        assert pace.announce(store, "slow", 1e9)
        assert store.notes()[0]["args"] == ["slow", *extra]

    def unavailable():
        raise OSError("memory reading unavailable")

    monkeypatch.setattr(psutil, "virtual_memory", unavailable)
    store = Meta()
    assert pace.announce(store, "slow", 1e9)
    assert store.notes()[0]["args"] == ["slow"]


def test_memory_check_is_only_for_eligible_slow_notices(monkeypatch):
    from unittest.mock import Mock
    check = Mock(return_value=True)
    monkeypatch.setattr(pace, "_low_memory", check)
    for reason in ("busy", "paused", "battery", "fullscreen"):
        assert pace.announce(Meta(), reason, 1e9)
    check.assert_not_called()
    store = Meta()
    assert pace.announce(store, "slow", 1e9)
    store.set_meta("notices", "[]")
    check.return_value = False
    assert not pace.announce(store, "slow", 1e9 + 2 * DAY)
    check.assert_called_once_with()
    assert pace.announce(store, "slow", 1e9 + 7 * DAY)
    assert store.notes()[0]["args"] == ["slow"]


def test_localized_pace_messages_use_actual_interval_and_handle_legacy_notes():
    import shutil
    import subprocess
    from pathlib import Path

    import pytest

    if not shutil.which("node"):
        pytest.skip("node unavailable")
    ui = (Path(__file__).parents[1] / "deskmemory/web/index.html").read_text("utf8")
    strings = ui[ui.index("const I18N ="):ui.index("// a change that didn't go through")]
    notices = ui[ui.index("const NT = {"):ui.index("// 12-11: open Settings right at")]
    checks = r"""
const assert = require("node:assert/strict");
const noticeIcon = key=>key, statusArt = String, esc = String, goSetting = (...args)=>args;
for (LANG of ["en", "zh-Hans", "zh-Hant"]) {
  const message = (...args) => NT.pace(args)[2];
  for (const reason of reasons) {
    const [icon, title, body, action] = NT.pace([reason]);
    assert.equal(icon,reason);
    assert.equal(title,I18N[LANG]["pcT_"+reason]);
    if (LANG === "zh-Hans") assert(title.startsWith("检测到") && title.includes("，已"));
    if (LANG === "zh-Hant") assert(title.startsWith("偵測到") && title.includes("，已"));
    assert(!/为避免|為避免|为了|為了|为节省|為節省|to avoid|to prevent|to save battery/i.test(title + body));
    assert(body.includes(I18N[LANG].pcRare));
    assert(!/pcB_|undefined|\{0\}/.test(body));
    assert.equal(title.includes("CPU"), reason === "busy" || reason === "paused");
    assert.deepEqual(action[1](), ["general","pcCard"]);
  }
  for (const [reason, seconds] of [["fullscreen",15], ["game",15], ["battery",10]]) {
    assert(message(reason,String(seconds)).includes(String(seconds)));
    assert(message(reason,"30").includes("30"));
    assert(!message(reason,"30").includes(String(seconds)));
    assert(!message(reason).includes(String(seconds)));
    assert(!message(reason,"<img>").includes("<img>"));
  }
  assert(message("slow").includes("20"));
  const normal = NT.pace(["slow"]), low = NT.pace(["slow", "low_memory"]);
  assert(low[1].includes("10%") && /memory|内存|記憶體/.test(low[1]));
  assert.equal(low[2], normal[2]);
  assert(!/CPU|\bmemory\b|内存|記憶體|处理截图|處理截圖|screenshot slowdown/i.test(normal[1] + normal[2]));
  assert.equal(NT.pace(["slow","other"])[1], normal[1]);
  assert(!NT.pace(["unknown"])[1].includes("CPU"));
  assert(!/lag|卡顿|卡頓/.test(NT.pace(["slow"])[1] + message("slow")));
  assert(!/average|平均|3 秒/.test(message("slow")));
  assert(message("busy").includes("30"));
  assert(message("battery_low").includes("30"));
  assert(!NT.diskfull(["0.2 GB"])[2].includes("Windows"));
}
"""
    script = "\n".join([strings, notices, "const reasons="+json.dumps(pace.REASONS)+";", checks])
    subprocess.run(["node"], input=script, text=True, encoding="utf8", check=True, timeout=10)
