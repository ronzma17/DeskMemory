"""The emails DeskMemory sends (12-12): a 6-digit code for creating an account, resetting the
password, setting the app PIN, or confirming a delete. Each one goes out as plain text AND as
HTML in the site's look: cream paper, ink outline with a hard shadow, the pixel brain, the code
on a pink card. Written for email clients: tables and inline styles only (Outlook and Gmail
ignore <style> blocks, web fonts and box-shadow), so the "shadow" is a thicker right and bottom
border, and everything still reads fine if images are blocked.

render(kind, code, lang, minutes) -> (subject, text, html)
    kind: "signup" | "reset" | "pin" | "delete"
    lang: "en" | "zh-Hans" | "zh-Hant" (anything else: English)
"""
from __future__ import annotations

from html import escape

LOGO = "https://mydeskmemory.com/img/brain.png"
SITE = "https://mydeskmemory.com/"

INK, PAPER, PINK, BLUSH, ROSE, MUTED = "#1E1530", "#FBF7F4", "#F28AAA", "#FFE3EC", "#A8325E", "#6B6078"
FONT = "Inter,-apple-system,'Segoe UI',Roboto,'Microsoft YaHei','PingFang SC','Microsoft JhengHei',sans-serif"

T = {
    "en": {
        "subject": "{code} is your DeskMemory code",
        "signup": ("Welcome to DeskMemory", "Type this code in DeskMemory to create your account."),
        "reset": ("Reset your password", "Type this code in DeskMemory to set a new password."),
        "pin": ("Your app PIN code", "Type this code in DeskMemory to set or reset the app PIN on your computer."),
        "delete": ("Confirm deleting", "Type this code in DeskMemory to confirm deleting your memory or your "
                                       "account. This can't be undone."),
        "label": "Your code",
        "valid": "It works for {minutes} minutes, once.",
        "notyou": "Didn't ask for this? You can ignore this email. Nothing changes without the code.",
        "careful": "If this wasn't you, someone may be using your computer. Don't share this code with anyone.",
        "tagline": "DeskMemory · your second brain",
        "why": "You got this email because this address was entered in DeskMemory.",
    },
    "zh-Hans": {
        "subject": "{code} 是你的 DeskMemory 验证码",
        "signup": ("欢迎使用 DeskMemory", "在 DeskMemory 里输入这个验证码，完成创建账号。"),
        "reset": ("重置密码", "在 DeskMemory 里输入这个验证码，设置新密码。"),
        "pin": ("App 锁 PIN 验证码", "在 DeskMemory 里输入这个验证码，设置或重置这台电脑上的 App 锁 PIN。"),
        "delete": ("确认删除", "在 DeskMemory 里输入这个验证码，确认删除你的记忆或账号。删除后无法恢复。"),
        "label": "你的验证码",
        "valid": "{minutes} 分钟内有效，只能用一次。",
        "notyou": "不是你本人申请的？忽略这封邮件即可，没有验证码什么都不会改变。",
        "careful": "如果不是你本人操作，可能有人正在用你的电脑。请不要把验证码告诉任何人。",
        "tagline": "DeskMemory · 你的第二大脑",
        "why": "你收到这封邮件，是因为有人在 DeskMemory 里填写了这个邮箱。",
    },
    "zh-Hant": {
        "subject": "{code} 是你的 DeskMemory 驗證碼",
        "signup": ("歡迎使用 DeskMemory", "在 DeskMemory 裡輸入這個驗證碼，完成建立帳號。"),
        "reset": ("重設密碼", "在 DeskMemory 裡輸入這個驗證碼，設定新密碼。"),
        "pin": ("App 鎖 PIN 驗證碼", "在 DeskMemory 裡輸入這個驗證碼，設定或重設這台電腦上的 App 鎖 PIN。"),
        "delete": ("確認刪除", "在 DeskMemory 裡輸入這個驗證碼，確認刪除你的記憶或帳號。刪除後無法復原。"),
        "label": "你的驗證碼",
        "valid": "{minutes} 分鐘內有效，只能用一次。",
        "notyou": "不是你本人申請的？忽略這封郵件即可，沒有驗證碼什麼都不會改變。",
        "careful": "如果不是你本人操作，可能有人正在用你的電腦。請不要把驗證碼告訴任何人。",
        "tagline": "DeskMemory · 你的第二大腦",
        "why": "你收到這封郵件，是因為有人在 DeskMemory 裡填寫了這個信箱。",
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


def render(kind: str, code: str, lang: str | None = "en", minutes: int = 10) -> tuple[str, str, str]:
    t = T[pick_lang(lang)]
    title, line = t[kind]
    valid = t["valid"].format(minutes=minutes)
    warn = t["careful"] if kind in ("pin", "delete") else t["notyou"]
    subject = t["subject"].format(code=code)
    text = f"{title}\n\n{line}\n\n{t['label']}: {code}\n{valid}\n\n{warn}\n\n— {t['tagline']}\n{SITE}"
    return subject, text, _html(t, title, line, code, valid, warn, alert=kind in ("pin", "delete"))


def _html(t: dict, title: str, line: str, code: str, valid: str, warn: str, alert: bool) -> str:
    e = escape
    digits = "".join(
        f'<td style="padding:0 2px"><div style="width:34px;height:50px;line-height:50px;background:#ffffff;'
        f'border:2px solid {INK};border-radius:8px;font:700 26px/50px Menlo,Consolas,monospace;color:{INK};'
        f'text-align:center">{e(d)}</div></td>' for d in code)
    note_bg, note_fg = (BLUSH, ROSE) if alert else (PAPER, MUTED)
    return f"""<!DOCTYPE html>
<html lang="{'zh' if t is not T['en'] else 'en'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light">
<title>{e(title)}</title></head>
<body style="margin:0;padding:0;background:{PAPER}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0">{e(code)} · {e(line)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER}">
<tr><td align="center" style="padding:32px 14px">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px">
    <tr><td style="padding:0 4px 16px">
      <table role="presentation" cellpadding="0" cellspacing="0"><tr>
        <td style="vertical-align:middle"><img src="{LOGO}" width="38" height="38" alt="" style="display:block;image-rendering:pixelated"></td>
        <td style="vertical-align:middle;padding-left:9px;font:800 20px {FONT};color:{INK};letter-spacing:-.3px">DeskMemory</td>
      </tr></table>
    </td></tr>
    <tr><td style="background:#ffffff;border:2px solid {INK};border-right-width:6px;border-bottom-width:6px;border-radius:14px;padding:28px 20px 22px">
      <h1 style="margin:0 0 10px;font:800 24px/1.3 {FONT};color:{INK}">{e(title)}</h1>
      <p style="margin:0 0 22px;font:400 16px/1.6 {FONT};color:{INK}">{e(line)}</p>
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center"
        style="background:{BLUSH};border:2px solid {INK};border-radius:12px;padding:16px 8px 14px">
        <div style="font:700 13px {FONT};color:{ROSE};letter-spacing:.5px;margin-bottom:10px">{e(t['label'])}</div>
        <table role="presentation" cellpadding="0" cellspacing="0"><tr>{digits}</tr></table>
        <div style="font:600 13px {FONT};color:{MUTED};margin-top:11px">{e(valid)}</div>
      </td></tr></table>
      <p style="margin:20px 0 0;padding:11px 14px;background:{note_bg};border-radius:9px;font:{'600' if alert else '400'} 14px/1.55 {FONT};color:{note_fg}">{e(warn)}</p>
    </td></tr>
    <tr><td align="center" style="padding:20px 10px 0;font:600 13px {FONT};color:{INK}">
      <a href="{SITE}" style="color:{INK};text-decoration:none">{e(t['tagline'])}</a></td></tr>
    <tr><td align="center" style="padding:6px 10px 0;font:400 12px/1.5 {FONT};color:{MUTED}">{e(t['why'])}</td></tr>
  </table>
</td></tr></table>
</body></html>"""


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
RENEW_PRICE = {("pro", "month"): "$16.99", ("max", "month"): "$100",
               ("pro", "year"): "$179.88", ("max", "year"): "$1,068"}


def render_subscribed(plan: str, cycle: str, lang: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html). No language known: English, then Simplified Chinese below it."""
    name = "Max" if plan == "max" else "Pro"
    cycle = "year" if cycle == "year" else "month"
    price = RENEW_PRICE[("max" if plan == "max" else "pro", cycle)]
    langs = [pick_lang(lang)] if lang else ["en", "zh-Hans"]
    parts = []
    for code in langs:
        t = SUB[code]
        unit = t["unit"][cycle]
        parts.append({k: (v.format(plan=name, price=price, unit=unit) if isinstance(v, str) else v) for k, v in t.items()})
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
    name = "Max" if plan == "max" else "Pro"
    price = RENEW_PRICE[("max" if plan == "max" else "pro", "year")]
    langs = [pick_lang(lang)] if lang else ["en", "zh-Hans"]
    parts = [{k: v.format(plan=name, price=price, date=_date(renews_at, code)) for k, v in RENEW[code].items()}
             for code in langs]
    first = parts[0]
    subject = first["subject"] + (" · " + parts[1]["subject"] if len(parts) > 1 else "")
    text = "\n\n----\n\n".join(
        f"{p['title']}\n\n{p['line']}\n\n{p['label']}\n{p['price']}\n{p['renew']}\n{p['cancel']}\n\n{p['help']}"
        for p in parts) + f"\n\n— {first['tagline']}\n{SITE}"
    return subject, text, _sub_html(parts)

