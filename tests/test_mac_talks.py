"""Mail and chat windows drawn with this system's fonts, read by its own text recognition where there is
one (macOS Vision, Windows). Named test_mac_* so the Mac checks run it; it runs everywhere."""
import os

import pytest

from deskmemory import talks
from tools import found_screens


@pytest.mark.parametrize("scale", [1, 1.5])
def test_drawn_windows_are_read_right(scale):
    right, wrong = found_screens.check(lambda screen: screen.lines, scale)          # the words as they were drawn
    assert not wrong and len(right) == 14


def test_small_print_read_badly():
    """What macOS made of a 12 pixel header line at 100%: "Mon 12/21/2026 4:02 PM" -> "00 12212026 402 FM"."""
    def blurred(screen):
        out = []
        for line in screen.lines:
            small = line and line[0][1][3] < 15
            text = " ".join(word for word, _ in line)
            bad = text.replace("/", "").replace(":", "-" if text.lower().startswith("to") else "").replace("PM", "FM").replace("Mon", "00").replace("replied", "replled")
            if not small or bad == text:
                out.append(line)
            else:                         # one box for the whole line, like macOS
                x, y, _, h = line[0][1]
                out.append([(bad, (x, y, line[-1][1][0] + line[-1][1][2] - x, h))])
        return out
    right, wrong = found_screens.check(blurred, 1)
    assert not wrong, wrong


def test_small_print_not_read_at_all():
    """The time of the last message in a Gmail thread was missing altogether."""
    name, app, title, screen, who, last, _ = next(c for c in found_screens.cases(1) if c[0] == "Gmail, you wrote last")
    lines = [line for line in screen.lines if not any(word == "minutes" for word, _ in line)]
    talk = talks.read(app, title, lines, screen.img, None, found_screens.NOW)
    (side, text), = talk["m"]
    assert len(lines) == len(screen.lines) - 1 and (side, talk["w"]) == (last, who) and text.startswith("Here it is") and "Friday" not in text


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
        print(f"\n{start}{name}: {len(right)} of {len(right) + len(wrong)} drawn windows read right. " + " | ".join(wrong)[:6000])
    assert right
