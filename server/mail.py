"""Localized DeskMemory verification and subscription emails.

Verification codes use matching plain text and lightweight HTML. Keep them
readable without external images, links or hidden preview text.

render(kind, code, lang, minutes) -> (subject, text, html)
    kind: "signup" | "reset" | "pin" | "delete"
    lang: "en" | "zh-Hans" | "zh-Hant" (anything else: English)
"""
from __future__ import annotations

from html import escape
import re

LOGO = "https://mydeskmemory.com/img/brain.png"
SITE = "https://mydeskmemory.com/"

INK, PAPER, MUTED = "#1E1530", "#FBF7F4", "#6B6078"
FONT = "Inter,-apple-system,'Segoe UI',Roboto,'Microsoft YaHei','PingFang SC','Microsoft JhengHei',sans-serif"

T = {
    "en": {
        "subject": "{code} is your DeskMemory code",
        "signup": ("Verify your email", "Enter this code in DeskMemory to create your account."),
        "reset": ("Reset your password", "Enter this code in DeskMemory to set a new password."),
        "pin": ("Set your app PIN", "Enter this code in DeskMemory to set or reset the app PIN on your computer."),
        "delete": ("Confirm deletion", "Enter this code in DeskMemory to confirm deleting your records or your account. "
                                       "This can't be undone."),
        "valid": "This code expires in {minutes} minutes and can only be used once.",
        "notyou": "Never share this code. If you didn't request it, you can ignore this email.",
        "careful": "Never share this code. If you didn't request it, someone may be using your computer.",
        "nomore": "We can't send more codes today. Try again tomorrow, or sign in with Google.",
    },
    "zh-Hans": {
        "subject": "{code} 是你的 DeskMemory 验证码",
        "signup": ("验证邮箱", "在 DeskMemory 中输入以下验证码，完成注册。"),
        "reset": ("重置密码", "在 DeskMemory 中输入以下验证码，设置新密码。"),
        "pin": ("设置 App 锁 PIN", "在 DeskMemory 中输入以下验证码，设置或重置这台电脑上的 App 锁 PIN。"),
        "delete": ("确认删除", "在 DeskMemory 中输入以下验证码，确认删除你的记录或账号。删除后无法恢复。"),
        "valid": "验证码在 {minutes} 分钟内有效，只能使用一次。",
        "notyou": "请勿将验证码告诉他人。如果你没有申请验证码，请忽略这封邮件。",
        "careful": "请勿将验证码告诉他人。如果你没有申请验证码，可能有人正在使用你的电脑。",
        "nomore": "今天无法再发送验证码。请明天再试，或用 Google 登录。",
    },
    "zh-Hant": {
        "subject": "{code} 是你的 DeskMemory 驗證碼",
        "signup": ("驗證電子郵件", "在 DeskMemory 中輸入以下驗證碼，完成註冊。"),
        "reset": ("重設密碼", "在 DeskMemory 中輸入以下驗證碼，設定新密碼。"),
        "pin": ("設定 App 鎖 PIN", "在 DeskMemory 中輸入以下驗證碼，設定或重設這台電腦上的 App 鎖 PIN。"),
        "delete": ("確認刪除", "在 DeskMemory 中輸入以下驗證碼，確認刪除你的記錄或帳號。刪除後無法復原。"),
        "valid": "驗證碼在 {minutes} 分鐘內有效，只能使用一次。",
        "notyou": "請勿將驗證碼告訴他人。如果你沒有申請驗證碼，請忽略這封郵件。",
        "careful": "請勿將驗證碼告訴他人。如果你沒有申請驗證碼，可能有人正在使用你的電腦。",
        "nomore": "今天無法再寄送驗證碼。請明天再試，或用 Google 登入。",
    },
}


def pick_lang(lang: str | None) -> str:
    """The app sends its own language ("en", "zh-Hans", "zh-Hant"); be forgiving about the rest."""
    lang = str(lang or "").strip()
    if lang in T:
        return lang
    low = lang.lower()
    if low.startswith("zh"):
        return "zh-Hant" if any(x in low for x in ("hant", "tw", "hk", "mo")) else "zh-Hans"
    return "en"


def no_more(lang: str | None) -> str:
    """What the app shows instead when no code goes out. Every version shows the server's own sentence."""
    return T[pick_lang(lang)]["nomore"]


def render(kind: str, code: str, lang: str | None = "en", minutes: int = 10) -> tuple[str, str, str]:
    language = pick_lang(lang)
    t = T[language]
    title, line = t[kind]
    valid = t["valid"].format(minutes=minutes)
    warn = t["careful"] if kind in ("pin", "delete") else t["notyou"]
    subject = t["subject"].format(code=code)
    text = "\n\n".join((title, line, code, valid, warn))
    # Keep all digits together for copying and autofill, including leading zeros.
    html = f"""<!doctype html>
<html lang="{language}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:24px;font:16px/1.5 sans-serif">
<h1 style="font-size:21px">{escape(title)}</h1>
<p>{escape(line)}</p>
<p><strong style="font:700 28px monospace;letter-spacing:3px">{escape(code)}</strong></p>
<p>{escape(valid)}</p>
<p>{escape(warn)}</p>
</body></html>"""
    return subject, text, html


# ---- 12-14: "welcome to Pro / Max": what was bought, that it renews and how to cancel ---------------
# California's automatic renewal law wants this acknowledgment in a form the customer can keep.
# Written as a friendly welcome; the subscription details sit in their own calm box.
SUB = {
    "en": {
        "subject": "Welcome to DeskMemory {plan}",
        "title": "You're on {plan}",
        "line": "Thanks for subscribing. Everything in {plan} is unlocked and ready in the app.",
        "label": "Your subscription",
        "price": "{plan} · {price} per {unit}",
        "unit": {"month": "month", "year": "year"},
        "renew": "Renews automatically every {unit} until you cancel.",
        "cancel": "Cancel anytime in DeskMemory: Settings > Subscription > Manage subscription. "
                  "You keep {plan} until the end of the period you paid for.",
        "help": "Questions? Write to support@mydeskmemory.com.",
        "tagline": "DeskMemory · your second brain",
        "why": "You got this email because you subscribed to DeskMemory {plan}.",
    },
    "zh-Hans": {
        "subject": "欢迎使用 DeskMemory {plan}",
        "title": "你已升级为 {plan}",
        "line": "感谢订阅。{plan} 的全部功能已经解锁，回到 DeskMemory 就能用。",
        "label": "订阅信息",
        "price": "{plan} · 每{unit} {price}",
        "unit": {"month": "月", "year": "年"},
        "renew": "每{unit}自动续费，直到你取消。",
        "cancel": "可随时在 DeskMemory 里取消：设置 → 订阅 → 管理订阅。取消后，{plan} 可用到已付费周期结束。",
        "help": "有问题请发邮件到 support@mydeskmemory.com。",
        "tagline": "DeskMemory · 你的第二大脑",
        "why": "你收到这封邮件，是因为你订阅了 DeskMemory {plan}。",
    },
    "zh-Hant": {
        "subject": "歡迎使用 DeskMemory {plan}",
        "title": "你已升級為 {plan}",
        "line": "感謝訂閱。{plan} 的全部功能已經解鎖，回到 DeskMemory 就能用。",
        "label": "訂閱資訊",
        "price": "{plan} · 每{unit} {price}",
        "unit": {"month": "月", "year": "年"},
        "renew": "每{unit}自動續費，直到你取消。",
        "cancel": "可隨時在 DeskMemory 裡取消：設定 → 訂閱 → 管理訂閱。取消後，{plan} 可用到已付費週期結束。",
        "help": "有問題請寄信到 support@mydeskmemory.com。",
        "tagline": "DeskMemory · 你的第二大腦",
        "why": "你收到這封郵件，是因為你訂閱了 DeskMemory {plan}。",
    },
}
# The name in English and in Chinese, and the price of a month and of a year. "pro" is Pro at its former price.
# The bigger sizes of Max are called by their Credits next to Pro's, as in the app.
PLANS = {"pro": ("Pro", "Pro", "$16.99", "$179.88"), "pro20": ("Pro", "Pro", "$20", "$204"),
         "max": ("Max", "Max", "$100", "$1,068"),
         "max200": ("Max 10×", "Max 10 倍", "$200", "$2,136"), "max500": ("Max 25×", "Max 25 倍", "$500", "$5,340")}


def _fill(words: dict, plan: str, cycle: str, code: str, **values) -> dict:
    """The sentences with the plan's name and price in them. "Max 10 倍" is followed by no space in Chinese."""
    english, chinese, month, year = PLANS.get(plan) or PLANS["pro"]
    values.update(plan=english if code == "en" else chinese, price=year if cycle == "year" else month)
    return {k: re.sub(r"(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])", "", v.format(**values)) if isinstance(v, str) else v
            for k, v in words.items()}


def render_subscribed(plan: str, cycle: str, lang: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html). No language known: English, then Simplified Chinese below it."""
    cycle = "year" if cycle == "year" else "month"
    langs = [pick_lang(lang)] if lang else ["en", "zh-Hans"]
    return _letter([_fill(SUB[code], plan, cycle, code, unit=SUB[code]["unit"][cycle]) for code in langs])


def _letter(parts: list[dict]) -> tuple[str, str, str]:
    """(subject, text, html) of the same message in one or two languages."""
    first = parts[0]
    subject = first["subject"] + (" · " + parts[1]["subject"] if len(parts) > 1 else "")
    text = "\n\n----\n\n".join(
        f"{p['title']}\n\n{p['line']}\n\n{p['label']}\n{p['price']}\n{p['renew']}\n{p['cancel']}\n\n{p['help']}"
        for p in parts) + f"\n\n— {first['tagline']}\n{SITE}"
    return subject, text, _sub_html(parts)


def _sub_html(parts: list[dict]) -> str:
    e = escape
    first = parts[0]
    blocks = "".join(f"""
    <tr><td style="background:#ffffff;border:2px solid {INK};border-right-width:6px;border-bottom-width:6px;border-radius:14px;padding:26px 20px 22px">
      <h1 style="margin:0 0 10px;font:800 24px/1.3 {FONT};color:{INK}">{e(p['title'])}</h1>
      <p style="margin:0 0 18px;font:400 16px/1.6 {FONT};color:{INK}">{e(p['line'])}</p>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td
        style="background:{PAPER};border:1px solid #E5DCD3;border-radius:10px;padding:14px 16px">
        <div style="font:700 13px {FONT};color:{MUTED};letter-spacing:.3px;margin-bottom:6px">{e(p['label'])}</div>
        <div style="font:700 15px/1.6 {FONT};color:{INK}">{e(p['price'])}</div>
        <div style="font:400 14px/1.6 {FONT};color:{INK}">{e(p['renew'])}</div>
        <div style="font:400 14px/1.6 {FONT};color:{MUTED};margin-top:6px">{e(p['cancel'])}</div>
      </td></tr></table>
      <p style="margin:16px 0 0;font:400 14px/1.55 {FONT};color:{MUTED}">{e(p['help'])}</p>
    </td></tr>
    <tr><td style="height:14px"></td></tr>""" for p in parts)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">
<title>{e(first['title'])}</title></head>
<body style="margin:0;padding:0;background:{PAPER}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER}">
<tr><td align="center" style="padding:32px 14px">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px">
    <tr><td style="padding:0 4px 16px">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>
        <td style="vertical-align:middle"><img src="{LOGO}" width="38" height="38" alt="" style="display:block;image-rendering:pixelated"></td>
        <td style="vertical-align:middle;padding-left:9px;font:800 20px {FONT};color:{INK};letter-spacing:-.3px">DeskMemory</td>
      </tr></table>
    </td></tr>{blocks}
    <tr><td align="center" style="padding:6px 10px 0;font:600 13px {FONT};color:{INK}">
      <a href="{SITE}" style="color:{INK};text-decoration:none">{e(first['tagline'])}</a></td></tr>
    <tr><td align="center" style="padding:6px 10px 0;font:400 12px/1.5 {FONT};color:{MUTED}">{e(first['why'])}</td></tr>
  </table>
</td></tr></table>
</body></html>"""


# ---- 12-14: a yearly plan's reminder before it renews (California: 15-45 days before) ---------------
RENEW = {
    "en": {
        "subject": "Your DeskMemory {plan} renews on {date}",
        "title": "Your {plan} plan renews soon",
        "line": "Just a heads-up: your yearly {plan} subscription renews automatically on {date}.",
        "label": "Your subscription",
        "price": "{plan} · {price} per year",
        "renew": "Renews automatically on {date} at {price}. Nothing to do if you'd like to keep it.",
        "cancel": "Don't want it to renew? Cancel before then in DeskMemory: Settings > Subscription > "
                  "Manage subscription. You keep {plan} until the end of the year you paid for.",
        "help": "Questions? Write to support@mydeskmemory.com.",
        "tagline": "DeskMemory · your second brain",
        "why": "You got this email because you have a yearly DeskMemory {plan} subscription.",
    },
    "zh-Hans": {
        "subject": "你的 DeskMemory {plan} 将于{date}续费",
        "title": "{plan} 年付即将续费",
        "line": "提醒一下：你的 {plan} 年付订阅将于{date}自动续费。",
        "label": "订阅信息",
        "price": "{plan} · 每年 {price}",
        "renew": "将于{date}自动续费 {price}。想继续使用的话，什么都不用做。",
        "cancel": "不想续费的话，在此之前到 DeskMemory 里取消：设置 → 订阅 → 管理订阅。取消后，{plan} 可用到已付费的这一年结束。",
        "help": "有问题请发邮件到 support@mydeskmemory.com。",
        "tagline": "DeskMemory · 你的第二大脑",
        "why": "你收到这封邮件，是因为你订阅了 DeskMemory {plan} 年付。",
    },
    "zh-Hant": {
        "subject": "你的 DeskMemory {plan} 將於{date}續費",
        "title": "{plan} 年付即將續費",
        "line": "提醒一下：你的 {plan} 年付訂閱將於{date}自動續費。",
        "label": "訂閱資訊",
        "price": "{plan} · 每年 {price}",
        "renew": "將於{date}自動續費 {price}。想繼續使用的話，什麼都不用做。",
        "cancel": "不想續費的話，在此之前到 DeskMemory 裡取消：設定 → 訂閱 → 管理訂閱。取消後，{plan} 可用到已付費的這一年結束。",
        "help": "有問題請寄信到 support@mydeskmemory.com。",
        "tagline": "DeskMemory · 你的第二大腦",
        "why": "你收到這封郵件，是因為你訂閱了 DeskMemory {plan} 年付。",
    },
}


def _date(ts: float, code: str) -> str:
    from datetime import datetime, timezone
    d = datetime.fromtimestamp(ts, timezone.utc)
    return f"{d.strftime('%B')} {d.day}, {d.year}" if code == "en" else f"{d.year}年{d.month}月{d.day}日"


def render_renewal(plan: str, renews_at: float, lang: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html) for a yearly plan's renewal reminder. No language known: English,
    then Simplified Chinese below it (as the welcome email)."""
    langs = [pick_lang(lang)] if lang else ["en", "zh-Hans"]
    return _letter([_fill(RENEW[code], plan, "year", code, date=_date(renews_at, code)) for code in langs])


# ---- 12-24: automatic reload of Credits. What the member agreed to, a reminder of it once a year (both for
# California's automatic renewal law), and that it went off because a payment failed ------------------------
RELOAD = {
    "en": {
        "on": {
            "subject": "Automatic reload of Credits is on",
            "title": "Automatic reload is on",
            "line": "When you have fewer than {below} Credits left, or too few for an answer, DeskMemory buys {points} "
                    "more for you.",
            "label": "What you agreed to",
            "price": "{points} Credits · {price} each time",
            "renew": "Charged to the payment method of your subscription, {cap} at most in a calendar month (UTC), "
                     "until you turn it off. Stripe emails you a receipt for every purchase.",
            "cancel": "Turn it off anytime in DeskMemory: Settings > Subscription > Automatic reload. It also turns off "
                      "when you cancel renewal or your subscription ends. Credits you bought never expire.",
            "help": "Questions? Write to support@mydeskmemory.com.",
            "tagline": "DeskMemory · your second brain",
            "why": "You got this email because you turned on automatic reload in DeskMemory.",
        },
        "yearly": {"subject": "Reminder: automatic reload of Credits is on", "title": "Automatic reload is still on"},
        "off": {
            "subject": "Automatic reload of Credits is off",
            "title": "Automatic reload is off",
            "line": "The payment of {price} for {points} Credits didn't go through, so we turned automatic reload off. "
                    "You weren't charged.",
            "label": "To turn it on again",
            "price": "Check the payment method of your subscription",
            "renew": "In DeskMemory: Settings > Subscription > Manage subscription.",
            "cancel": "Then turn on automatic reload on the same page. Your plan and the Credits you have stay as they are.",
        },
    },
    "zh-Hans": {
        "on": {
            "subject": "自动加购点数已开启",
            "title": "自动加购点数已开启",
            "line": "剩余点数少于 {below} 点，或不够完成一个回答时，DeskMemory 会自动为你加购 {points} 点。",
            "label": "你同意的内容",
            "price": "{points} 点 · 每次 {price}",
            "renew": "从订阅使用的付款方式扣款，每个自然月（UTC）最多 {cap}，直到你关闭。每次加购后，Stripe 会把收据发到这个邮箱。",
            "cancel": "可随时在 DeskMemory 里关闭：设置 → 订阅 → 自动加购点数。取消续费或订阅结束时也会自动关闭。加购的点数不会过期。",
            "help": "有问题请发邮件到 support@mydeskmemory.com。",
            "tagline": "DeskMemory · 你的第二大脑",
            "why": "你收到这封邮件，是因为你在 DeskMemory 开启了自动加购点数。",
        },
        "yearly": {"subject": "提醒：自动加购点数仍在开启", "title": "自动加购点数仍在开启"},
        "off": {
            "subject": "自动加购点数已关闭",
            "title": "自动加购点数已关闭",
            "line": "加购 {points} 点（{price}）时付款没有成功，所以自动加购已关闭。这次没有扣款。",
            "label": "想重新开启的话",
            "price": "先检查订阅使用的付款方式",
            "renew": "在 DeskMemory 里打开：设置 → 订阅 → 管理订阅。",
            "cancel": "然后在同一页重新开启自动加购点数。你的套餐和已有点数不受影响。",
        },
    },
    "zh-Hant": {
        "on": {
            "subject": "自動加購點數已開啟",
            "title": "自動加購點數已開啟",
            "line": "剩餘點數少於 {below} 點，或不夠完成一個回答時，DeskMemory 會自動為你加購 {points} 點。",
            "label": "你同意的內容",
            "price": "{points} 點 · 每次 {price}",
            "renew": "從訂閱使用的付款方式扣款，每個自然月（UTC）最多 {cap}，直到你關閉。每次加購後，Stripe 會把收據寄到這個信箱。",
            "cancel": "可隨時在 DeskMemory 裡關閉：設定 → 訂閱 → 自動加購點數。取消續訂或訂閱結束時也會自動關閉。加購的點數不會過期。",
            "help": "有問題請寄信到 support@mydeskmemory.com。",
            "tagline": "DeskMemory · 你的第二大腦",
            "why": "你收到這封郵件，是因為你在 DeskMemory 開啟了自動加購點數。",
        },
        "yearly": {"subject": "提醒：自動加購點數仍在開啟", "title": "自動加購點數仍在開啟"},
        "off": {
            "subject": "自動加購點數已關閉",
            "title": "自動加購點數已關閉",
            "line": "加購 {points} 點（{price}）時付款沒有成功，所以自動加購已關閉。這次沒有扣款。",
            "label": "想重新開啟的話",
            "price": "先檢查訂閱使用的付款方式",
            "renew": "在 DeskMemory 裡開啟：設定 → 訂閱 → 管理訂閱。",
            "cancel": "然後在同一頁重新開啟自動加購點數。你的方案和已有點數不受影響。",
        },
    },
}


def render_reload(kind: str, points: int, price: str, below: int, cap: str, lang: str | None = None) -> tuple[str, str, str]:
    """kind: "on" (what was agreed), "yearly" (a reminder of that) or "off" (a payment didn't go through)."""
    values = {"points": f"{points:,}", "price": price, "below": f"{below:,}", "cap": cap}
    langs = [pick_lang(lang)] if lang else ["en", "zh-Hans"]
    return _letter([{k: v.format(**values) for k, v in {**RELOAD[code]["on"], **RELOAD[code][kind]}.items()} for code in langs])

