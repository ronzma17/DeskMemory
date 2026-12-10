"""12-10: a look every second, a screenshot every N seconds (3 / 5 / 10), one at once on a
window switch, and a video-like window taken 3x less often."""
import random
import threading

from PIL import Image

from deskmemory import recorder
from deskmemory.config import Config
from deskmemory.privacy import load_settings, save_settings


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def time(self):
        return 1_800_000_000 + self.t

    def perf_counter(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Stop(threading.Event):
    """wait() moves the fake clock instead of sleeping; stops at `until`."""
    def __init__(self, clock, until):
        super().__init__()
        self.clock, self.until = clock, until

    def wait(self, timeout=None):
        self.clock.t += max(timeout or 0, 0.001)
        if self.clock.t >= self.until:
            self.set()
        return self.is_set()


def run(tmp_path, monkeypatch, every, script, seconds, video=False):
    """script(t) -> (app, title, picture number) at fake time t (seconds since start)."""
    clock = Clock()
    start = clock.t
    s = load_settings(tmp_path)
    s.capture_every = every
    save_settings(tmp_path, s)
    cfg = Config(data_dir=tmp_path, watch_files=False, browser_history=False)
    grabs = []
    rnd = random.Random(1)

    def grab(_mon):
        app, title, pic = script(clock.t - start)
        grabs.append((round(clock.t - start), app))
        if video:                                    # every frame very different
            img = Image.effect_noise((160, 90), 100).convert("RGB")
            img.putpixel((0, 0), (rnd.randrange(255),) * 3)
        else:
            img = Image.new("RGB", (160, 90), (pic * 40 % 255, 90, 160))
            for x in range(pic * 10 % 150):
                img.putpixel((x, 40), (0, 0, 0))
        return img, 0, 0

    class Ocr:
        languages = ["fake"]

        def __init__(self, *a):
            pass

        def recognize_full(self, img):
            return "text", []
    monkeypatch.setattr(recorder, "time", clock)
    monkeypatch.setattr(recorder, "active_window", lambda: script(clock.t - start)[:2])
    monkeypatch.setattr(recorder, "visible_windows", lambda: [])
    monkeypatch.setattr(recorder, "grab_screen", grab)
    monkeypatch.setattr(recorder, "is_blank", lambda img: False)
    monkeypatch.setattr(recorder, "MultiOcr", Ocr)
    monkeypatch.setattr(recorder, "save_image", lambda img, cfg, ts, key: "x.jpg")
    control = recorder.Control()
    control.stop = Stop(clock, start + seconds)
    recorder._record(cfg, None, control)
    return grabs


def test_every_n_seconds_and_at_once_on_a_switch(tmp_path, monkeypatch):
    # Excel for 20 s, a 2-second look at WeChat, then Excel again
    def script(t):
        return ("WeChat.exe", "WeChat", 9) if 20 <= t < 22 else ("EXCEL.EXE", "Book1", int(t))
    grabs = run(tmp_path, monkeypatch, 5, script, 40)
    times = [t for t, _ in grabs]
    assert ("WeChat.exe" in [a for _, a in grabs])                      # the short look is caught
    assert [t for t, a in grabs if a == "WeChat.exe"] == [20]           # at once, not at 25
    assert times[:4] == [0, 5, 10, 15] and 22 in times                  # and back to Excel at once
    assert len(grabs) <= 10


def test_three_and_ten_seconds(tmp_path, monkeypatch):
    still = lambda t: ("EXCEL.EXE", "Book1", int(t))                   # noqa: E731
    assert [t for t, _ in run(tmp_path, monkeypatch, 3, still, 13)] == [0, 3, 6, 9, 12]
    assert [t for t, _ in run(tmp_path, monkeypatch, 10, still, 35)] == [0, 10, 20, 30]


def test_a_video_is_taken_less_often(tmp_path, monkeypatch):
    grabs = run(tmp_path, monkeypatch, 5, lambda t: ("vlc.exe", "movie.mp4", 0), 120, video=True)
    late = [t for t, _ in grabs if t >= 40]
    assert all(b - a == 15 for a, b in zip(late, late[1:])) and late    # 3x less often after a while


def test_the_setting_takes_only_3_5_or_10(tmp_path):
    from test_forget import api_of
    api = api_of(tmp_path)
    assert api.settings()["capture_every"] == 5
    assert api.set_settings({"capture_every": 3})["capture_every"] == 3
    assert api.set_settings({"capture_every": 1})["capture_every"] == 3          # not offered: ignored
    assert load_settings(tmp_path).capture_every == 3
