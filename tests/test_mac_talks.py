"""Mail and chat windows drawn with this system's fonts, read by its own text recognition where there is
one (macOS Vision, Windows). Named test_mac_* so the Mac checks run it; it runs everywhere."""
import os

import pytest

from deskmemory import talks
from tools import found_screens


@pytest.mark.parametrize("scale", [1, 1.5])
def test_drawn_windows_are_read_right(scale):
    right, wrong = found_screens.check(lambda screen: screen.lines, scale)          # the words as they were drawn
    assert not wrong and len(right) == 16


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


def as_windows_reads(screen):
    """Seen on a real PC at 100%: two or three Chinese characters standing alone are left out."""
    def alone(line):
        (x, y, *_), end = line[0][1], line[-1][1]
        return not any(o is not line and abs(o[0][1][1] - y) < 30 and o[0][1][0] < end[0] + end[2] + 40 and o[-1][1][0] + o[-1][1][2] > x - 40 for o in screen.lines)
    return [line for line in screen.lines if not (len(text := "".join(w for w, _ in line)) <= 3 and text[0] > "\u2e80" and alone(line))]


def enlarged(screen, areas=()):
    """And read when that piece is shown again, large and three times side by side. The whole message area
    enlarged once more: the same words as at first, the lone ones are still missing."""
    def again(piece, box, chinese):
        w, h = box[2] - box[0], box[3] - box[1]
        inside = [[(t, b) for t, b in line if box[0] <= b[0] + b[2] / 2 <= box[2] and box[1] <= b[1] + b[3] / 2 <= box[3]] for line in screen.lines]
        if h > 200:
            k = piece.width / w
            assert k > 1.2 and abs(piece.height / h - k) < .01
            alone = [id(line) for line in screen.lines if line not in as_windows_reads(screen)]
            return [[(t, ((x - box[0]) * k, (y - box[1]) * k, a * k, b * k)) for t, (x, y, a, b) in line] for line, all_ in zip(inside, screen.lines) if line and id(all_) not in alone]
        letters, places = SHOWN
        return [[(t, (40 + n * step + k * (x - box[0]), top + k * (y - box[1]), k * a, k * b)) for n in range(3) for t, (x, y, a, b) in line]
                for (high, _), (top, _, step) in zip(talks._WAYS, places) if (k := high / letters) for line in inside if line]
    return again


@pytest.fixture(autouse=True)
def shown(monkeypatch):
    """Remember where the copies of a small piece were put."""
    real = talks._copies

    def copies(piece, h):
        canvas, places = real(piece, h)
        SHOWN[:] = h, places
        return canvas, places
    monkeypatch.setattr(talks, "_copies", copies)


SHOWN = []


def test_a_name_too_short_to_be_noticed_gets_a_second_look():
    right, wrong = found_screens.check(as_windows_reads, 1)
    assert sorted(w.split(" at ")[0] for w in wrong) == ["WeChat, an AI", "WeChat, dark", "WeChat, light", "WeChat, short answer"]        # what the PC said
    right, wrong = found_screens.check(as_windows_reads, 1, again=enlarged)
    assert not wrong, wrong
    app, title, screen = next(c[1:4] for c in found_screens.cases(1) if c[0] == "WeChat, short answer")
    talks._Look.seen.clear(), talks._Look.areas.clear()
    talk = talks.read(app, title, as_windows_reads(screen), screen.img, None, found_screens.NOW, enlarged(screen))
    assert talk["w"] == "美玲" and talk["m"] == [["<", "发票抬头可以给我吗?"], [">", "好"]]
    assert talks.read(app, title, as_windows_reads(screen), screen.img, None, found_screens.NOW, lambda *a: 1 / 0) == talk      # seen before: not read again


def test_small_print_not_read_at_all():
    """The time of the last message in a Gmail thread was missing altogether."""
    name, app, title, screen, who, last, _ = next(c for c in found_screens.cases(1) if c[0] == "Gmail, you wrote last")
    lines = [line for line in screen.lines if not any(word == "minutes" for word, _ in line)]
    talk = talks.read(app, title, lines, screen.img, None, found_screens.NOW)
    (side, text), = talk["m"]
    assert len(lines) == len(screen.lines) - 1 and (side, talk["w"]) == (last, who) and text.startswith("Here it is") and "Friday" not in text


def test_drawn_windows_with_the_recognition_of_this_system(capsys):
    read, name, again = found_screens.recognizer()
    if read is None:                       # nothing to try here (Linux, or no language installed)
        return
    right, wrong = [], []
    for scale in (1, 1.5):
        r, w = found_screens.check(read, scale, again=again)
        right, wrong = right + r, wrong + w
    with capsys.disabled():                # shown with the checks on GitHub; everything in it is made up
        start = "::notice title=Found on screen::" if os.environ.get("GITHUB_ACTIONS") else ""
        print(f"\n{start}{name}: {len(right)} of {len(right) + len(wrong)} drawn windows read right. " + " | ".join(wrong)[:6000])
    # All 32 with Chinese on Windows and 31 on a Mac (21 Dec 2026). English only: the 10 Chinese ones can't.
    assert len(right) >= (29 if "zh" in name or name == "multilingual" else 18), wrong
