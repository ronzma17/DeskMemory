from PIL import Image

from deskmemory.browser import clean_url
from deskmemory.redact import (entropy, find_sensitive, join_words, luhn_ok, redact, redact_for_ai,
                                 sensitive_boxes)
from deskmemory.store import Store


# ---- what gets caught ------------------------------------------------------------------
def test_cards():
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112")
    assert redact("Card: 4111 1111 1111 1111 exp 12/28")[0] == "Card: [CARD] exp 12/28"
    assert redact("Amex 3782-822463-10005")[0] == "Amex [CARD]"
    assert redact("银联 6222 0212 3456 7894")[0] == "银联 [CARD]"


def test_keys_passwords_codes():
    assert redact("OPENAI_API_KEY=sk-proj-AbCdEf1234567890GhIjKlMn")[0] == "OPENAI_API_KEY=[SECRET]"
    assert redact("aws AKIAIOSFODNN7EXAMPLE")[0] == "aws [SECRET]"
    assert redact("password: Hunter2025!")[0] == "password: [SECRET]"
    assert redact("密码：abc12345好的")[0] == "密码：[SECRET]好的"   # stops at Chinese
    assert redact("您的验证码是 482913，5分钟内有效")[0] == "您的验证码是 [CODE]，5分钟内有效"
    assert redact("482913 is your one-time passcode")[0] == "[CODE] is your one-time passcode"


# ---- what must NOT be caught (your everyday numbers) ------------------------------------
def test_passwords_for_one_app():
    """The pages where people make one for Settings > Connections show it in plain letters."""
    for page, kept in (
            ("Generated app password\nYour app password for your device\nqwtz uiop asdf ghjk\nHow to use it", "How to use it"),
            ("生成的应用专用密码\n适用于您设备的应用专用密码\nhave been with them\n使用方法", "使用方法"),
            ("應用程式密碼：qwtz uiop asdf ghjk，請妥善保存", "請妥善保存"),
            ("Your app-specific password is:\nqwtz-uiop-asdf-ghjk\nDone", "Done"),
            ("POP3/IMAP/SMTP 服务\n您的授权码：qwtzuiopasdfghjk\n请妥善保管", "请妥善保管"),
            ("使用授权密码登录第三方邮件客户端\nQWTZUIOPASDFGHJK\n只显示一次", "只显示一次"),
            ("Done\nqwtz uiop asdf ghjk\nBack", "Back"),                    # its name wasn't read
            ("qwtz-uiop-asdf-ghjk", "")):
        out = redact_for_ai(page)
        assert "[SECRET]" in out and kept in out, out
        assert not any(w in out.lower() for w in ("uiop", "ghjk", "been with")), out
    for text in ("They have been with them\nhave been with them\nthis will help your", "An app password is a 16-digit passcode",
                 "一次性授权码已过期，请重新获取", "look at the four-part-list-here now", "app passwords: how they work"):
        assert redact_for_ai(text) == text


def test_the_secret_address_of_a_calendar():
    """Google shows it when somebody connects a calendar in Settings > Connections. Whoever has it can read all of the calendar."""
    for text in ("Secret address in iCal format\nhttps://calendar.google.com/calendar/ical/mia%40example.com/private-0a1b2c3d4e5f60718293a4b5c6d7e8f9/basic.ics\nCopy",
                 "…google.com/calendar/ical/mia%40example.com/private-0a1b2c3d4e5f6071\n8293a4b5c6d7e8f9/basic.ics\nCopy"):
        out = redact_for_ai(text)
        assert "private-[SECRET]/basic.ics\nCopy" in out and "0a1b" not in out and "8293" not in out, out
    for text in ("https://calendar.google.com/calendar/ical/en.usa%23holiday%40group.v.calendar.google.com/public/basic.ics", "example.com/private-facade/notes"):
        assert redact_for_ai(text) == text


def test_a_day_is_not_a_code():
    """A to-do about 2FA used to hide its day, and the same day of every other to-do. So did an id that ends in "2fa"."""
    for text in ("- content: Turn on 2FA; dueDate: 2026-12-30\n- content: Pay rent; dueDate: 2026-12-30", "[m0902fa] Wed 2026-12-30 14:00-15:00: Dentist",
                 "id: [id c772fa]; due: 2027-01-05 10:00", "换掉旧的 OTP; due: 2027/1/5", "验证码登录 2027年1月5日上线", "安全码\n2026.12.30"):
        assert redact_for_ai(text) == text
    assert redact_for_ai("Your 2FA code is 482913, good until 2026-12-30") == "Your 2FA code is [CODE], good until 2026-12-30"
    for code in ("20261230", "2026-1230", "2026-13-30", "2026 1230", "2026-12-301", "2026"):
        assert "2026" not in redact_for_ai(f"验证码：{code}"), code


def test_freight_numbers_untouched():
    for t in ["Container CMAU1234567 / TCNU7075028", "HBL# CNJ260800529 MBL# HLCUSHA2608GMAN5",
              "HS 9403.20.0050 / 9403200000", "Tel 562-951-6018", "FedEx 7946 1234 5678",
              "UPS 1Z999AA10123456784", "Invoice AIC2611A334836", "PO 4111111111 qty 1200",
              "commit 9fceb02d0ae598e95dc970b74767f19372d61af8",
              "uuid 6af3b495-5630-83e8-a307-b485e009352d", "Reset your password on the login page",
              "HS code 940320", "中文品名：木床 材质：木+铁"]:
        assert find_sensitive(t) == [], t


def test_entropy_tells_ids_from_keys():
    assert entropy("aaaaaaaa") == 0
    assert entropy("CMAU1234567") < 3.6 < 4.0 < entropy("Xq7Lp2Rz9Kd4Wm8Ns3Vb6Ty1Fh5Gj0Ac")


# ---- where to black out on the screenshot -------------------------------------------------
def test_boxes_cover_only_the_card_words():
    line = [("Card", (10, 10, 40, 12)), ("4111", (60, 10, 40, 12)), ("1111", (105, 10, 40, 12)),
            ("1111", (150, 10, 40, 12)), ("1111", (195, 10, 40, 12)), ("exp", (240, 10, 30, 12))]
    boxes = sensitive_boxes([line], pad=0)
    assert boxes == [(60, 10, 100, 22), (105, 10, 145, 22), (150, 10, 190, 22), (195, 10, 235, 22)]


def test_chinese_words_joined_without_spaces():
    zh = [("密", (0, 0, 1, 1)), ("码", (0, 0, 1, 1)), ("：", (0, 0, 1, 1)), ("abc12345", (5, 0, 9, 9))]
    assert join_words(zh)[0] == "密码：abc12345"
    assert sensitive_boxes([zh], pad=0) == [(5, 0, 14, 9)]


# ---- everything that enters the database is redacted ---------------------------------------
def test_store_redacts_even_if_caller_forgets(tmp_path):
    s = Store(tmp_path / "r.db")
    s.add(ts=1, image_path="a.jpg", dhash="0", app="chrome.exe",
          window_title="Pay - 4111 1111 1111 1111", size=(1, 1),
          text="token ghp_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789\nCMAU1234567")
    all_text = " ".join(t for (t,) in s.conn.execute("SELECT text FROM lines"))
    assert "4111" not in all_text and "ghp_" not in all_text
    assert "[CARD]" in all_text and "[SECRET]" in all_text
    assert s.search("CMAU1234567")            # normal content still searchable


def test_rebuild_redacts_old_rows(tmp_path):
    s = Store(tmp_path / "o.db")
    s.add(ts=1, image_path="a.jpg", dhash="0", app="x", window_title="", size=(1, 1), text="hi")
    # A line saved by an older version, before redaction existed:
    s.conn.execute("INSERT INTO lines (id, h, text) VALUES (99, 0, 'password: Hunter2025!')")
    s.conn.execute("INSERT INTO lines_fts (rowid, text) VALUES (99, 'password: Hunter2025!')")
    s.conn.execute("INSERT INTO links (line_id, capture_id) VALUES (99, 1)")
    s.conn.commit()
    s.rebuild_text()
    assert s.search("Hunter2025") == [] and s.search("password")


def test_url_path_ids_removed():
    assert clean_url("https://auth.cma-cgm.com/as/GnxXdv0BnY/resume/as/authorization.ping") == \
        "https://auth.cma-cgm.com/as/:id/resume/as/authorization.ping"
    # Lower-case hex ids (ChatGPT chats) and numbers are not secrets: kept.
    assert clean_url("https://chatgpt.com/c/6af3b495-5630-83e8-a307-b485e009352d").endswith("b485e009352d")
    assert clean_url("https://www.beamjobs.com/resume-builder/2498426776/finish").endswith("/finish")


# ---- false alarms found on real recorded data (2026-11-20) -------------------------------
def test_real_false_alarms_fixed():
    for t in ["mail.google.com/mail/u/0/#inbox/FMfcgzQjgqJGHSjMxbSvLCnMSsvhzfFB",
              "T!EXX Pending Release-CC Georgia-Pending-Payment-Flash",
              "Thebe10wcontamer(s)aresubjecttoTerminalandSSLLFDsmaydifferPleaseconfirm2026",
              "CHN4138674-NOA-CMACGM-CMA CGM GEORGIA-CFBSW-EXX0J0W19",
              "Su Mo Tu 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17"]:
        assert find_sensitive(t) == [], t


def test_true_hit_on_real_data_still_caught():
    assert redact("your one time verification code: 261054")[0] == \
        "your one time verification code: [CODE]"


def test_switch_rate_separates_keys_from_words():
    from deskmemory.redact import switch_rate
    assert switch_rate("Xq7Lp2RzK9mW4vB8nT3cY6hJ") > 0.5     # generated key
    assert switch_rate("PleaseconfirmwithpickupOOCL2026") < 0.3  # words, spaces lost


def test_ids_in_web_addresses_are_not_secrets():
    from deskmemory.redact import find_sensitive
    assert find_sensitive("mail.google.com/mail/u/0/#inbox/FMfcgzQbf1LxwBnmV7kvMxTqRrWpZhJd") == []
    # ...but a token in the query string, or a known key format, still is
    assert find_sensitive("example.com/reset?token=Xq7Lp2RzK9mW4vB8nT3cY6hJ")
    assert find_sensitive("api.example.com/v1/ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5")


def test_value_found_by_one_engine_is_hidden_in_all():
    # Live test 2026-11-20: only one engine kept the keyword, another read just the number.
    from deskmemory.redact import redact, sensitive_boxes
    text = "482913\n验证码:482913\nContainer CMAU1234567"
    out, counts = redact(text)
    assert "482913" not in out and "CMAU1234567" in out
    lines = [[("482913", (10, 10, 60, 12))],                                   # en-US engine
             [("验", (0, 40, 12, 12)), ("证", (12, 40, 12, 12)), ("码", (24, 40, 12, 12)),
              ("：", (36, 40, 6, 12)), ("482913", (44, 40, 60, 12))],          # zh engine
             [("Container", (0, 70, 60, 12)), ("CMAU1234567", (64, 70, 80, 12))]]
    boxes = sensitive_boxes(lines, pad=0)
    assert (10, 10, 70, 22) in boxes and (44, 40, 104, 52) in boxes
    assert all(b[1] < 70 for b in boxes)  # the container line is untouched
