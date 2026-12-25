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


DAY = [("msedge.exe", "厨房装修预算", 660), ("explorer.exe", "Program Manager", 400), ("SearchHost.exe", "Search", 300), ("Weixin.exe", "WeChat", 120),
       ("chrome.exe", "New Tab", 90), ("Discord.exe", "#general | Study group", 60), ("explorer.exe", "Downloads", 40), ("explorer.exe", "Task Switching", 6)]


def in_language(page, lang, script):  # noqa: F811
    return page.evaluate("""([lang, day, script]) => { LANG = lang;
        const f = {day: "2026-11-25", active_s: 1680, files: 0, sites: 0, other_n: 0, other_s: 0, activities: day.map(([app, name, seconds]) => ({app, name, seconds, spans: [[0, 1]]}))};
        return Function("f", "return " + script)(f); }""", [lang, DAY, script])


def test_the_days_sentence_is_in_one_language(page):  # noqa: F811
    # The names of pages stay as they are, in quotes. What Windows shows in between is not a thing you did.
    assert in_language(page, "zh-Hans", "localSummary(f)") == "这一天你在电脑前 28 分钟。主要花在「厨房装修预算」（11 分钟）、「微信」（2 分钟）、「#general | Study group」（1 分钟）。"
    assert in_language(page, "zh-Hant", "localSummary(f)") == "這一天你在電腦前 28 分鐘。主要花在「厨房装修预算」（11 分鐘）、「微信」（2 分鐘）、「#general | Study group」（1 分鐘）。"
    assert in_language(page, "en", "localSummary(f)") == "You spent 28 min at your PC. Most of it on 厨房装修预算 (11 min), WeChat (2 min), #general | Study group (1 min)."
    assert in_language(page, "zh-Hans", "localSummary({...f, day: iso(new Date())})").startswith("今天你在电脑前 28 分钟。")


def test_the_list_names_windows_in_your_language(page):  # noqa: F811
    rows = """(() => { const box = document.createElement("div"); todayRank = "day"; box.innerHTML = rankRows({facts: f, summary: null}).rows;
        return [...box.querySelectorAll(".act")].map(r => [r.querySelector(".nm").textContent, r.querySelector(".actmin").textContent]); })()"""
    assert in_language(page, "zh-Hans", rows) == [["厨房装修预算", "11 分钟"], ["桌面", "7 分钟"], ["开始菜单和搜索", "5 分钟"], ["微信", "2 分钟"], ["新标签页", "2 分钟"],
                                                  ["#general | Study group", "1 分钟"], ["Downloads", "1 分钟"], ["切换窗口", "不到 1 分钟"]]
    assert [name for name, _ in in_language(page, "zh-Hant", rows)] == ["厨房装修预算", "桌面", "開始功能表和搜尋", "微信", "新分頁", "#general | Study group", "Downloads", "切換視窗"]
    assert in_language(page, "en", rows)[1:5] == [["Desktop", "7 min"], ["Start menu and search", "5 min"], ["WeChat", "2 min"], ["New tab", "2 min"]]
    assert in_language(page, "en", rows)[-1] == ["Switching windows", "under 1 min"]
