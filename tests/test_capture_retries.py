"""Fresh, privacy-checked frames only. No actual screen, network, or user data."""
from PIL import Image

from deskmemory import recorder
from deskmemory.capture import ChangeDetector
from deskmemory.store import Store
from test_recorder_privacy import assert_private, exclude, loop  # noqa: F401


def test_candidate_only_advances_on_acceptance():
    detector = ChangeDetector()
    img = Image.new("RGB", (48, 32), "white")
    assert detector.candidate(img)[0] and detector.last_kept is None
    assert detector.check(img)[0] and not detector.candidate(img)[0]


def test_retries_are_bounded_then_probe_a_fresh_capture(loop):
    attempts = []

    def recognize():
        attempts.append(loop.grabs)
        if len(attempts) <= 3:
            raise OSError("temporarily unavailable")
        loop.text = "Recovered"

    loop.during_ocr = recognize
    loop.run(seconds=81)
    assert attempts[:3] == [1, 2, 3]
    assert len(attempts) == 4 and attempts[3] >= 15
    assert len(loop.db.search("Recovered")) == loop.db.stats()["captures"] == 1


def test_real_screen_change_resets_backoff(loop, monkeypatch):
    grab = recorder.grab_screen

    def changed(monitor):
        image, x, y = grab(monitor)
        if loop.grabs > 3:
            image.paste("black", (0, 0, 20, 20))
        return image, x, y

    def unavailable():
        if loop.grabs <= 3:
            raise OSError("unavailable")

    monkeypatch.setattr(recorder, "grab_screen", changed)
    loop.during_ocr = unavailable
    loop.run(seconds=21)
    assert loop.ocr == 4 and loop.db.stats()["captures"] == 1


def test_exclusion_after_failure_prevents_retry(loop):
    def unavailable():
        loop.on_tick = lambda: exclude(loop)
        raise OSError("unavailable")

    loop.during_ocr = unavailable
    loop.run(seconds=12)
    assert loop.ocr == loop.grabs == 1
    assert_private(loop)


def test_index_failure_only_cleans_this_attempt_and_retries(loop, monkeypatch):
    old = recorder.save_image(Image.new("RGB", (8, 8)), loop.cfg, loop.clock.time(), loop.db.key)
    previous = (loop.cfg.data_dir / old).read_bytes()
    original = Store._index_text

    def fail_once(store, *args):
        original(store, *args)
        if loop.ocr == 1:
            raise OSError("database busy")

    monkeypatch.setattr(Store, "_index_text", fail_once)
    loop.run(seconds=12)
    assert loop.ocr == 2 and loop.db.stats()["captures"] == 1
    saved, = loop.db.conn.execute("SELECT image_path FROM captures").fetchone()
    assert (loop.cfg.data_dir / old).read_bytes() == previous
    assert set(loop.cfg.shots_dir.rglob("*.jpg.enc")) == {
        loop.cfg.data_dir / old, loop.cfg.data_dir / saved}


def test_exception_after_commit_never_deletes_referenced_file(loop, monkeypatch):
    original = Store.add

    def committed(store, **kwargs):
        original(store, **kwargs)
        raise OSError("post-commit failure")

    monkeypatch.setattr(Store, "add", committed)
    loop.run(seconds=12)
    assert loop.ocr == 1 and loop.db.stats()["captures"] == 1
    rel, = loop.db.conn.execute("SELECT image_path FROM captures").fetchone()
    assert (loop.cfg.data_dir / rel).is_file()


def test_cleanup_wont_unlink_a_file_that_changed(loop, monkeypatch):
    def replaced(store, **kwargs):
        path = loop.cfg.data_dir / kwargs["image_path"]
        path.write_bytes(b"replacement")
        raise OSError("database busy")

    monkeypatch.setattr(Store, "add", replaced)
    loop.run()
    path, = loop.cfg.shots_dir.rglob("*.jpg.enc")
    assert path.read_bytes() == b"replacement"
