"""Today without an AI summary: the day in one or two sentences, made on the page."""
from test_found_ui import page  # noqa: F401
from test_phone_ui import browser  # noqa: F401


def said(page, *seconds):  # noqa: F811
    return page.evaluate("""seconds => { LANG = "en"; return localSummary({active_s: seconds.reduce((a, b) => a + b), files: 0, sites: 0,
        activities: seconds.map((s, i) => ({name: "ABCD"[i], seconds: s}))}); }""", list(seconds))


def test_nothing_is_said_to_have_taken_0_minutes(page):  # noqa: F811
    assert said(page, 3000, 600, 90, 60) == "You spent 1 h 3 min at your PC. Most of it on A (50 min), B (10 min), C (2 min)."
    assert said(page, 65, 40, 10) == "You spent 2 min at your PC. Most of it on A (1 min), B (1 min)."
    assert said(page, 25, 20) == "You spent 1 min at your PC."
