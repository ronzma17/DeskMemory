"""talks.py: who is waiting for whom, read from the positions of the words on a screenshot.
The windows are drawn here with the word boxes text recognition would deliver, so nothing depends
on which recognition is installed. All people and messages are made up."""
import json
import re
from datetime import datetime, timedelta

import pytest
from PIL import Image, ImageDraw

from deskmemory import recorder, talks
from deskmemory.privacy import load_settings, save_settings
from deskmemory.store import Store
from deskmemory.talks import ME, PICTURE, THEM, UNKNOWN
from test_recorder_privacy import loop  # noqa: F401

KEY = bytes(range(32))


@pytest.fixture(autouse=True)
def nothing_seen_before():
    talks._Look.seen.clear(), talks._Look.areas.clear()             # drawn bubbles have no letters in them, so they all look alike


MONDAY = datetime(2026, 12, 21, 9, 0)
AT = lambda **k: (MONDAY + timedelta(**k)).timestamp()
LIGHT = dict(list="#f3f3f3", pane="#ffffff", bar="#fafafa", me="#95ec69", them="#ececec", line="#d6d6d6")
DARK = dict(list="#232323", pane="#111111", bar="#191919", me="#3eb575", them="#2c2c2c", line="#000000")


def words(text, x, y, h=16):
    """One recognized line: a box per word, and per character in Chinese."""
    out, cx = [], x
    for part in text.split(" "):
        for piece in re.findall(r"[\u2e80-\uffff]|[^\u2e80-\uffff]+", part):
            w = sum(h if c > "\u2e80" else h * .55 for c in piece)
            out.append((piece, (cx, y, w, h)))
            cx += w
        cx += h * .4
    return out, cx


def chat(messages, who="Dana Li", size=(1000, 700), at=(0, 0), look=LIGHT, screen=(1400, 900), above="", sticker=""):
    """A chat window with a list on the left. messages: (side, text) or (side, text, who wrote it)."""
    img = Image.new("RGB", screen, "#305070")
    d = ImageDraw.Draw(img)
    (ox, oy), (w, h) = at, size
    left, lines = ox + 260, []
    d.rectangle((ox, oy, ox + w - 1, oy + h - 1), fill=look["pane"])
    d.rectangle((ox, oy, left - 1, oy + h - 1), fill=look["list"])
    d.line((left, oy, left, oy + h - 1), fill=look["line"])
    for k, name in enumerate(["Lily can you call me?", "物流群 我明天发你", "Kevin ok"]):        # other chats: never read as this one
        lines.append(words(name, ox + 60, oy + 80 + 60 * k, 13)[0])
    d.line((left, oy + 50, ox + w - 1, oy + 50), fill=look["line"])
    lines.append(words(who, left + 20, oy + 16, 18)[0])
    d.rectangle((left + 20, oy + 20, words(who, left + 20, 0, 18)[1] - 8, oy + 30), fill="#555555")          # something to see there
    d.rectangle((left + 1, oy + h - 100, ox + w - 1, oy + h - 1), fill=look["bar"])
    d.line((left, oy + h - 100, ox + w - 1, oy + h - 100), fill=look["line"])
    y = oy + h - 120 - 52 * len(messages) - (70 if sticker else 0) - 22 * sum(len(m) > 2 for m in messages)
    if above:
        lines.append(words(above, left + (w - 260) // 2 - 40, y - 30, 12)[0])
    for side, text, *name in messages:
        if name:
            lines.append(words(name[0], left + 66, y, 12)[0])
            y += 22
        long = words(text, 0, 0)[1]
        x = left + 66 if side == THEM else ox + w - 66 - int(long) - 20
        d.rounded_rectangle((x, y, x + long + 20, y + 38), 6, fill=look["them" if side == THEM else "me"])
        d.rectangle((left + 16, y, left + 52, y + 36) if side == THEM else (ox + w - 52, y, ox + w - 16, y + 36), fill="#b08070")
        lines.append(words(text, x + 10, y + 11)[0])
        y += 52
    if sticker:                                     # a picture or an answer that wasn't recognized
        d.rectangle((left + 66, y, left + 166, y + 60) if sticker == THEM else (ox + w - 166, y, ox + w - 66, y + 60), fill="#c06030")
    return img, lines, (ox, oy, ox + w, oy + h)


def mail(sender, to, when, text, subject="Quote for 40HC", size=(1300, 800), buttons="Reply Reply all Forward", note=""):
    img = Image.new("RGB", size, "#ffffff")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 420, size[1]), fill="#f0f0f0")
    d.line((420, 0, 420, size[1]), fill="#c0c0c0")
    lines = [words("Evergreen Booking confirmation 2:40 PM", 20, 120, 13)[0], words("To: do later", 20, 200, 13)[0]]
    lines += [words(subject, 450, 40, 24)[0], words(buttons, 900, 80, 13)[0]]
    if note:
        lines.append(words(note, 450, 84, 12)[0])
    lines += [words(sender, 450, 112, 16)[0], words(when, 1080, 114, 12)[0]]
    if to:
        lines.append(words(to, 450, 138, 12)[0])
    lines += [words(t, 450, 190 + 30 * k, 15)[0] for k, t in enumerate(text)]
    return img, lines, (0, 0, *size)


def read(app, title, shot, now=None):
    img, lines, box = shot
    return talks.read(app, title, lines, img, box, now or AT(hours=8))


# ---- which windows ---------------------------------------------------------------------------------
@pytest.mark.parametrize("app, title, kind", [
    ("OUTLOOK.EXE", "Inbox - sam@lotus.example - Outlook", "mail"), ("olk.exe", "Mail - Sam - Outlook", "mail"), ("Mail", "Inbox", "mail"),
    ("chrome.exe", "Quote - sam@lotus.example - Gmail - Google Chrome", "mail"),
    ("msedge.exe", "Inbox (3) - sam@lotus.example - Gmail and 4 more pages - Personal - Microsoft\u200b Edge", "mail"),
    ("firefox.exe", "QQ邮箱 - Mozilla Firefox", "mail"),
    ("Weixin.exe", "微信", "chat"), ("WXWork.exe", "企业微信", "chat"), ("DingTalk.exe", "钉钉", "chat"), ("ms-teams.exe", "Chat | Priya | Microsoft Teams", "chat"),
    ("slack.exe", "Dana (DM) - Lotus - Slack", "chat"), ("chrome.exe", "(2) WhatsApp - Google Chrome", "chat"), ("Discord.exe", "@Tom - Discord", "chat"),
    # none of these has anybody waiting for you
    ("LeagueClientUx.exe", "League of Legends", ""), ("Wow.exe", "World of Warcraft", ""), ("steam.exe", "Friends & Chat", ""),
    ("Discord.exe", "#general | Raid Night - Discord", ""), ("ms-teams.exe", "Calendar | Microsoft Teams", ""), ("Weixin.exe", "朋友圈", ""),
    ("chrome.exe", "我欲封天 第三百章 - 起点中文网 - Google Chrome", ""), ("chrome.exe", "(3) Home / X - Google Chrome", ""),
    ("chrome.exe", "ChatGPT - Google Chrome", ""), ("chrome.exe", "How to write a mail - Google Search - Google Chrome", ""),
    ("Code.exe", "mail.py - Visual Studio Code", ""), ("WindowsTerminal.exe", "claude", ""), ("", "", ""),
    # an AI hands out things to do in every answer, also when the chat with it is about mail
    ("Claude.exe", "DeskMemory", ""), ("ChatGPT.exe", "ChatGPT", ""), ("chrome.exe", "DeskMemory - Claude - Google Chrome", ""),
    ("chrome.exe", "Email for Outlook - Claude - Google Chrome", ""), ("chrome.exe", "Reply to a mail - Outlook - ChatGPT - Google Chrome", ""),
    ("msedge.exe", "Gmail - Claude - Personal - Microsoft\u200b Edge", ""), ("chrome.exe", "WhatsApp - Gemini - Google Chrome", ""),
    ("chrome.exe", "企业邮箱配置 - Claude - Google Chrome", ""), ("chrome.exe", "QQ邮箱登录问题 - DeepSeek - Google Chrome", ""),
    ("chrome.exe", "怎么设置企业邮箱 - Google Chrome", ""), ("chrome.exe", "Email for Outlook - Google Chrome", ""),
    # ... but a mail about one is a mail
    ("chrome.exe", "Your Claude receipt - sam@lotus.example - Gmail - Google Chrome", "mail"), ("chrome.exe", "Claude - sam@lotus.example - Gmail - Google Chrome", "mail"),
    ("chrome.exe", "Mail - Claude Martin - Outlook - Google Chrome", "mail"), ("chrome.exe", "收件箱(3) - QQ邮箱 - Google Chrome", "mail"),
    ("chrome.exe", "Meeting on Friday? - sam@lotus.example - Gmail - Google Chrome", "mail"), ("chrome.exe", "文件已收到 - sam@lotus.example - Gmail - Google Chrome", "mail"),
    ("chrome.exe", "Calendar - Sam Lee - Outlook - Google Chrome", ""), ("chrome.exe", "日历 - Sam Lee - Outlook - Google Chrome", ""),
    ("chrome.exe", "腾讯企业邮箱-首页 - Google Chrome", "mail"), ("chrome.exe", "网易邮箱6.0版 - Google Chrome", "mail"), ("chrome.exe", "Outlook - Google Chrome", "mail"),
])
def test_only_programs_for_writing_to_people(app, title, kind):
    assert talks.source(app, title)[0] == kind
    if not kind:
        assert read(app, title, chat([(THEM, "can you send me the report?")])) is None


def test_the_names_of_assistants():
    ai = ["ChatGPT", "Claude", "Claude APP", "Gemini", "Google Gemini", "Copilot", "Microsoft 365 Copilot", "Meta AI", "Meta Al", "Meta AI with Llama 4", "My AI", "LINE AI", "Slack AI", "Zoom AI Companion",
          "元宝", "腾讯元宝", "豆包", "DeepSeek", "通义千问", "AI助理", "AI 助手", "Al助手", "A丨助理", "A》助手", "钉钉AI助理", "飞书智能伙伴", "顺丰智能客服", "Kimi 智能助手", "AI Assistant", "ChatGPT Bot"]
    ai += ["兀玉·", "丿玉"]                                              # 元宝, as Windows reads it
    people = ["Dana Assistant", "Sofia Agent", "元玉", "Claude Martin", "Claude M.", "Jean-Claude", "Claudia", "Gemini Shipping", "Copilot Freight Inc", "Big Al", "Uncle Al", "Ai Tanaka", "Dana (Scale AI)", "Kimi", "Devin", "Alexa", "AI 项目组", "Claude 学习群", "ChatGPT 用户群",
              "智能家居王总", "元宝妈妈", "豆包店老板", "人工智能学院 李老师", "客服小王", "王经理", ""]
    assert [n for n in ai if not talks.assistant(n)] == [] and [n for n in people if talks.assistant(n)] == []


@pytest.mark.parametrize("title, over, under, is_ai", [
    # What you talk about with ChatGPT is the whole title of its page. The address or the note under it tells.
    ("Outlook", "chatgpt.com/c/68f0-91", "", True), ("Messages", "", "ChatGPT can make mistakes. Check important info.", True),
    ("Messages", "", "ChatGPT 也可能会犯错。请核查重要信息。", True), ("QQ邮箱", "", "内容由 AI 生成，请仔细甄别", True), ("Weekly plan - Chat", "", "AI-generated content may be incorrect.", True),
    # A bookmark with that address, or an assistant's panel next to a mail, changes nothing.
    ("WhatsApp", "web.whatsapp.com claude.ai", "", False), ("Mail - Sam Lee - Outlook", "chatgpt.com", "AI-generated content may be incorrect.", False),
    ("Quote - sam@lotus.example - Gmail", "mail.google.com", "Gemini in Workspace can make mistakes.", False), ("Outlook", "outlook.live.com/mail", "", False),
])
def test_an_assistant_under_the_name_of_a_mail_program(title, over, under, is_ai):
    lines = [words(over, 200, 30, 13)[0]] * bool(over) + [words("Can you send me the quote?", 500, 400)[0]] + [words(under, 600, 780, 12)[0]] * bool(under)
    assert talks._ai_page(title + " - Google Chrome", lines, (0, 0, 1300, 800)) is is_ai
    shot = Image.new("RGB", (1300, 800), "#ffffff"), lines, (0, 0, 1300, 800)
    assert not is_ai or read("chrome.exe", title + " - Google Chrome", shot) is None


# ---- chats -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("look", [LIGHT, DARK], ids=["light", "dark"])
@pytest.mark.parametrize("at", [(0, 0), (300, 120)], ids=["corner", "middle"])
def test_who_said_what(look, at):
    t = read("Weixin.exe", "微信", chat([(THEM, "合同改好了吗?"), (ME, "快了"), (THEM, "改好先发我看一下")], who="赵总", look=look, at=at))
    assert (t["k"], t["f"], t["w"], t["g"]) == ("chat", "wechat", "赵总", 0)
    assert t["m"] == [[THEM, "合同改好了吗?"], [ME, "快了"], [THEM, "改好先发我看一下"]]
    assert "Lily" not in json.dumps(t) and "我明天发你" not in json.dumps(t, ensure_ascii=False)       # the list on the left


def test_a_long_message_belongs_to_the_side_of_its_color():
    # The middle of a wide message says nothing about whose it is.
    long = "the driver is at the gate and needs the pickup number"
    t = read("WhatsApp.exe", "WhatsApp", chat([(ME, "On my way"), (THEM, "Which gate?"), (ME, long), (THEM, long)], size=(1010, 700)))
    assert [s for s, _ in t["m"]] == [ME, THEM, ME, THEM]


def test_groups_name_their_writers():
    t = read("Weixin.exe", "微信", chat([(THEM, "明天谁在仓库?", "Lily"), (THEM, "我在", "老陈")], who="物流群(12)"))
    assert t["w"] == "物流群" and t["g"] == 1 and t["m"] == [[THEM, "Lily: 明天谁在仓库?"], [THEM, "老陈: 我在"]]


def test_an_answer_without_words_is_still_an_answer():
    shot = chat([(ME, "看一下"), (THEM, "明天能来吗?")], sticker=ME)
    assert read("Weixin.exe", "微信", shot)["m"][-1] == [ME, PICTURE]
    assert read("Weixin.exe", "微信", chat([(ME, "看一下"), (THEM, "明天能来吗?")]))["m"][-1][0] == THEM


def test_an_answer_in_between_that_was_not_read():
    """They ask, you answer with something the recognition missed, they say thanks. Nobody is waiting."""
    img, lines, box = chat([(THEM, "明天能来吗?"), (ME, "好"), (THEM, "太好了,谢谢")])
    lines = [line for line in lines if line[0][0] != "好"]
    t = talks.read("Weixin.exe", "微信", lines, img, box, AT())
    assert t["m"] == [[THEM, "明天能来吗?"], [ME, PICTURE], [THEM, "太好了,谢谢"]]
    asked = []
    t = talks.read("Weixin.exe", "微信", lines, img, box, AT(), again=lambda piece, where, chinese: asked.append((piece.size, where)) or ([[("好", (60, 60, 30, 30))]] if where[3] - where[1] < 60 else []))
    assert t["m"][1] == [ME, "好"]
    (large, area), (size, (x0, y0, x1, y1)) = asked                  # all messages once more, then the bubble without the round picture next to it
    assert area == (260, 0, 1000, 700) and large[0] > 1.5 * 740
    assert x1 <= 1000 - 52 and x1 - x0 < 50 and size[0] > 3 * (x1 - x0) and size[1] > 5 * (y1 - y0)            # twelve of it


def test_a_chat_of_nothing_but_short_words():
    img, lines, box = chat([(ME, "嗨"), (THEM, "在吗")], who="阿杰")
    read = lambda piece, where, chinese: [[("阿杰" if where[1] < 50 else "在吗" if where[0] < 500 else "嗨", (60, 60, 30, 30))]] if where[3] - where[1] < 60 else []
    t = talks.read("Weixin.exe", "微信", [line for line in lines if line[0][1][0] < 260], img, box, AT(), again=read)
    assert t["w"] == "阿杰" and t["m"] == [[ME, "嗨"], [THEM, "在吗"]]


def test_a_group_with_a_gap_in_its_number():
    t = read("Weixin.exe", "微信", chat([(THEM, "明天谁在仓库?", "Lily")], who="物流群 (1 2)"))
    assert (t["w"], t["g"]) == ("物流群", 1)


def test_old_messages_say_so():
    assert "o" not in read("Weixin.exe", "微信", chat([(THEM, "在吗?")], above="16:02"))
    assert read("Weixin.exe", "微信", chat([(THEM, "在吗?")], above="11月30日 14:02"))["o"] == 21
    assert read("Weixin.exe", "微信", chat([(THEM, "在吗?")], above="星期五 14:02"))["o"] == 3


def test_codes_are_never_kept():
    t = read("Weixin.exe", "微信", chat([(THEM, "登录密码: Hunter-2291x"), (THEM, "验证码 482913")]))
    assert "482913" not in json.dumps(t, ensure_ascii=False) and "Hunter-2291x" not in json.dumps(t, ensure_ascii=False)


# ---- email --------------------------------------------------------------------------------------------------
def test_an_email():
    t = read("OUTLOOK.EXE", "Inbox - sam@lotus.example - Outlook",
             mail("Dana Li", "To: Sam Lee", "Mon 12/21/2026 4:02 PM", ["Hi Sam,", "Can you send me the quote for two 40HC to Savannah by Friday?", "Dana"]))
    assert (t["k"], t["w"], t["s"], t["x"], t["a"], t["o"], t["t"]) == ("mail", "Dana Li", "Quote for 40HC", 0, 0, 0, 16 * 60 + 2)
    assert t["m"][0][0] == THEM and "two 40HC to Savannah" in t["m"][0][1] and "Evergreen" not in t["m"][0][1]


def test_an_ai_with_a_name_of_its_own():
    """In China the law wants "内容由AI生成" under every answer of an AI, Slack writes APP next to its name."""
    offer = [(ME, "帮我安排一下明天"), (THEM, "上午把报价发给王经理,需要我帮你整理成表格吗?")]
    assert "x" not in read("Weixin.exe", "微信", chat(offer, who="小美", above="星期一 14:20"))
    assert read("Weixin.exe", "微信", chat(offer, who="小美", above="内容由AI生成"))["x"] == 1
    said = chat([(THEM, "这个文案是AI生成的吧,重写一下?")], who="小美")                       # a person talking about one
    assert "x" not in read("Weixin.exe", "微信", said)
    img, lines = Image.new("RGB", (1300, 800), "#ffffff"), [words("Jira Cloud", 400, 20, 18)[0]]
    ImageDraw.Draw(img).line((0, 50, 1300, 50), fill="#c0c0c0")
    for name, x in (("Jira Cloud APP", 1), ("Jira Cloud", None)):
        t = read("slack.exe", "Jira Cloud (DM) - Lotus - Slack", (img, [*lines, words(name + " 2:11 PM", 400, 300)[0], words("Can you update OPS-212 by Friday?", 400, 330)[0]], (0, 0, 1300, 800)))
        assert t["m"] == [[THEM, "Can you update OPS-212 by Friday?"]] and t.get("x") == x


def test_a_colleague_is_not_you():
    """amy@ and sam@ at one company: alike enough to be taken for a misread sam@, so her mail counted as yours."""
    title, text = "Holiday schedule - sam@lotus.example - Gmail - Google Chrome", ["Can you send me your dates?"]
    t = read("chrome.exe", title, mail("Amy Chen <amy@lotus.example>", "to me", "4:02 PM (3 hours ago)", text))
    assert t["w"] == "Amy Chen" and t["m"][0][0] == THEM
    assert read("chrome.exe", title, mail("Sam Lee <5am@lotus.example>", "to Amy", "4:02 PM (3 hours ago)", text))["m"][0][0] == ME        # misread


@pytest.mark.parametrize("name", ["物流群(12)", "物流群02)", "物流群(5司", "物流群卩8}", "AI项目组(8〕"])
def test_the_number_of_people_in_a_group_read_badly(name):
    t = read("Weixin.exe", "微信", chat([(THEM, "明天谁在仓库?", "Lily")], who=name))
    assert (t["w"], t["g"]) == (re.split(r"[(\d卩]", name)[0], 1)


def test_small_letters_are_read_again_enlarged():
    """At 100% Windows made "今天鞋去玛头?" of 今天谁去码头?"""
    img, lines, box = chat([(THEM, "今天鞋去玛头?")], who="老陈")
    small = [[(w, (x, y, a, 12)) for w, (x, y, a, _) in line] for line in lines]
    asked = []

    def again(piece, where, chinese):
        k = piece.width / (where[2] - where[0])
        asked.append((where, chinese, round(k, 2)))
        right = chat([(THEM, "今天谁去码头?")], who="老陈")[1]
        return [[(w, ((x - where[0]) * k, (y - where[1]) * k, a * k, b * k)) for w, (x, y, a, b) in line] for line in right]
    t = talks.read("Weixin.exe", "微信", small, img, box, AT(), again)
    assert t["m"] == [[THEM, "今天谁去码头?"]] and asked[0] == ((260, 0, 1000, 700), True, 2.33)
    talks._Look.areas.clear()
    asked.clear()
    talks.read("Weixin.exe", "微信", [[(w, (x, y, a, 22)) for w, (x, y, a, _) in line] for line in lines], img, box, AT(), again)
    assert not [a for a in asked if a[0][3] - a[0][1] > 100]                # large enough: once is enough


def test_replies_the_program_offers_are_nobodys_words():
    """"Yes, it is confirmed." under a question, on a button: with that in the text it looked answered."""
    img, lines, box = mail("Grace Kim", "To: Sam Lee", "Mon 12/21/2026 4:02 PM", ["Can you confirm the pickup time?", "Container   CMAU7654321"])
    for k, t in enumerate(["Yes, it is confirmed.", "I'll check and get back to you.", "No, not yet."]):
        lines.append(words(t, 450 + 290 * k, 300, 14)[0])
    lines.append(words("Are the suggestions above helpful? Yes No", 450, 330, 12)[0])
    t = read("OUTLOOK.EXE", "Inbox - sam@lotus.example - Outlook", (img, lines, box))
    assert t["m"] == [[THEM, "Can you confirm the pickup time? Container CMAU7654321"]] and t["w"] == "Grace Kim"


def test_an_answered_an_automatic_and_a_sent_one():
    text = ["Can you confirm the pickup time?"]
    assert read("olk.exe", "Mail - Sam - Outlook", mail("Dana Li", "To: You", "4:02 PM", text, note="You replied on Mon 12/21/2026 4:40 PM"))["a"] == 1
    assert read("olk.exe", "Mail - Sam - Outlook", mail("DMV", "To: You", "4:02 PM", ["Renew by January 5.", "Please do not reply to this email."]))["x"] == 1
    assert read("OUTLOOK.EXE", "Sent Items - sam@lotus.example - Outlook", mail("Sam Lee", "To: Dana Li", "4:02 PM", text))["m"][0][0] == ME
    gmail = "Quote for 40HC - sam@lotus.example - Gmail - Google Chrome"
    assert read("chrome.exe", gmail, mail("Sam Lee <sam@lotus.example>", "to Dana", "4:02 PM (3 hours ago)", text))["m"][0][0] == ME
    t = read("chrome.exe", gmail, mail("Dana Li <dana@orchid.example>", "to all-staff", "4:02 PM (3 hours ago)", text))
    assert t["m"][0][0] == THEM and t["w"] == "Dana Li"


@pytest.mark.parametrize("program, title, head", [
    ("Mail", "Inbox – iCloud (12 messages)", ["Dana Li Inbox - iCloud 12/18/26 4:02 PM", "Quote for 40HC", "To: Sam Lee"]),                          # Apple Mail
    ("Foxmail.exe", "Foxmail", ["BIG Quote for 40HC", "发件人: Dana Li <dana@orchid.example>", "时间: 2026/12/18 16:02", "收件人: sam <sam@lotus.example>"]),
    ("MailMaster.exe", "网易邮箱大师", ["BIG Quote for 40HC", "发件人: Dana Li <dana@orchid.example>", "收件人: 我 <sam@lotus.example>", "抄送: Lily <lily@lotus.example>", "时间: 2026年12月18日 16:02", "附件: rates.pdf"]),
    ("thunderbird.exe", "Mozilla Thunderbird", ["From Dana Li <dana@orchid.example>", "To Me <sam@lotus.example> 12/18/2026, 4:02 PM", "Subject Quote for 40HC"]),
    ("OUTLOOK.EXE", "Quote for 40HC - Message (HTML)", ["BIG Quote for 40HC", "Dana Li", "To: Sam Lee Fri 12/18/2026 4:02 PM"]),
], ids=["apple", "foxmail", "netease", "thunderbird", "outlook window"])
def test_the_headers_of_other_programs(program, title, head):
    img = Image.new("RGB", (1300, 800), "#ffffff")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 420, 800), fill="#f0f0f0")
    text = ["Hi Sam, we got your rates. I would like", "to confirm the booking today at 5:00 PM,", "can you send me the form?", "From: Sam Lee", "Sent: Thursday 3:10 PM", "To: Dana Li", "Subject: Rates", "The rates are attached."]
    lines = [words(t.removeprefix("BIG "), 450, 40 + 34 * k, 24 if t.startswith("BIG ") else 15)[0] for k, t in enumerate([*head, *text])]
    t = talks.read(program, title, lines, img, None, AT(hours=8))
    assert (t["w"], t["s"], t["o"], t["t"], t["x"]) == ("Dana Li", "Quote for 40HC", 3, 16 * 60 + 2, 0)
    assert [(side, text.replace(" ", "")) for side, text in t["m"]] == [(THEM, "HiSam,wegotyourrates.Iwouldliketoconfirmthebookingtodayat5:00PM,canyousendmetheform?")]


def test_an_email_without_a_line_for_whom():
    t = read("olk.exe", "邮件 - 小马 - Outlook", mail("刘芳", "", "2026/12/18 周五 16:02", ["滞港费减免需要今天回复,可以吗?"], subject="关于滞港费", buttons="答复 全部答复 转发"))
    assert t["w"] == "刘芳" and t["o"] == 3 and t["m"] == [[THEM, "滞港费减免需要今天回复,可以吗?"]]


def test_a_date_that_came_back_as_two_lines():
    """12-22, enlarged at 125%: "2026/12/21周" and "一16:02" became two pieces, and the first one the sender."""
    text = ["滞港费减免需要今天回复,可以吗?"]
    for flat in (False, True):
        img, lines, box = mail("刘芳", "收件人: 小马", "2026/12/18 周", text, subject="关于滞港费", buttons="答复 全部答复 转发")
        x = words("2026/12/18 周", 1080, 114, 12)[1]
        # 五 alone, as flat as 一 would be, and the 1 of 16:02 apart from the rest
        lines += [[("五", (x, 119, 12, 2)), ("1", (x + 16, 114, 4, 11)), ("6:02", (x + 22, 114, 26, 11))]] if flat else [words("五 16:02", x, 114, 12)[0]]
        t = read("olk.exe", "邮件 - 小马 - Outlook", (img, lines, box))
        assert t["w"] == "刘芳" and (t["o"], t["t"]) == (3, 16 * 60 + 2) and t["m"] == [[THEM, text[0]]], (flat, t)


# ---- a week of them -----------------------------------------------------------------------------------------
class Week:
    """Screens at given times. t: hours after Monday 9:00."""
    def __init__(self, path):
        self.store, self.n = Store(path / "t.db", KEY), 0

    def show(self, hours, who, *said, f="wechat", k="chat", app="Weixin.exe", title="微信", **more):
        self.n += 1
        cid = self.store.add(ts=AT(hours=hours), image_path="", dhash=str(self.n), app=app, window_title=title, size=(1, 1), text=f"{who} {self.n}")
        talks.keep(self.store, cid, {"k": k, "f": f, "w": who, "g": 0, "m": [list(m) for m in said], **more})
        return cid

    def mail(self, hours, who, subject, text, side=THEM, **more):
        return self.show(hours, who, (side, text), f="outlook", k="mail", app="OUTLOOK.EXE", title="Inbox - Outlook", s=subject, **{"x": 0, "a": 0, **more})

    def open(self, t):
        return [(w["kind"], w["w"], w["quote"]) for w in talks.waiting(self.store, AT(hours=t))]


@pytest.fixture
def week(tmp_path):
    w = Week(tmp_path)
    yield w
    w.store.close()


def test_a_question_nobody_answered(week):
    week.show(0, "王经理", (ME, "早"), (THEM, "报价什么时候能给我?"))
    assert week.open(1) == []                                       # an hour: give them time
    assert week.open(4) == [("reply", "王经理", "报价什么时候能给我?")]
    week.show(4.1, "王经理", (ME, "早"), (THEM, "报价什么时候能给我?"), (ME, "下午三点前"))
    assert week.open(9) == []


def test_urgent_ones_sooner_but_not_while_you_are_there(week):
    week.show(0, "Dana Li", (THEM, "Can you approve the PO today?"), f="teams")
    assert week.open(.5) == [] and week.open(1) == [("reply", "Dana Li", "Can you approve the PO today?")]
    week.show(1.4, "Dana Li", (THEM, "Can you approve the PO today?"), f="teams")
    assert week.open(1.5) == []                                     # looking at it right now


def test_what_you_said_you_would_do(week):
    week.show(0, "陈师傅", (THEM, "提柜单呢"), (ME, "我一会发你"), (THEM, "好的,谢谢"))
    assert week.open(1) == [("promise", "陈师傅", "我一会发你")]         # their "thanks" doesn't end it
    week.show(2, "陈师傅", (ME, "我一会发你"), (THEM, "好的,谢谢"), (ME, "发你了"))
    assert week.open(3) == []
    week.show(3, "Lily", (THEM, "Packing list?"), (ME, "I'll send it in a minute"), (ME, PICTURE))
    assert week.open(9) == []                                       # sent as a file right after


def test_ok_is_a_promise_too(week):
    week.show(0, "美玲", (THEM, "發票的抬頭可以給我嗎?今天要報帳"), (ME, "好"))
    assert week.open(.5) == [] and week.open(2) == [("promise", "美玲", "發票的抬頭可以給我嗎?今天要報帳")]
    week.show(3, "Tom", (THEM, "coming to the game?"), (ME, "no"))
    week.show(3.1, "Amy", (THEM, "Lunch at noon?"), (ME, "thanks"))
    assert week.open(9) == [("promise", "美玲", "發票的抬頭可以給我嗎?今天要報帳")]


@pytest.mark.parametrize("text, sure", [
    ("这票的重量到底是多少", 1), ("改好了发我一下", 1), ("还缺箱单", 1), ("你定一下吧", 1), ("柜子什么时候能提", 1), ("Fix the PO number and resend", 1),
    ("Which terminal is it at now", 1), ("Following up on the below", 1), ("Is 10 am ok", 1), ("Need your signature on page 4", 1),
    ("家里没牛奶了", .5), ("We never got the signed copy", .5), ("The warehouse is closed today", .5),       # no such words: only a maybe
    ("到家了", 0), ("已经发你邮箱了", 0), ("Sent you the file", 0), ("Great", 0)])
def test_what_asks_for_something(text, sure):
    assert (0 if talks.closing(text) else talks.asks(text)) == sure


@pytest.mark.parametrize("text, sure", [
    ("我明天上午发你", 1), ("等我回公司发你", 1), ("这个我来跟", 1), ("Let me ask my manager", 1), ("I'll look into it", 1), ("Will confirm tomorrow", 1), ("Working on it", 1),
    ("后天出报告", .5), ("We can ship it Thursday", .5), ("今天之内搞定", .5),
    ("已经发你了", 0), ("我昨天就到了", 0), ("I went there last year", 0), ("Done, please check", 0), ("我不吃辣", 0)])
def test_what_is_a_promise(text, sure):
    assert talks.promises(text) == sure


@pytest.mark.parametrize("text", ["好的,谢谢", "好的早点休息", "OK thanks!", "Have a great weekend!", "哈哈哈", "👍", "收到", "行吧", "[OK]", "明天见"])
def test_what_ends_a_conversation(text):
    assert talks.closing(text)
    assert not talks.closing(text + " 把合同发我")


def test_small_talk_is_over_when_it_is_over(week):
    week.show(0, "Kevin", (ME, "Great game"), (THEM, "haha thanks!"))
    week.show(0, "妈妈", (ME, "到家了"), (THEM, "好的早点休息"))
    week.show(0, "Tom", (THEM, "lol"), (THEM, "[...]"))
    assert week.open(9) == []


def test_nothing_came_back(week):
    week.show(0, "Grace", (ME, "Can you send me the wire receipt?"), (THEM, "ok"))
    assert week.open(24) == [] and week.open(49) == [("chase", "Grace", "Can you send me the wire receipt?")]
    week.show(0, "赵总", (THEM, "我明天把合同发你"), (ME, "好的"))
    assert ("chase", "赵总", "我明天把合同发你") in week.open(49)          # they said they would
    # Friday afternoon to Monday morning is not two working days
    week.show(4 * 24 + 6, "Ben", (ME, "Any news on the chassis?"))
    assert not any(w == "Ben" for _, w, _ in week.open(7 * 24))


def test_groups_only_when_it_is_about_you(week):
    week.show(0, "物流群", (THEM, "Lily: 谁能帮我看一下这个柜子?"), g=1)
    week.show(0, "采购群", (THEM, "Lily: 收到"), (THEM, "老陈: @Lily 你能不能发一下单子?"), g=1)
    assert week.open(9) == []
    week.show(9, "采购群", (THEM, "Lily: 收到"), (THEM, "老陈: @小马 你能不能发一下单子?"), (THEM, "Lily: 哈哈"), g=1)
    week.show(9, "公司群", (THEM, "行政: @所有人 周五前交盘点数据,麻烦大家"), g=1)
    assert sorted(w for _, w, _ in week.open(14)) == ["公司群", "采购群"]


def test_nobody_waits_at_an_assistant(week):
    offer = (THEM, "建议你明天这样安排:1. 上午把 40HQ 报价发给王经理 2. 下午三点前付滞港费"), (THEM, "需要我帮你把这些事项整理成表格吗?")
    week.show(0, "元宝", (ME, "帮我安排一下明天"), *offer)
    week.show(0, "Meta AI", (THEM, "Would you like me to add packing tips?"), f="whatsapp")
    week.show(0, "Claude", (ME, "check the shipments"), (THEM, "Three need you. Can you confirm the pickup time by 5pm today?"), (ME, "ok, will do"), f="slack")
    week.mail(0, "ChatGPT", "Reminder: call the terminal", "Would you like me to prepare the questions for the call?")
    week.mail(0, "Otter.ai", "Action items from Ops sync", "Sam to send the packing list. Could you follow up with the vendor?", x=1)
    # In a room it is one of many who write there: only what people ask counts.
    week.show(0, "物流群", (THEM, "老陈: 下午见"), (THEM, "AI助手: @小马 今日待办:1. 发放行单 2. 确认提柜时间"), g=1)
    week.show(0, "采购群", (THEM, "老陈: @AI助手 你能不能总结一下?"), (THEM, "AI助手: 好的,需要我提醒大家吗?"), g=1)
    week.show(0, "小美", (THEM, "需要我帮你把这些事项整理成表格吗?"), x=1)                     # labelled as one, whatever its name
    assert week.open(9) == []
    week.show(9, "Claude Martin", (THEM, "Can you send me the packing list for BL 774201?"), f="teams")
    week.show(9, "AI 项目组", (THEM, "老陈: @小马 今天把测试报告发到群里"), (THEM, "AI助手: 需要我帮忙吗?"), g=1)
    assert sorted(w for _, w, _ in week.open(14)) == ["AI 项目组", "Claude Martin"]


def test_email(week):
    week.mail(0, "Dana Li", "Quote for two 40HC", "Can you send me the quote by Friday?", t=9 * 60)
    week.mail(0, "LinkedIn", "You appeared in 9 searches", "Want to know who looked at your profile?", x=1)
    week.mail(0, "Delta", "Winter sale", "Can you believe it? 40% off until Dec 24. Shop now")
    week.mail(0, "PG&E", "Your bill is ready", "Amount due $148.20. Payment due by January 8, 2027.", x=1)
    week.mail(0, "Bob", "Lunch?", "Are you free on Tuesday?", a=1)                     # answered already
    assert sorted(week.open(4))[0][0] == "due" and sorted(k + " " + w for k, w, _ in week.open(4)) == ["due PG&E", "reply Dana Li"]
    week.mail(5, "Dana Li", "Re: Quote for two 40HC", "Attached, let me know if it works.", ME, t=14 * 60)
    week.mail(5.1, "Dana Li", "Quote for two 40HC", "Can you send me the quote by Friday?", t=9 * 60)      # looked at the first one again
    assert [k for k, *_ in week.open(9)] == ["due"]


def test_an_old_email_opened_again_is_no_news(week):
    week.mail(0, "Dana Li", "Rates for November", "Can you send me the rates?", o=20, t=600)
    week.show(0, "Kevin", (THEM, "在吗?"), o=21)
    assert week.open(5) == [] and week.open(30) == []


def test_scrolling_back_is_not_the_end(week):
    talk = [(THEM, "can you call me?"), (ME, "sure, calling now"), (THEM, "great call, thanks"), (ME, "the quote is in your inbox"), (THEM, "got it"), (ME, "bye")]
    week.show(0, "Amy", *talk[2:])
    week.show(.01, "Amy", *talk[:4])                                # older ones, never on the screen before
    assert week.open(9) == []
    week.show(.02, "Amy", (THEM, "do you have the invoice number?"), (THEM, "and the address?"))      # far up, nothing in common
    assert week.open(9) == []
    week.show(9, "Amy", (THEM, "Which address should I use?"))      # hours later the chat opens at its end
    assert week.open(14) == [("reply", "Amy", "Which address should I use?")]


def test_misread_characters_stay_one_conversation(week):
    week.show(0, "王经理", (THEM, "明天上午十点的会议室订好了吗?"), (ME, "看一下"), (THEM, "麻烦尽快"))
    week.show(.2, "王经埋", (THEM, "明天上午十点的会议室订好了吗?"), (ME, "看一下"), (THEM, "麻烦尽快"), (ME, "订好了,三楼"))
    assert week.open(9) == []
    week.show(10, "李经理", (THEM, "你们周五来几个人?"))
    assert [w for _, w, _ in week.open(14)] == ["李经理"]


def test_a_message_without_request_words_is_a_maybe(week):
    week.show(0, "Amy", (THEM, "家里没牛奶了"))
    week.show(0, "Lily", (THEM, "Can you call the terminal?"))
    assert [(w["w"], w["sure"]) for w in talks.waiting(week.store, AT(hours=4))] == [("Lily", True), ("Amy", False)]


def test_what_settles_it(week):
    now = AT(hours=30)
    week.show(0, "Dana", (THEM, "Which gate?"))
    rows = lambda: talks.recent(week.store, 0, now)
    assert not talks.settled(rows(), "wechat|dana", "reply", AT())
    week.show(1, "Dana", (THEM, "Which gate?"), (ME, "Gate 4"))
    assert talks.settled(rows(), "wechat|dana", "reply", AT()) and not talks.settled(rows(), "wechat|dana", "promise", AT())
    assert talks.since(week.store, "wechat|dana", AT(), now)[0][2:] == (ME, "Gate 4")
    week.show(2, "Dana", (ME, "Gate 4"), (ME, "I sent you the map, done"))
    assert talks.settled(rows(), "wechat|dana", "promise", AT()) and not talks.settled(rows(), "wechat|dana", "chase", AT(hours=2))
    week.mail(3, "Bob", "Lunch on Tuesday?", "Are you free?", a=0)
    assert not talks.settled(rows(), "outlook|lunchontuesday", "reply", AT(hours=3))
    week.mail(4, "Bob", "Lunch on Tuesday?", "Are you free?", a=1)
    assert talks.settled(rows(), "outlook|lunchontuesday", "reply", AT(hours=3))


# ---- while recording ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("wanted", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("corner", [(0, 0), (-1400, 60)], ids=["one screen", "second screen on the left"])
def test_the_recorder_notes_the_window_in_front(loop, monkeypatch, wanted, corner):
    settings = load_settings(loop.cfg.data_dir)
    settings.auto_todos = wanted                    # Settings: "Find to-dos for me"
    save_settings(loop.cfg.data_dir, settings)
    img, lines, (l, t, r, b) = chat([(ME, "快了"), (THEM, "合同改好了吗?")], who="赵总", at=(300, 120))
    ox, oy = corner
    front = ("Weixin.exe", "微信", (l + ox, t + oy, r + ox, b + oy), 7)
    monkeypatch.setattr(recorder, "active_window", lambda: front[:2])
    monkeypatch.setattr(recorder, "visible_windows", lambda: [front, ("notepad.exe", "Can you call me?", (ox, oy, ox + 1400, oy + 900), 8)])
    monkeypatch.setattr(recorder, "grab_screen", lambda monitor: (img.copy(), *corner))
    loop.lines, loop.text = lines, "合同改好了吗?"
    loop.run(seconds=4)
    kept = talks.recent(loop.db, 0)
    assert loop.db.stats()["captures"] == 1 and len(kept) == wanted
    if wanted:
        assert kept[0][2]["w"] == "赵总" and kept[0][2]["m"] == [[ME, "快了"], [THEM, "合同改好了吗?"]]


def test_a_record_is_kept_even_if_reading_it_fails(loop, monkeypatch):
    monkeypatch.setattr(recorder, "active_window", lambda: ("Weixin.exe", "微信"))
    monkeypatch.setattr(talks, "read", lambda *a, **k: 1 / 0)
    loop.run(seconds=4)
    assert loop.db.stats()["captures"] == 1 and talks.recent(loop.db, 0) == []


# ---- keeping and forgetting -----------------------------------------------------------------------------------
def test_kept_small_and_gone_with_the_screenshot(week):
    a = week.show(0, "Dana", (THEM, "Which gate should the driver use?"))
    b = week.show(.1, "Dana", (THEM, "Which gate should the driver use ?"))            # the same screen, read slightly differently
    c = week.show(.2, "Dana", (THEM, "Which gate should the driver use?"), (ME, "4"))
    data = dict(week.store.conn.execute("SELECT capture_id, data FROM talks"))
    assert data[b] == f"={a}" and data[c][0] == "{"
    assert [cid for cid, *_ in talks.recent(week.store, 0)] == [a, b, c]
    week.store.delete_captures([a])
    assert [cid for cid, *_ in talks.recent(week.store, 0)] == [c]                     # b only pointed at a
    week.store.delete_captures([b, c])
    assert talks.recent(week.store, 0) == []
    assert week.store.conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0


def test_forgotten_after_three_weeks(week):
    week.show(0, "Dana", (THEM, "Which gate?"))
    talks.prune(week.store, AT(days=20))
    assert week.store.conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 1
    talks.prune(week.store, AT(days=22))
    assert week.store.conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0
    assert week.store.conn.execute("SELECT COUNT(*) FROM captures").fetchone()[0] == 1
    week.show(1, "Dana", (THEM, "Which gate?"))
    talks.prune(week.store, AT(hours=2), days=0)                    # "Find to-dos for me" was turned off
    assert week.store.conn.execute("SELECT COUNT(*) FROM talks").fetchone()[0] == 0


def test_unknown_sides_are_only_a_maybe(week):
    week.show(0, "Dana", (UNKNOWN, "can you send me the packing list?"), f="slack")
    assert [k for k, *_ in week.open(4)] == ["unclear"]
