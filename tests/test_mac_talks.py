"""Mail and chat windows drawn with this system's fonts, read by its own text recognition where there is
one (macOS Vision, Windows). Named test_mac_* so the Mac checks run it; it runs everywhere."""
import os

import pytest

from tools import found_screens


@pytest.mark.parametrize("scale", [1, 1.5])
def test_drawn_windows_are_read_right(scale):
    right, wrong = found_screens.check(lambda screen: screen.lines, scale)          # the words as they were drawn
    assert not wrong and len(right) == 14


def test_drawn_windows_with_the_recognition_of_this_system(capsys):
    read, name = found_screens.recognizer()
    if read is None:                       # nothing to try here (Linux, or no language installed)
        return
    right, wrong = [], []
    for scale in (1, 1.5):
        r, w = found_screens.check(read, scale)
        right, wrong = right + r, wrong + w
    with capsys.disabled():                # shown with the checks on GitHub; everything in it is made up
        start = "::notice title=Found on screen::" if os.environ.get("GITHUB_ACTIONS") else ""
        print(f"\n{start}{name}: {len(right)} of {len(right) + len(wrong)} drawn windows read right. " + " | ".join(wrong)[:2500])
    assert right
