"""Who is waiting for whom: the end of each email or chat that was on the screen (12-21).

"Found on screen" (to-dos) used to search the day's text for thirteen fixed phrases ("I'll send",
"我会"...). That never noticed an email nobody answered, and did notice trash talk in a game. This
looks only at programs and sites made for writing to people, and reads the screen the way a person
does: which pane holds the messages, who is on which side of it, and who spoke last.

It runs right after text recognition, because only then are the positions of the words known. All of
it happens on this computer. What stays is the last few messages of a conversation, in the same
encrypted database: deleted together with the screenshot it came from (a trigger, so no way of
deleting can forget it) and after KEEP_DAYS in any case.

    source()   is this window for writing to people at all?
    read()     one screenshot -> {who, subject, the last messages with their side}
    waiting()  a week of those -> the few conversations where something is still open
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter, OrderedDict
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from functools import lru_cache

from PIL import Image, ImageChops

from .redact import redact
from .sensitive import is_private
from .textnorm import normalize

KEEP_DAYS = 21
MESSAGES = 8           # per screenshot
MESSAGE_CHARS = 220
MAIL_CHARS = 700
ME, THEM, UNKNOWN = ">", "<", ""
PICTURE = "[...]"      # something without text

# ---- where people write to each other -----------------------------------------------------------
_MAIL_APPS = {"outlook", "olk", "hxoutlook", "hxmail", "microsoft outlook", "thunderbird", "foxmail", "mailmaster",
              "网易邮箱大师", "mailspring", "mailclient", "em client", "postbox", "mail", "spark", "spark desktop",
              "airmail", "canary mail", "superhuman"}
_CHAT_APPS = {"wechat": "wechat", "weixin": "wechat", "微信": "wechat", "wxwork": "wecom", "企业微信": "wecom",
              "wecom": "wecom", "dingtalk": "dingtalk", "钉钉": "dingtalk", "feishu": "feishu", "飞书": "feishu",
              "lark": "feishu", "ms-teams": "teams", "msteams": "teams", "teams": "teams", "microsoft teams": "teams",
              "slack": "slack", "whatsapp": "whatsapp", "whatsapp.root": "whatsapp", "whatsappdesktop": "whatsapp",
              "\u200ewhatsapp": "whatsapp", "telegram": "telegram", "line": "line", "messenger": "messenger",
              "signal": "signal", "skype": "skype", "qq": "qq", "qqnt": "qq", "tim": "qq", "zalo": "zalo",
              "viber": "viber", "kakaotalk": "kakaotalk", "messages": "messages", "信息": "messages", "訊息": "messages",
              "discord": "discord"}
# An AI assistant hands out things to do in every answer and ends with an offer to help. Nobody waits
# for you there: neither on its own page nor where it is a contact among people (元宝, Meta AI, AI助理).
_AI = (r"chat ?gpt|openai|claude|gemini|copilot|grok|perplexity|deep ?seek|qwen|doubao|yuanbao|codex|"
       r"豆包|(?:腾讯|騰訊)?(?:元[宝寶]|[兀丿]G?[宝寶玉])|通[义義]千[问問]|文心一言|文小言|智[谱譜]清言|[讯訊][飞飛]星火")
# "兀玉", "丿玉": what Windows makes of 元宝, which loses its thin strokes on top.
_ASSISTANT = re.compile(
    rf"(?:(?:google|microsoft|microsoft 365|m365|github|openai) )?(?:{_AI})(?: ?(?:ai|app|bot|code|beta|plus|pro|assistant|助手|[\d.]+|\((?:ai|app|bot)\)))*|"
    r"(?:meta|my|line|notion|slack|zoom|wps|ding|snapchat|钉钉|釘釘|飞书|飛書|微信|百度) ?a[il1|](?: \S{1,2}| with llama.*)?|"       # and a badge
    r"a ?(?:小?(?:助手|助理|伙伴|夥伴)|机器人|機器人|客服)|.{0,12}?(?:a[il1|丨]|人工智能|智能|智慧) ?(?:小?(?:助手|助理|伙伴|夥伴|[秘祕][书書]|管家)|机器人|機器人|客服|assistant|companion|agent|chat ?bot|bot)(?: \S{1,2})?", re.I)
# Pages of assistants, by the last words of the title ("Email for Outlook - Claude") ...
_AI_PAGE = re.compile(rf"(?:(?:google|microsoft) )?(?:{_AI}|kimi|poe|meta ai|mistral ai|le chat|ai studio|notebooklm|open webui)\b.{{0,30}}", re.I)
# ... by the address over the page, and by the note under it. ChatGPT's title is only what you talk about.
_AI_ADDRESS = re.compile(
    r"\b(?:chatgpt\.com|chat\.openai\.com|claude\.ai|(?:gemini|aistudio|notebooklm)\.google\.com|copilot\.(?:microsoft\.com|cloud\.microsoft)|m365\.cloud\.microsoft|"
    r"chat\.deepseek\.com|kimi\.(?:com|moonshot\.cn)|doubao\.com|yuanbao\.tencent\.com|(?:tongyi|qianwen)\.(?:com|aliyun\.com)|chat\.qwen\.ai|yiyan\.baidu\.com|chatglm\.cn|chat\.z\.ai|"
    r"grok\.com|perplexity\.ai|poe\.com|meta\.ai|chat\.mistral\.ai)", re.I)
_TALK_ADDRESS = re.compile(r"\bmail\.|outlook\.(?:live|office|cloud)|\b(?:chat|messages)\.google\.com|whatsapp\.com|telegram\.org|messenger\.com|facebook\.com|instagram\.com|linkedin\.com|slack\.com|teams\.", re.I)
AI_NOTE = re.compile(
    r"\b(?:chat ?gpt|claude|gemini|copilot|grok|deepseek|a[il]|assistants?)\b.{0,24}\b(?:can|may) (?:make mistakes|be (?:wrong|incorrect|inaccurate))|"
    r"\ba[il][- ]generated(?: content| messages?)?(?: may be|, for reference)|messages are generated by a[il]\b|"
    r"(?:chat ?gpt|claude|gemini|copilot|a[il]|回答|内容|內容).{0,8}(?:可能|未必).{0,6}(?:出错|出錯|犯错|犯錯|有误|有誤|不准确|不準確|不正确|不正確|正确无误)|"
    r"[内內]容由.{0,8}(?:a[il]|人工智能|人工智慧).{0,4}(?:生成|产生|產生)", re.I)
# The small line under its answers in a chat program (in China the law asks for it), whatever its name.
_AI_LABEL = re.compile(r"(?:以上|本)?(?:内容|回答|回复|消息)?(?:由|为|是)?.{0,6}(?:a[il1|丨]|人工智能)(?:大模型)?(?:自动)?(?:生成|回复)(?:\W*(?:仅供参考|请.{0,10}|可能.{0,12}))?\W*|"
                       r"(?:these |this )?(?:messages?|responses?|content) (?:is |are )?(?:a[il1|][- ]generated|generated by a[il1|])\b.{0,60}", re.I)
_TAG = re.compile(r"\s(?:APP|BOT)$")
_BROWSERS = {"chrome", "google chrome", "msedge", "microsoft edge", "firefox", "safari", "brave", "brave browser",
             "arc", "opera", "vivaldi", "chromium", "360chrome", "360se", "qqbrowser", "sogouexplorer"}
_BROWSER_TAIL = re.compile(r"\s+[-–—]\s+(?:Google Chrome|Microsoft\W{0,3}Edge|Mozilla Firefox|"
                           r"Firefox|Brave|Opera|Vivaldi|Arc|Safari|Chromium|360\S*|QQ浏览器)\s*$", re.I)
_MORE_TABS = re.compile(r"\s+(?:and \d+ more pages?|和其他\s*\d+\s*个页面|和另外\s*\d+\s*个页面)", re.I)
_UNREAD = r"^(?:\(\d+\+?\)\s*)?"
_WEB = (
    ("mail", "gmail", re.compile(r"(?:^|\s[-–]\s)Gmail$|\S+@\S+\.\S+\s+[-–]\s+.{0,60}(?:Mail|邮件|郵件|邮箱)$", re.I)),
    ("mail", "outlook", re.compile(r"(?:^|\s[-–]\s)(?:Microsoft )?Outlook$", re.I)),
    # The name of the service as a part of its own: "怎么设置企业邮箱" is a question about it.
    ("mail", "webmail", re.compile(r"(?:^|[-–—|_]\s*)(?:(?:QQ|腾讯企业|企业微信|企业|网易(?:企业|免费|163|126)?|163|126|139|189|新浪(?:企业)?|搜狐(?:闪电)?|阿里云?(?:企业)?)邮箱|腾讯企业邮|(?:1(?:63|26))?网易免费邮)"
                                   r"[\d.版 ]*(?:$|[-–—|_(（])|"
                                   r"(?:Yahoo Mail|Yahoo 邮箱|Proton Mail|Zoho Mail|iCloud (?:Mail|邮件)|Fastmail|AOL Mail|Roundcube Webmail)$", re.I)),
    ("chat", "whatsapp", re.compile(_UNREAD + r"WhatsApp(?: Business| Web)?$", re.I)),
    ("chat", "messenger", re.compile(_UNREAD + r"Messenger(?: \| .*)?$|\| Messenger$", re.I)),
    ("chat", "telegram", re.compile(_UNREAD + r"Telegram(?: Web)?.{0,4}$", re.I)),
    ("chat", "slack", re.compile(r"\s[-–]\sSlack$", re.I)),
    ("chat", "teams", re.compile(r"\| Microsoft Teams$", re.I)),
    ("chat", "linkedin", re.compile(r"(?:Messaging|Messages|消息|訊息|私信).{0,20}LinkedIn$", re.I)),
    ("chat", "gchat", re.compile(r"(?:^|\s[-–]\s)(?:Google )?Chat$", re.I)),
    ("chat", "messages", re.compile(r"^(?:Google )?Messages(?: for web)?$", re.I)),
    ("chat", "instagram", re.compile(_UNREAD + r"Instagram • (?:Messages|Direct|Chats|消息|訊息|私信)", re.I)),
)
# Pages of these programs that are not a conversation.
_NOT_TALK = re.compile(r"^(?:calendar|activity|calls?|files|meeting|meet|日历|日曆|活动|活動|通话|通話|文件|会议|會議|settings|设置|設定|"
                       r"朋友圈|视频号|小程序|公众号|搜一搜|看一看|moments|channels|mini programs?)\b", re.I)


# A mail page of that name, and not a mail with such a subject ("Meeting on Friday?", "文件已收到").
_OWN_PAGE = re.compile(r"(?:calendar|people|contacts|to do|tasks|files|日历|日曆|联系人|聯絡人|通讯录|通訊錄|文件|任务|任務)\s*(?:$|[-–—|])", re.I)


def _web(title: str):
    """(kind, program, page title without the browser's own words) for a mail or chat page."""
    page = _BROWSER_TAIL.sub("", _MORE_TABS.sub("", title or "")).strip()
    # Edge puts the name of the browser profile in between: "... - Gmail - Personal - Microsoft Edge".
    for page in (page, re.sub(r"\s+[-–—]\s+[^-–—]{1,40}$", "", page)):
        if _AI_PAGE.fullmatch(re.split(r"\s+[-–—|]\s+", page)[-1]):
            return "", "", page                        # "Email for Outlook - Claude"
        for kind, family, pattern in _WEB:
            if pattern.search(page) and not (_OWN_PAGE if kind == "mail" else _NOT_TALK).match(page):
                return kind, family, page
    return "", "", page


def _page(title: str) -> str:
    return _web(title)[2] if _web(title)[0] else _BROWSER_TAIL.sub("", _MORE_TABS.sub("", title or "")).strip()


def _program(app: str) -> str:
    return re.sub(r"\.(?:exe|app)$", "", (app or "").strip(), flags=re.I).lower()


def source(app: str, title: str) -> tuple[str, str]:
    """("mail" or "chat", which program), or ("", "") for everything else: games, videos, feeds,
    novels, AI chats, code, terminals. Their text never becomes a to-do."""
    if is_private(app, title):
        return "", ""
    name = _program(app)
    title = (title or "").strip()
    if name in _MAIL_APPS:
        return "mail", "outlook" if name in ("olk", "hxoutlook", "hxmail", "microsoft outlook") else name
    if name in _CHAT_APPS:
        family = _CHAT_APPS[name]
        # Discord servers are rooms full of strangers and games. Only a direct message has "@name".
        if (family == "discord" and not title.startswith("@")) or _NOT_TALK.match(title):
            return "", ""
        return "chat", family
    return _web(title)[:2] if name in _BROWSERS else ("", "")


def assistant(name: str) -> bool:
    """An AI you can write with, by its name? "Claude Martin" is a person, "AI 项目组" is a room."""
    return bool(_ASSISTANT.fullmatch(re.sub(r"[^\w\s()|.]+", " ", name or "").strip()))


def _robot(name: str) -> bool:
    """A program that writes in a chat: an assistant, a bot, a service."""
    return bool(_NOT_PEOPLE.search(name) or _TAG.search(name)) or assistant(name)


def _ai_page(title: str, lines, box) -> bool:
    """Is it an assistant after all? A chat with ChatGPT about Outlook can have the title "Outlook"."""
    page = _page(title)
    if re.search(r"\s[-–|]\s|@", page) and not re.search(r"\bchat$", page, re.I):
        return False                                   # "Mail - Sam Lee - Outlook": surely the program itself
    left, top, right, bottom = box
    over, under = [], []
    for line in lines:
        at = [(str(t), y + h / 2) for t, (x, y, w, h) in line if left <= x + w / 2 < right]
        over += [t for t, y in at if top <= y < top + .14 * (bottom - top)]
        under.append(normalize(" ".join(t for t, y in at if bottom - .07 * (bottom - top) < y < bottom)))
    over = " ".join(over)
    return bool(_AI_ADDRESS.search(over) and not _TALK_ADDRESS.search(over)) or any(AI_NOTE.search(x) for x in under)


# Senders that are programs, not people.
_NOT_PEOPLE = re.compile(
    r"no[-_. ]?reply|do[-_. ]?not[-_. ]?reply|notif(?:y|ications?)\b|mailer|postmaster|newsletter|\bnews@|marketing|promo|"
    r"\boffers?@|\balerts?\b|\bupdates?@|automat(?:ed|ic)|slackbot|\bbot\b|workflows?\b|power automate|"
    r"服务通知|服務通知|服务号|订阅号|訂閱號|公众号|公眾號|微信支付|微信团队|微信運動|微信运动|文件传输助手|檔案傳輸|file transfer|"
    r"^saved messages$|note to self|"
    r"腾讯新闻|騰訊新聞|系统消息|系統訊息|机器人|機器人|小助手|通知$|"
    r"note ?taker|otter\.ai|fireflies|read\.ai|飞书妙记|飛書妙記|腾讯会议|騰訊會議", re.I)
_AUTOMATED = re.compile(
    r"unsubscribe|manage (?:your )?(?:e-?mail )?preferences|view (?:this (?:e-?mail|message) )?in (?:your |a )?browser|"
    r"(?:this is an?|an) auto(?:mated|matically)|automatically generated|auto-?generated|do not reply|don['’]t reply|"
    r"you(?:['’]re| are) receiving this|all rights reserved|退订|取消订阅|取消訂閱|请勿(?:直接)?回复|請勿(?:直接)?回覆|"
    r"系统(?:自动)?(?:发送|邮件)|系統(?:自動)?(?:發送|郵件)|自动发送|自動發送|验证码|驗證碼|verification code|one[- ]time (?:pass)?code|"
    r"took notes (?:in|for|of) (?:your|the|this) (?:meeting|call)|a[il][- ]generated content may be|"
    r"(?:summary|recap|notes|e-?mail) (?:was|were|is|are) (?:automatically )?generated (?:by|with|using) (?:\w+ )?a[il]\b|(?:邮件|郵件|纪要|紀要|摘要|总结|總結)由.{0,8}(?:a[il]|智能).{0,6}(?:生成|產生)", re.I)
_AD = re.compile(
    r"\d+\s*% off|\bsale\b|\bdeals?\b|\bcoupon|promo(?:tion)?s?\b|discount|free shipping|shop now|buy now|limited[- ]time|last chance|\bsave \$|webinar|"
    r"special offer|\d\s*折|优惠|優惠|促销|促銷|特价|特價|立减|立減|限时|限時|抢购|搶購|领券|領券|包邮|包郵", re.I)
_COMPANY = re.compile(
    r"\b(?:inc|llc|ltd|corp|team|support|services?|rewards|bank|store|shop|care|billing|accounts?|security|sales|info|hello|contact|admin|club|airlines?|hotels?)\b|"
    r"公司|客服|银行|銀行|商城|官方|中心", re.I)
_DUE = re.compile(
    r"\bdue\b|deadline|expir(?:es?|ing|ation)|overdue|past due|late (?:fee|penalt)|pay(?:ment)? by|renew(?:al)? by|no later than|"
    r"respond by|before (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d)|截止|到期|逾期|最晚|最迟|最遲|之前(?:缴|繳|完成|提交|支付)|滞纳金|滯納金", re.I)
_DATE = re.compile(
    r"\b\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?\b|\b\d{4}[/.-]\d{1,2}[/.-]\d{1,2}\b|\d{1,2}\s*月\s*\d{1,2}|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? \d{1,2}\b|\b\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.I)

# What the end of a conversation sounds like. Deliberately broad: these only choose what is worth a
# closer look, and only among real conversations. The AI decides.
_START = r"(?:^|[.!?,;:。，！？；：、]\s*|\b(?:and|then|please|kindly|so|also|just)\s+)"
_ASK = re.compile(
    # questions
    r"[?？]|吗|嗎|多少|几[个点号票箱天时位件]|幾[個點號票箱天時位件]|什么|什麼|啥|哪|谁|誰|怎么|怎麼|咋|为何|為何|如何|呢(?=\W|$)|[^没沒]没(?:有)?(?=\W|$)|[^沒没]沒(?:有)?(?=\W|$)|"
    r"(.)不\1|可不可以|有没有|有沒有|是否|(?:你|您|要|选|選).{0,10}还是|(?:你|您|要|選).{0,10}還是|意见|意見|"
    r"\b(?:what|which|who|whom|whose|where|when|why|how)(?:['’]s|\s+(?:is|are|was|were|do|does|did|can|could|should|will|would|many|much|long|far|soon|often|about|time|day|one|date|gate|size))\b|\bwhich \w+ (?:is|are|do|does|did|should|can|will|would)\b|"
    + _START + r"(?:can|could|would|will|do|does|did|are|is|am|was|were|have|has|should|shall|may)\s+(?:you|u|we|i|he|she|it|they|the|this|that|there|your|my|our|someone|anyone|anybody|somebody|any|all|these|those|\d+)\b|"
    # requests
    r"麻烦|麻煩|劳驾|勞駕|帮|幫|请|請|催|记得|記得|别忘|別忘|务必|務必|尽快|盡快|抓紧|抓緊|一下(?=\W|$|吧|呗|哈|啊|呀|有|再|第|这|那|你)|(?:给|給|发|發|传|傳|告诉|告訴|通知|联系|聯繫|找|拉|教|回|借|寄|带|帶)(?:给|給)?我|"
    r"(?:跟|和|同)我(?:说|說|讲|講|确认|確認)|(?:说|說|回|吱)(?:一)?[声聲个個](?!人)|(?:等|差|缺|要|靠|看|问|問)(?:你|您)|还(?:差|缺)|還(?:差|缺)|[给給发發填写寫弄搞报報]错|[給发發填写寫弄搞报報]錯|带上|帶上|"
    r"(?:你|您)(?:们|們)?(?:那边|那邊|再|先|来|來|去|帮|把|看|定|决定|決定|安排|处理|處理|确认|確認|回|发|發|改|查|问|問|联系|聯繫|通知|准备|準備|选|選|填|签|簽|报|報|给|給|写|寫|算|核对|核對|要|得|需要|方便|有空|今天|明天|下午|上午)|"
    r"有空|方便的?(?:话|話)|寄回|选一|選一|盖章|蓋章|(?:重新|再)(?:发|發|寄|做|填|改|报|報|开|開)|(?:之前|以前|前)(?:要|得|把|给|給|交|发|發|完成|回|定|搞定|提交|必须|必須)|今天(?:要|得|把|做完|给|給|截止|之内|之內)|截止|答复|答覆|"
    r"\bplease\b|\bpls\b|\bplz\b|\bkindly\b|let me know|\blmk\b|(?:send|give|tell|call|text|email|forward|show|remind) (?:me|us)\b|get back to (?:me|us)|\basap\b|\brsvp\b|remind(?:er|ing)\b|don['’]?t forget|"
    r"(?:would|do) you mind|if you (?:could|can|have|get)|up to you|your (?:turn|signature|input|feedback|approval|thoughts|opinion|side|part|end)\b|"
    r"\bneed(?:s|ed)?\b|\bmissing\b|waiting (?:for|on)|wants? (?:an?|the|to know|your)\b|any (?:update|news|thoughts|luck|chance|word|idea)s?\b|following up|checking in|circling back|just a bump|"
    r"\b(?:by|before) (?:today|tomorrow|tonight|noon|eod|end of|mon|tue|wed|thu|fri|sat|sun|\d)|"
    + _START + r"(?:(?:re)?send|call|email|text|check|confirm|fix|update|review|approve|sign|pay|book|bring|ask|tell|forward|share|reply|respond|pick|choose|fill|complete|submit|upload|print|scan|add|remove|"
    r"change|move|join|(?:re)?schedule|mark|advise|make sure|let (?!me|us|him|her|it)|take a look|have a look|remember|order|return|cancel|verify|provide|include|hold|get (?:it|me|us|the|your))\b(?! (?:sent|sounds|is|was|received|cleared|passed)\b)", re.I)
_PROMISE = re.compile(
    r"我(?:会|會|来|來|去|明天|今晚|今天|晚上|晚点|晚點|等下|等会|等會|待会|待會|一会|一會|稍后|稍後|回头|回頭|马上|馬上|尽快|盡快|通知|下午|上午|周[一二三四五六日末]|星期[一二三四五六日]|"
    r"下周|下週|这边|這邊|再|先|就|现在|現在|问|問|查|看|确认|確認|让|讓|约|約|催|核对|核對|改完|弄完|做完|到时|到時|帮你|幫你|给你|給你|联系|聯繫|安排|处理|處理|跟进|跟進|负责|負責|想办法|想辦法)|"
    r"等我|(?:包在|交给|交給)我|放心|我把.{1,20}(?:一遍|一下|发|發|给|給|传|傳|弄|改)|没问题.{0,6}(?:给|發|发)|"
    r"(?:明天|明早|今晚|晚点|晚點|晚些|稍后|稍後|回头|回頭|待会|待會|一会|一會|等下|下午|上午|中午|晚上|下班|月底|月初|到家|回公司|(?:签|簽|写|寫|吃|忙|开|開|办|辦)完|周[一二三四五六日末]|星期[一二三四五六日]|下周|下週|马上|馬上|[点點日号號]前)儿?.{0,14}"
    r"(?:给|給|发|發|传|傳|带|帶|回(?:你|您|复|覆|电|電)|告诉|告訴|跟你说|跟你說|弄|确认|確認|搞|处理|處理|转|轉|打(?:给|給|电话|電話)|办|辦|赶|趕|寄|送|交|改)|"
    r"\b(?:i|we)(?:['’]?ll| will| shall| can (?!['’]?t)(?:bring|send|do|get|check|ask|call|take|look|have|make|fix|help|pick|drop|share)| am going to|['’]m (?:going to|gonna)|['’]re going to| promise| need to (?:check|double|ask|confirm|look))\b|"
    r"\blet me (?!know)\w+|\bwill (?!you\b|it\b|he\b|she\b|they\b|the\b)\w+|\bgoing to (?:call|send|check|ask|do|get|look|email|pay|book|order|fix)|get back to you|follow up|working on (?:it|that|this)|"
    r"\bon it\b|on my (?:list|way)|give me (?:a|an|\d|until|till|some)|\bsending (?:it|you|the|that|over|now)\b(?! was)", re.I)
# Something still ahead, said by the user: a promise in words of its own ("后天出报告", "we can ship it Thursday").
_AHEAD = re.compile(
    r"明天|后天|後天|今晚|今天|晚上|晚点|晚點|下班|周[一二三四五六日末]|星期[一二三四五六日]|这周|這週|下周|下週|月底|月初|下个?月|下個?月|下次|这两天|這兩天|抽空|忙完|回头|回頭|到时|到時|之内|之內|小时|小時|分钟|分鐘|商量|"
    r"\b(?:tomorrow|tonight|later|soon|gonna|next (?:week|month|time)|this (?:week|weekend|afternoon|evening)|(?:mon|tues|wednes|thurs|fri|satur|sun)day|end of (?:the )?(?:day|week|month)|after (?:work|lunch|school|the)|"
    r"(?:in|at|by) \d+|(?:i|we) can(?!['’]?t|not)|(?:i|we) owe|expect|going to)\b", re.I)
_PAST = re.compile(r"(?:了|过了|過了)\W*$|昨天|昨晚|上周|上週|已经|已經|刚|剛|\b(?:yesterday|last (?:night|week|month|year)|already|ago|was|were|went|had|did|got)\b", re.I)
# "It's done": after this a promise is kept.
_DONE = re.compile(
    r"(?:已经?|刚刚?|都|全)(?:发|發|传|傳|寄|付|转|轉|处理|處理|完成|确认|確認|更新|改|订|訂|约|約|搞|弄|交|给|給)|"
    r"(?:发|發|传|傳|寄|付|转|轉|改|弄|搞|订|訂|约|約|交|填|签|簽|做)(?:过去|過去|给你|給你|你|好|定|完)*了(?!吗|嗎|没|沒)|搞定(?:了|啦)|^\W*搞定\W*$|见附件|見附件|"
    r"\bdone\b|(?:^|\bi\s|\bi['’]ve\s|\bwe\s|\bjust\s|\balready\s|\bresent\s*)(?:just\s)?(?:re)?sent\b(?! from)|here (?:it is|you go|they are|is the|are the)|see attached|(?:is|are|have) attached|\bfinished\b|\bfixed\b|\buploaded\b|just (?:sent|shared|paid)", re.I)
# "Yes, I'll do that" in one word. Not "thanks" and not "no".
_AGREED = re.compile(r"(?:好(?:的|嘞|滴|啊|呀)?|收到|行|可以|没问题|沒問題|嗯+|了解|明白|知道了|ok(?:ay)?|sure|yes|yep|yeah|got it|no problem|np|will do|noted|sounds good|[\W_])+", re.I)
_CLOSING = re.compile(
    r"(?:好(?:的|嘞|滴|啊|呀|吧|哒|呢)?|收到|谢谢(?:你|您|啦|了)?|謝謝(?:你|您)?|多谢|多謝|感谢|感謝|辛苦(?:了|啦)?|没事|沒事|没关系|沒關係|不用(?:了|谢)?|不客气|不客氣|行(?:吧|呗|啊)?|可以(?:的|啊)?|"
    r"嗯+|哦+|噢+|哈+|嘿+|嘻+|对|對|是的?|没问题|沒問題|了解|明白|知道了|晚安|拜拜|再见|再見|早|早上好|下午好|晚上好|大家好|你好|您好|恭喜|"
    r"早点(?:休息|睡|回家)|早點(?:休息|睡|回家)|好好休息|注意(?:安全|身体|身體)|路上小心|一路平安|加油|明天见|明天見|下次见|下次見|(?:周末|假期|生日|新年|节日|節日|圣诞|聖誕|中秋)(?:愉快|快乐|快樂)|"
    r"(?:have a |enjoy (?:the |your )?)?(?:good|great|nice|safe|happy|merry) (?:day|one|week(?:end)?|trip|flight|time|holidays?|birthday|new year|christmas|luck|night|evening|job|game)|take care|get some rest|congrat(?:s|ulations)|enjoy|"
    r"ok(?:ay)?|k+|thanks?|thank you|thx|ty|so much|very much|you|too|np|no problem|got it|sounds good|great|perfect|cool|nice|sure|yes|yep|yeah|no|nope|"
    r"lol|(?:ha)+h?|bye|good (?:night|morning|afternoon)|morning|hi|hey|hello|see you(?: tomorrow| then| there)?|will do|noted|agreed|exactly|awesome|"
    r"\[[^\]]{1,12}\]|[\W\d_])+", re.I)


_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_WEEKDAY = {**{d: i for i, d in enumerate("mon tue wed thu fri sat sun".split())}, **{d: i for i, d in enumerate("一二三四五六日")}, "天": 6}
_AGO = re.compile(r"(\d+)\s*(?:(days?)|(weeks?)|(months?)|(years?)) ago|(\d+)\s*(?:(天)|(周|星期)|(个月)|(年))前", re.I)
_MD = re.compile(r"\b(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?|(\d{1,2}) (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?)(?:,? (\d{4}))?\b", re.I)


def days_old(text: str, now: float | None = None) -> int:
    """How many days ago the date written in this text was; 0 when there is none or it is today.
    An old email opened to look something up is not news."""
    today = datetime.fromtimestamp(now or time.time()).date()
    text = text or ""

    def back(year, month, day):
        try:
            if year:
                return (today - date(int(year), int(month), int(day))).days
            d = date(today.year, int(month), int(day))
            return (today - (d if d <= today else date(today.year - 1, int(month), int(day)))).days
        except ValueError:
            return -1
    if m := _AGO.search(text):
        n = int(m[1] or m[6])
        return min(9999, n * (1 if m[2] or m[7] else 7 if m[3] or m[8] else 30 if m[4] or m[9] else 365))
    found = []
    for m in re.finditer(r"(?<!\d)(20\d{2})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})", text):
        found.append(back(m[1], m[2], m[3]))
    if not found:
        for m in re.finditer(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})", text):
            found.append(back("", m[1], m[2]))
        for m in _MD.finditer(text):
            found.append(back(m[5], _MONTHS[(m[1] or m[4]).lower()], m[2] or m[3]))
        for m in re.finditer(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])|(?<!\d)(\d{1,2})(\d{2})(20\d{2})(?!\d)", text):
            m = [m[0], m[1] or m[4], m[2] or m[5], m[3] or m[6]]            # the slashes got lost: 12212026
            year = m[3] if len(m[3]) == 4 else "20" + m[3]
            both = [v for v in (back(year, m[1], m[2]), back(year, m[2], m[1])) if v >= 0]      # 12/3 or 3/12: the nearer one
            found += [min(both)] if both else []
    if found := [v for v in found if v >= 0]:
        return min(found)
    if re.search(r"前天", text):
        return 2
    if re.search(r"昨天|昨日|\byesterday\b", text, re.I):
        return 1
    if m := re.search(r"(?:星期|周|週)([一二三四五六日天])|\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", text, re.I):
        return (today.weekday() - _WEEKDAY[(m[1] or m[2]).lower()]) % 7
    return 0


def _clock(text: str) -> int | None:
    """Minutes since midnight of the time written in this text."""
    m = re.search(r"(上午|下午|中午|早上|晚上|凌晨|傍晚)?\s*(?<!\d)(\d{1,2})[:：](\d{2})(?!\d)(?:\s*([ap])\.?\s?m\b)?", text, re.I)
    if not m or int(m[2]) > 23 or int(m[3]) > 59:
        return None
    hour, late = int(m[2]), (m[4] or "").lower() == "p" or m[1] in ("下午", "晚上", "傍晚")
    hour = hour + 12 if late and hour < 12 else 0 if hour == 12 and ((m[4] or "").lower() == "a" or m[1] == "凌晨") else hour
    return hour * 60 + int(m[3])


def _written(ts: float, talk: dict) -> float:
    """When the messages on a screen were written, as far as it says so."""
    if talk.get("t") is None:
        return ts - talk.get("o", 0) * 86400
    day = datetime.fromtimestamp(ts).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=talk.get("o", 0))
    return min(ts, (day + timedelta(minutes=talk["t"])).timestamp())


def closing(text: str) -> bool:
    """Only thanks, okay, a greeting or a sticker: nothing in it waits for an answer."""
    return bool(_CLOSING.fullmatch(text.strip()))


def _substance(text: str) -> bool:
    """Enough words to be about something."""
    return len(re.findall(r"[\u3400-\u9fff]|[^\W\d_]{2,}", text)) >= 4


def asks(text: str) -> float:
    """1: it asks for something. .5: a third of all requests has no such words ("家里没牛奶了", "we never
    got the signed copy"), so anything with substance may be one. 0: surely not."""
    return 1 if _ASK.search(text) else .5 if _substance(text) and not _DONE.search(text) else 0


def promises(text: str) -> float:
    """The same for "I will"."""
    if _DONE.search(text):
        return 0
    return 1 if _PROMISE.search(text) else .5 if _AHEAD.search(text) and not _PAST.search(text) else 0


# ---- reading one screenshot -----------------------------------------------------------------------
class _Text:
    """A run of words on one line, or a few such lines that belong together."""
    __slots__ = ("text", "x0", "y0", "x1", "y1", "h", "bg", "side")

    def __init__(self, text, x0, y0, x1, y1, h):
        self.text, self.x0, self.y0, self.x1, self.y1, self.h = text, x0, y0, x1, y1, h
        self.bg, self.side = None, UNKNOWN

    @property
    def yc(self):
        return (self.y0 + self.y1) / 2


_LETTERS = re.compile(r"[^\W_]")


def _middle(values, default=0):
    values = sorted(values)
    return values[len(values) // 2] if values else default


def _runs(lines, box) -> list[_Text]:
    """Recognized lines cut at wide gaps (two columns often come back as one line), inside box.
    Pictures and icons are often read as one or two big characters: those are left out."""
    left, top, right, bottom = box
    rows = []
    for line in lines:
        words = [(str(t).strip(), x, y, x + w, y + h) for t, (x, y, w, h) in line if str(t).strip()]
        words = [w for w in words if left <= (w[1] + w[3]) / 2 < right and top <= (w[2] + w[4]) / 2 < bottom]
        if words:
            rows.append(sorted(words, key=lambda w: w[1]))
    usual = _middle([w[4] - w[2] for row in rows for w in row if _LETTERS.search(w[0])])
    out = []
    for row in rows:
        size = _middle([w[4] - w[2] for w in row if _LETTERS.search(w[0])], usual)
        row = [w for w in row if len(w[0]) > 2 or w[4] - w[2] <= 1.8 * min(size, 1.6 * usual)]
        run: list = []
        for w in [*row, None]:
            tall = _middle([r[4] - r[2] for r in run if _LETTERS.search(r[0])], size)
            tall = tall if tall >= .4 * usual else usual                 # 一 on its own is a flat stroke
            if run and (w is None or w[1] - run[-1][3] > 1.8 * tall):
                text = normalize(" ".join(r[0] for r in run)).strip()
                if _LETTERS.search(text) or re.search(r"[?？!！]", text):
                    out.append(_Text(text, min(r[1] for r in run), min(r[2] for r in run), max(r[3] for r in run), max(r[4] for r in run), tall))
                run = []
            if w is not None:
                run.append(w)
    return out


def _edges(img: Image.Image, across: bool, share: float) -> list[int]:
    """Where a straight line runs across most of the picture: x of vertical ones, or (across) y of
    horizontal ones. Programs draw their panes with such lines, or with two flat colors that meet."""
    w, h = img.size
    if across:
        strip = img.resize((64, h), Image.Resampling.NEAREST)
        moved, length = ImageChops.offset(strip, 0, 1), h
    else:
        strip = img.resize((w, 64), Image.Resampling.NEAREST)
        moved, length = ImageChops.offset(strip, 1, 0), w
    r, g, b = ImageChops.difference(strip, moved).split()
    hit = ImageChops.lighter(ImageChops.lighter(r, g), b).point([0] * 4 + [255] * 252)
    score = hit.resize((1, h) if across else (w, 1), Image.Resampling.BOX).tobytes()
    out: list[int] = []
    for i in range(1, length):
        if score[i] >= share * 255 and (not out or i - out[-1] > 4):
            out.append(i)
    return out


def _pane(img: Image.Image, box) -> tuple[int, int, int, int]:
    """The widest column of the window: the messages. Lists and menus next to it are narrower."""
    left, top, right, bottom = box
    cuts = [0, *_edges(img.crop(box), False, .6), right - left]
    a, b = max(zip(cuts, cuts[1:]), key=lambda c: (c[1] - c[0], c[0]))
    return (left + a, top, left + b, bottom) if b - a >= .25 * (right - left) else box


def _color(img: Image.Image):
    """The most common color of a small area."""
    if img.width * img.height > 6000:
        img = img.resize((min(img.width, 120), min(img.height, 50)), Image.Resampling.NEAREST)
    found = img.getcolors(8192)
    return max(found)[1] if found else None


def _pieces(img: Image.Image, area, gap: float) -> list[tuple[int, int, int, int]]:
    """What stands in a bar, from left to right: pieces with room between them."""
    left, top, right, bottom = (int(v) for v in area)
    if right - left < 8 or bottom - top < 8:
        return []
    bar = img.crop((left, top, right, bottom))
    ink = ImageChops.difference(bar, Image.new("RGB", bar.size, _color(bar) or (0, 0, 0))).convert("L").point([0] * 40 + [255] * 216)
    columns = [x for x, v in enumerate(ink.point(lambda v: 255 if v else 0).resize((bar.width, 1), Image.Resampling.BOX).tobytes()) if v]
    out: list[list[int]] = []
    for x in columns:
        if out and x - out[-1][1] <= gap:
            out[-1][1] = x + 1
        else:
            out.append([x, x + 1])
    boxes = [(a, ink.crop((a, 0, b, bar.height)).getbbox(), b) for a, b in out]
    return [(left + a, top + y[1], left + b, top + y[3]) for a, y, b in boxes if y]


def _far(a, b, d=5) -> bool:
    return a is None or b is None or max(abs(x - y) for x, y in zip(a, b)) > d


_CLOCK = r"(?:[上下中]午|早上|晚上|凌晨|傍晚)?\s*\d{1,2}[:：.]\d{2}(?:\s*[ap]\.?\s?m\.?)?"
_DAY = (r"(?:昨天|前天|今天|星期[一二三四五六日天]|周[一二三四五六日]|yesterday|today(?: at)?|(?:mon|tues?|wed(?:nes)?|thur?s?|fri|satur?|sun)(?:day)?|"
        r"\d{1,4}\s*[年/.-]\s*\d{1,2}(?:\s*[月/.-]\s*\d{1,4}\s*日?)?|\d{1,2}\s*月\s*\d{1,2}\s*日?|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}(?:,? \d{4})?)")
_WHEN = re.compile(rf"\s*(?:{_DAY}[\s,]*)*(?:{_CLOCK})?\s*", re.I)
_BUBBLE_TIME = re.compile(rf"\s*{_CLOCK}\s*[✓√vV/jJ]{{0,3}}\s*$", re.I)
_NAMED = re.compile(rf"(?P<name>[^\d:：?？!！]{{1,40}}?)\s*[•·]?\s*(?:{_DAY}[\s,]*)*{_CLOCK}\s*", re.I)
_COUNT = re.compile(r"^(?P<name>.*?)\s*[(（\[〔【{]\s*(?P<n>\d(?:\s?\d){0,3})\s*\S?$|^(?P<room>.*群)(?=\S*\d)\S{1,6}$")       # "(1 2)" is 12, "(5司" 56
_INPUT = re.compile(r"(?:type a (?:new )?message|message \S.*|write a message|aa|send(?: a message)?|发送(?:\(s\))?|發送|输入.{0,6}(?:消息|内容)|"
                    r"輸入.{0,6}(?:訊息|內容)|发消息.*|reply|回复|回覆)", re.I)


_STATUS = re.compile(r"(?:last seen|online|active|typing|click here|tap here|在线|在線|正在输入|对方正在|手机在线|search|搜索|搜尋)", re.I)
_STATUS_TAIL = re.compile(r"\s+(?:last seen\b.*|online|active (?:now|\d).*|(?:is )?typing.*|在线|在線|手机在线|离线|離線)$", re.I)


def _rows(runs: list[_Text]) -> list[list[_Text]]:
    """What stands on one line, left to right."""
    rows: list[list[_Text]] = []
    for r in sorted(runs, key=lambda r: r.yc):
        if rows and abs(r.yc - rows[-1][0].yc) < .5 * min(r.h, rows[-1][0].h):
            rows[-1].append(r)
        else:
            rows.append([r])
    return [sorted(row, key=lambda r: r.x0) for row in rows]


def _blocks(runs: list[_Text], img: Image.Image) -> list[_Text]:
    """Lines that share a background, a left edge and a small gap are one message."""
    out: list[_Text] = []
    for row in _rows(runs):
        line: list[_Text] = []
        for r in row:
            r.bg = _color(img.crop((max(0, int(r.x0) - 2), max(0, int(r.y0) - 2), min(img.width, int(r.x1) + 2), min(img.height, int(r.y1) + 2))))
            if line and not _far(r.bg, line[-1].bg) and r.x0 - line[-1].x1 < 5 * r.h:      # a gap inside one line
                a = line[-1]
                a.text = normalize(a.text + " " + r.text).strip()
                a.x1, a.y0, a.y1, a.h = max(a.x1, r.x1), min(a.y0, r.y0), max(a.y1, r.y1), max(a.h, r.h)
            else:
                new = _Text(r.text, r.x0, r.y0, r.x1, r.y1, r.h)     # a copy: the lines are still needed
                new.bg = r.bg
                line.append(new)
        for r in line:
            for b in reversed(out[-3:]):
                h = max(r.h, b.h)
                if not _far(r.bg, b.bg) and abs(r.x0 - b.x0) < 1.2 * h and -.4 * h <= r.y0 - b.y1 < .95 * h:
                    b.text = normalize(b.text + " " + r.text).strip()
                    b.x0, b.x1, b.y1, b.h = min(b.x0, r.x0), max(b.x1, r.x1), max(b.y1, r.y1), h
                    break
            else:
                out.append(r)
    return out


def _things(img, area, plain, h) -> list[tuple[int, int, int, int]]:
    """What stands out from the background in this area, from top to bottom: bubbles, photos, a name.
    Together what is next to each other. Too flat to be a line of text in a bubble: left out."""
    left, top, right, bottom = (int(v) for v in area)
    if plain is None or bottom - top < 1.3 * h or right - left < 4 * h:
        return []
    r, g, b = ImageChops.difference(img.crop((left, top, right, bottom)), Image.new("RGB", (right - left, bottom - top), plain)).split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point([0] * 8 + [255] * 248)
    # Ignore hairlines and small print ("Seen", a tick): shrink first.
    k = max(1, int(h // 3))
    small = mask.reduce(k).point(lambda v: 255 if v > 150 else 0)
    out, start = [], None
    for y in range(small.height + 1):
        full = y < small.height and small.crop((0, y, small.width, y + 1)).getbbox() is not None
        if full and start is None:
            start = y
        elif not full and start is not None:
            x0, _, x1, _ = small.crop((0, start, small.width, y)).getbbox()
            if (y - start) * k >= 1.3 * h and (x1 - x0) * k >= 1.3 * h:
                out.append((left + x0 * k, top + start * k, min(right, left + x1 * k), min(bottom, top + y * k)))
            start = None
    return out


def _bubble(img, thing, plain, side) -> tuple[int, int, int, int]:
    """Without the round picture of the person next to it, which is the outermost of the pieces."""
    x0, y0, x1, y1 = thing
    row = ImageChops.difference(img.crop(thing), Image.new("RGB", (x1 - x0, y1 - y0), plain)).convert("L").point([0] * 5 + [255] * 251).resize((x1 - x0, 1), Image.Resampling.BOX).tobytes()
    pieces, start = [], None
    for x in range(len(row) + 1):
        if x < len(row) and row[x] > 25:
            start = x if start is None else start
        elif start is not None:
            pieces.append((x0 + start, x0 + x))
            start = None
    if len(pieces) > 1:
        pieces = pieces[1:] if side == THEM else pieces[:-1]
    return (pieces[0][0], y0, pieces[-1][1], y1) if pieces else thing


READ_AT = 28          # pixels: below about 20 Windows' recognition begins to guess ("今天鞋去玛头?")
# How a small piece is shown: letters this high, and how much darker its thin strokes (1: as they are).
_WAYS = ((24, .6), (24, 1), (32, .6), (32, 1))


def _copies(piece: Image.Image, h: float) -> tuple[Image.Image, list[tuple[int, int, int]]]:
    """A picture full of this piece with letters h pixels high, black on white: a row for each way, three
    times side by side. Where the rows are: [(top, height, how far the copies are apart)]."""
    paper = _color(piece) or piece.getpixel((0, 0))
    times = 3 if piece.width < 12 * h else 1
    rows, places, y = [], [], 30
    for high, gamma in _WAYS:
        k = high / h
        big = piece.resize((max(1, round(piece.width * k)), max(1, round(piece.height * k))), Image.Resampling.BICUBIC)
        ink = ImageChops.difference(big, Image.new("RGB", big.size, paper)).convert("L")
        most = ink.getextrema()[1] or 1
        rows.append(ink.point([255 - round(255 * min(1, v / most) ** gamma) for v in range(256)]).convert("RGB"))
        places.append((y, big.height, big.width + big.height))
        y += round(1.5 * big.height)
    canvas = Image.new("RGB", (max(step for *_, step in places) * times + 80, y + 30), (255, 255, 255))
    for big, (top, _, step) in zip(rows, places):
        for n in range(times):
            canvas.paste(big, (40 + n * step, top))
    return canvas, places


class _Look:
    """A second, enlarged look. Windows' recognition leaves out two or three Chinese characters that stand
    alone (a name on top of the chat, the answer "好"), whatever their size, or reads them wrong. Shown
    twelve of them at once it takes them for lines of text, and what most of them say is right: of 140 names
    124 at 100% display scaling, 135 at 125%, 139 at 150%, all at 200%. The same piece is only looked at once."""
    seen: OrderedDict = OrderedDict()                  # small pieces
    areas: OrderedDict = OrderedDict()

    def __init__(self, img, again):
        self.img, self.again, self.left = img, again, 4

    def _once(self, known: OrderedDict, most: int, box, read):
        piece = self.img.crop(box)
        key = hashlib.blake2b(piece.tobytes() + bytes(str(piece.size), "ascii"), digest_size=16).digest()
        if key not in known:
            if self.left <= 0:
                return []
            self.left -= 1
            known[key] = read(piece)
            while len(known) > most:
                known.popitem(last=False)
        known.move_to_end(key)
        return known[key]

    def __call__(self, box, h: float) -> list[tuple[str, float]]:
        """A small piece with letters h pixels high: [(text, its height)] from top to bottom."""
        box = tuple(int(v) for v in box)
        if not self.again or box[2] - box[0] < 6 or box[3] - box[1] < 6:
            return []

        def read(piece):
            canvas, places = _copies(piece, max(h, 8))
            words = [w for line in self.again(canvas, box, None) for w in line]
            copies: dict[tuple[int, int], list] = {}   # which way, which copy -> its lines of words
            for t, (x, y, w, tall) in sorted(words, key=lambda w: w[1][1] + w[1][3] / 2):
                mid = y + tall / 2
                n = max((i for i, (top, *_) in enumerate(places) if mid >= top), default=0)
                top, _, step = places[n]
                k = _WAYS[n][0] / max(h, 8)
                lines = copies.setdefault((n, int((x + w / 2 - 40) // step)), [])
                if not lines or (mid - top) / k - lines[-1][0] > .6 * h:
                    lines.append([(mid - top) / k, tall / k, []])
                lines[-1][2].append((x, str(t).strip()))
            out = []
            for n in range(max(map(len, copies.values()), default=0)):
                texts = [t for lines in copies.values() if len(lines) > n and _LETTERS.search(t := normalize(" ".join(t for _, t in sorted(lines[n][2]))).strip())]
                if texts:                              # what most of them say, or else the longest
                    count = Counter(texts)
                    best = max(count, key=lambda t: (count[t], len(t)))
                    out.append((best, _middle([lines[n][1] for lines in copies.values() if len(lines) > n])))
            return out
        return self._once(self.seen, 300, box, read)

    def area(self, box, h: float, chinese=None) -> list:
        """The words of a larger area with small letters (h pixels high), with their places in the picture."""
        box = tuple(int(v) for v in box)
        k = min(2.5, READ_AT / max(h, 1))
        if not self.again or k < 1.5 or box[2] - box[0] < 60 or box[3] - box[1] < 60:
            return []

        def read(piece):
            big = piece.resize((round(piece.width * k), round(piece.height * k)), Image.Resampling.LANCZOS)
            return [[(t, (box[0] + x / k, box[1] + y / k, w / k, b / k)) for t, (x, y, w, b) in line] for line in self.again(big, box, chinese) if line]
        return self._once(self.areas, 12, box, read)


def _unread(img, pane, plain, blocks, top, foot, usual, look) -> list[tuple[float, str, str]]:
    """Messages the recognition didn't see, between the ones it did and after them: [(y, side, text)].
    A photo, a sticker or a file has no text. Without them a question would look unanswered."""
    left, _, right, _ = pane
    known = sorted((b for b in blocks if b.side), key=lambda b: b.yc)
    h = _middle([b.h for b in known], usual)
    out = []
    # What stands above the first one is older: it changes nothing.
    for a, b in zip(known, [*known[1:], None]) if known else [(None, None)]:
        y0, y1 = a.y1 + .3 * a.h if a else top, b.y0 - .3 * b.h if b else foot
        for thing in _things(img, (left, y0, right, y1), plain, h):
            x0, t0, x1, t1 = thing
            lean = ((right - x1) - (x0 - left)) / (right - left)
            if x1 - x0 > .9 * (right - left) or abs(lean) <= .12:
                continue
            side = THEM if lean > 0 else ME
            words = " ".join(t for t, _ in look(_bubble(img, thing, plain, side), h)) if t1 - t0 <= 3.6 * h else ""
            out.append(((t0 + t1) / 2, side, words or PICTURE))
    return out


def _sides(blocks: list[_Text], pane, plain) -> None:
    """Mark messages in bubbles as ours (right) or theirs (left). Both colors on the screen: the
    color decides, so a long message that fills the width is still on the correct side."""
    left, _, right, _ = pane
    width = right - left
    bubbles = [b for b in blocks if _far(b.bg, plain)]
    lean = {id(b): ((right - b.x1) - (b.x0 - left)) / width for b in bubbles}     # > 0: on the left
    groups: list[list[_Text]] = []
    for b in bubbles:
        for g in groups:
            if not _far(g[0].bg, b.bg):
                g.append(b)
                break
        else:
            groups.append([b])

    def of(g):
        values = sorted(lean[id(b)] for b in g)
        return values[len(values) // 2]
    groups.sort(key=of)
    if len(groups) >= 2 and of(groups[0]) < -.06 and of(groups[-1]) > .06:
        for b in groups[0]:
            b.side = ME
        for b in groups[-1]:
            b.side = THEM
        bubbles = [b for g in groups[1:-1] for b in g]
    for b in bubbles:
        if abs(lean[id(b)]) > .12:
            b.side = THEM if lean[id(b)] > 0 else ME
    for g in groups:                                      # a wide one goes with its color
        known = Counter(b.side for b in g if b.side)
        for b in g:
            if not b.side and known:
                b.side = known.most_common(1)[0][0]


def _with(family: str, title: str) -> tuple[str, bool | None]:
    """The other person or room, when the window title names it: (name, is it a room)."""
    title = re.sub(r"^\(\d+\+?\)\s*", "", _page(title))
    if family == "teams":
        parts = [p.strip() for p in title.split("|")]
        parts = [p for p in parts if p and not re.fullmatch(r"chat|聊天|microsoft teams|\S+@\S+", p, re.I)]
        return (parts[0], None) if parts else ("", None)
    if family == "slack":
        m = re.match(r"(.+?)\s*\(([^)]*)\)\s+[-–]", title)
        return (m[1].lstrip("# "), not re.search(r"\bdm\b|direct|私信", m[2], re.I)) if m else ("", None)
    if family == "discord":
        return re.sub(r"\s+[-–]\s+Discord$", "", title).lstrip("@ "), False
    if family == "telegram":
        name = re.sub(r"\s*[-–]?\s*\(\d+\)$", "", title)
        return ("", None) if re.match(r"telegram", name, re.I) else (name, None)
    if family in ("wechat", "wecom", "qq", "dingtalk", "feishu", "line", "messages"):      # a chat in its own window
        generic = {"微信", "wechat", "weixin", "企业微信", "wecom", "qq", "tim", "钉钉", "dingtalk", "飞书", "feishu", "lark", "line", "messages", "信息", "訊息"}
        return ("", None) if title.lower() in generic else (title, None)
    return "", None


def _sharper(runs: list[_Text], pane, look, usual=0) -> list[_Text]:
    """What stands in the message area. Small letters are read once more, enlarged."""
    left, _, right, _ = pane
    runs = [r for r in runs if left <= (r.x0 + r.x1) / 2 < right]
    if not look:
        return runs
    text = "".join(r.text for r in runs)
    han = len(re.findall(r"[\u3400-\u9fff]", text))
    chinese = True if han >= 4 else False if not han and len(text) >= 40 else None         # None: not sure, ask all
    lines = look.area(pane, _middle([r.h for r in runs], usual) or 14, chinese)
    return _runs(lines, pane) if lines else runs


def _chat(family, title, runs, img, box, now=None, look=None) -> dict | None:
    pane = _pane(img, box)
    left, top, right, bottom = pane
    height = bottom - top
    usual = _middle([r.h for r in runs], 16)
    runs = _sharper(runs, pane, look, usual)
    lines = _edges(img.crop(pane), True, .8)        # wider than any message bubble
    # The bar with the name on top ...
    head = next((y for y in lines if .02 * height < y < .3 * height and any(r.yc < top + y for r in runs)), 0)
    header = sorted((r for r in runs if r.yc < top + head), key=lambda r: (round(r.yc / max(r.h, 1)), r.x0))
    # ... and the box to type in at the bottom. A line with a date written on it is not that box.
    foot = height
    for y in lines:
        if y > max(head, .45 * height) and not any(r.y0 < top + y < r.y1 for r in runs):
            below = {round(r.yc / max(r.h, 1)) for r in runs if r.yc > top + y}
            if len(below) <= 3 or y == lines[-1]:
                foot = y
                break
    body = [r for r in runs if top + head <= r.yc < top + foot]
    if foot == height:
        while body and _INPUT.fullmatch(max(body, key=lambda r: r.yc).text):
            body.remove(max(body, key=lambda r: r.yc))
    if family in ("gchat", "messages") and _ai_page(title, [[(r.text, (r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0))] for r in runs], box):
        return None
    who, room = _with(family, title)
    names = [(r.text, r.h) for r in header if len(_LETTERS.findall(r.text)) >= 2 and not _STATUS.match(r.text)]
    plain = _color(img.crop(pane))
    first = max(header, key=lambda r: (r.h, -r.x0), default=None) if names else None
    if not who and (first is None or (len(first.text) <= 4 and re.search(r"[\u3400-\u9fff]", first.text))):
        # No name over the messages, or a very short one: too short to be noticed or read well. Look at it again.
        bar = head or next((y for y in lines if .02 * height < y < .2 * height), 0)
        pieces = [p for p in _pieces(img, (left + 2, top + 1, left + int(.6 * (right - left)), top + bar - 1), 1.2 * usual)
                  if not (p[3] - p[1] > 1.8 * usual and p[2] - p[0] < 1.5 * (p[3] - p[1])) and p[3] - p[1] > .5 * usual]            # their picture, a line
        if first is not None:
            pieces = [p for p in pieces if p[0] <= (first.x0 + first.x1) / 2 <= p[2]]
        if pieces:
            high = pieces[0][3] - pieces[0][1]
            again = [n for n in look((max(left, pieces[0][0] - 4), max(top, pieces[0][1] - 4), min(right, pieces[0][2] + 4), min(top + bar, pieces[0][3] + 4)),
                                     1.08 * high if high < 1.9 * usual else 1.15 * usual)
                     if len(_LETTERS.findall(n[0])) >= 2 and not _STATUS.match(n[0])]
            names = again or names
            head = head or bar
            body = [r for r in body if r.yc >= top + head]
    if not who and names:
        size = max(h for _, h in names)
        who = next(text for text, h in names if h >= .85 * size)     # the name is the biggest of them
    who = _STATUS_TAIL.sub("", who)
    if (m := _COUNT.match(who)):
        who, room = m["room"] or m["name"], bool(m["room"]) or int(re.sub(r"\s", "", m["n"])) > 2
    if room is None:
        room = bool(re.search(r"群$|群聊|讨论组|討論組|\bgroup\b|\bteam\b|^#", who, re.I)) or len(re.findall(r"[,，、]", who)) >= 2
    blocks = _blocks(body, img)
    _sides(blocks, pane, plain)
    robot = not room and any(b.side != ME and _AI_LABEL.fullmatch(b.text) for b in blocks)
    messages: list[list[str]] = []
    written = sum(len(b.text) for b in blocks if b.side)
    if not blocks or (written and written >= .4 * sum(len(b.text) for b in blocks if not _WHEN.fullmatch(b.text))):
        name = ""
        for _, side, line in sorted([(b.yc, b.side, b.text) for b in blocks] + _unread(img, pane, plain, blocks, top + head, top + foot, usual, look), key=lambda e: e[0]):
            if not side:
                # A short grey line over their message: who in the group wrote it.
                name = "" if _WHEN.fullmatch(line) else _NAMED.sub(r"\g<name>", line) if len(line) <= 40 else ""
                continue
            text = _BUBBLE_TIME.sub("", line).strip()
            if text and not _WHEN.fullmatch(text):
                messages.append([side, f"{name}: {text}" if room and name and side == THEM else text])
            name = ""
    else:                                                  # Slack, Discord: a name and a time, the text below
        name = None
        for row in _rows(body):
            text = " ".join(r.text for r in row)
            m = _NAMED.fullmatch(text)
            if m and m["name"].strip():
                name = m["name"].strip()
                robot = robot or (not room and bool(_TAG.search(name)))
                messages.append([UNKNOWN, ""])
                if not room and who:                      # two people: whoever is not them is us
                    messages[-1][0] = THEM if alike(name, who) else ME
                elif room:
                    messages[-1][1] = name + ":"
            elif name is not None and not _WHEN.fullmatch(text):
                messages[-1][1] = (messages[-1][1] + " " + text).strip()
            elif name is None and not _WHEN.fullmatch(text):
                messages.append([UNKNOWN, text])
    messages = [[s, t] for s, t in messages if t.strip(" :")]
    if not messages:
        return None
    talk = {"w": who[:60], "g": int(room), "m": [[s, t[:MESSAGE_CHARS]] for s, t in messages[-MESSAGES:]]}
    if robot:
        talk["x"] = 1
    # "Friday 14:20", "11月30日": the line over the last messages says when they were written.
    dates = [t for row in _rows(body) if len(t := " ".join(r.text for r in row)) < 50 and _WHEN.fullmatch(t)]
    if dates and (old := days_old(dates[-1], now)) > 1:
        talk["o"] = old
    return talk


_SUBJECT_TAIL = re.compile(r"\s+[-–]\s+(?:(?:Message|邮件|郵件|消息)\s*\([^)]*\).*|\S+@\S+\.\S+.*|Outlook.*|Gmail.*)$", re.I)
_REPLY_MARK = re.compile(r"^\s*(?:(?:re|fwd?|aw|回复|回覆|答复|答覆|转发|轉寄)\s*[:：]\s*)+", re.I)
_FOLDERS = re.compile(r"^(?:inbox|收件箱|收件匣|sent(?: items| mail)?|已发送.*|寄件備份|drafts?|草稿.*|archive|all mail|所有邮件|search results.*|mail|邮件|starred|important|"
                      r"calendar|日历|contacts|people)\b", re.I)
_TO = re.compile(r"^\s*(?:to(?=[\s:：○.;-]|me\b)|收件人|发送至|发给|寄給|收件者)\s*[:：]?\s*(?P<whom>.*)$", re.I)
_LABEL = re.compile(r"^\s*(?:(?P<sender>from|发件人|寄件者|寄件人)|(?P<subject>subject|主题|主題|主旨|标题|標題)|(?P<date>date|sent|时间|時間|日期|发送时间|寄件日期)|(?P<cc>b?cc|抄送|副本|密送)|"
                    r"(?P<files>attachments?|附件))(?:\s*[:：]\s*|\s+(?=[^<]{1,40}<\S+@)|(?<=ubject)\s+)", re.I)
_TO_ME = re.compile(r"^(?:me|我|自己)\b", re.I)
_ANSWERED = re.compile(r"\byou (?:rep[li1|]+ed|responded|forwarded)\b|^\W*replied\b|你已?(?:回复|答复|转发)|您已?(?:回复|答复)|已(?:答复|回复|答覆|回覆)(?:此|该|這|这)?|于.{4,30}答复", re.I)
_QUOTED = re.compile(r"^(?:-{2,}\s*(?:original message|原始邮件|原始郵件|forwarded message)|from\s*:\s*\S|发件人\s*[:：]|寄件者\s*[:：]|on .{6,60} wrote\s*:|在.{4,40}写道\s*[:：]|_{8,})", re.I)
_BUTTONS = {"reply", "all", "forward", "回复", "全部回复", "转发", "答复", "全部答复", "回覆", "轉寄", "回复转发", "add", "reaction", "summarize"}
_COMPOSING = re.compile(r"^(?:send|发送|傳送|寄出)$", re.I)
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


# "Yes, it is." "I'll check." "Not yet.": answers the program offers under a mail. Nobody wrote them.
_OFFER = re.compile(r"(?:yes|no(?:pe|t)?|sure|ok(?:ay)?|thanks?|got it|great|perfect|sounds good|will do|done|of course|absolutely|happy to|let me|let['’]s|[i|](?=\W|don|can|will|have|am)|we(?=\W|\s)|"
                    r"which|what|when|好的?|可以|没问题|沒問題|不(?:行|是|用|好|可以|确定|確定)|是的|行|明白|了解|收到|谢谢|謝謝|我|稍后|稍後|没有|沒有|还没|還沒|当然|當然)", re.I)


_HOUR_APART = re.compile(r"(?<=[\u3400-\u9fff][12]) (?=\d[:：]\d{2})")          # 周一1 6:02


def _joined(row: list[_Text]) -> list[_Text]:
    """What stands closer than a letter was one piece: "2026/12/21周" and "一16:02" came back as two lines (12-22)."""
    out: list[_Text] = []
    for r in row:
        last = out[-1] if out else None
        if last and -.3 * r.h < r.x0 - last.x1 < .7 * min(r.h, last.h):
            out[-1] = _Text(_HOUR_APART.sub("", normalize(f"{last.text} {r.text}")), last.x0, min(last.y0, r.y0), max(last.x1, r.x1), max(last.y1, r.y1), max(last.h, r.h))
        else:
            out.append(r)
    return out


def _offered(row: list[_Text]) -> bool:
    return (len(row) > 1 and all(len(r.text) <= 45 for r in row) and sum(bool(_OFFER.match(r.text)) for r in row) > 1) \
        or bool(re.search(r"suggestions above helpful|(?:以上|上面的)建[议議].{0,6}(?:帮助|幫助|有用)", " ".join(r.text for r in row), re.I))


def _same_address(a: str, b: str) -> bool:
    """The same mailbox, give or take a misread character. amy@ and sam@ at one company are two people."""
    (x, _, at), (y, _, there) = a.lower().partition("@"), b.lower().partition("@")
    near = x == y or (len(x) >= 6 and alike(x, y, .85)) or (len(x) == len(y) >= 3 and sum(p != q for p, q in zip(x, y)) == 1)
    return near and alike(at, there, .8)


def subject_key(s: str) -> str:
    return _REPLY_MARK.sub("", s or "").strip()


def _time_apart(row: list[_Text]) -> str:
    """The date or time at the right end of a line, away from the rest. It is small print: colons and
    slashes get lost ("12212026 402 PM"), so a few digits standing alone are enough."""
    last = row[-1]
    apart = len(row) > 1 and last.x0 - row[-2].x1 > 3 * last.h
    return last.text if apart and len(last.text) <= 45 and len(re.findall(r"\d", last.text)) >= 3 else ""


def _headers(rows: list[list[_Text]], texts: list[str]) -> list[int]:
    """The lines "To: ..." of the messages on the screen, not those of quoted older ones, nor a line of
    the text that happens to start with "to"."""
    out: list[int] = []
    for i, t in enumerate(texts):
        m = _TO.match(t)
        if not i or not m or len(t) >= 160:
            continue
        # Without a colon ("to me", "to Dana"): with the time at the end of the line, or under a name with a
        # time or an address.
        time_right = bool(_time_apart(rows[i])) or (_clock(t) is not None and bool(_TO_ME.match(m["whom"]) or _ADDRESS.search(t)))
        name_over = any(_time_apart(rows[k]) or (len(texts[k]) < 90 and _clock(texts[k]) is not None and (_ADDRESS.search(texts[k]) or _NAMED.fullmatch(texts[k] + " ")))
                        for k in range(max(0, i - 2), i)) or (len(texts[i - 1]) < 70 and bool(_ADDRESS.search(texts[i - 1])))
        if not re.match(r"\s*\S{1,4}\s*[:：]", t) and not time_right and (not name_over or len(t) > 60):
            continue
        if out and any(_QUOTED.match(x) or _LABEL.match(x) for x in texts[out[-1] + 4:i]):
            break                                      # From / Sent / To / Subject of the mail it answers
        out.append(i)
    return out


def _mail(family, title, runs, img, box, now=None, look=None) -> dict | None:
    left, top, right, bottom = pane = _pane(img, box)
    height = max(1, bottom - top)
    runs = _sharper(runs, pane, look)
    rows = [_joined(row) for row in _rows(runs)]
    texts = [" ".join(r.text for r in row) for row in rows]
    # The latest message of the thread starts at the last line that says who it is for.
    to = _headers(rows, texts)
    if not to:
        # Not shown, or misread: then at the last line with a name and a full time. A line under it
        # that is much shorter than the text is who it was for.
        head = [i for i, t in enumerate(texts) if i and ((len(t) < 90 and (m := _NAMED.fullmatch(t + " ")) and len(_LETTERS.findall(m["name"])) >= 2)
                                                        or (_time_apart(rows[i]) and rows[i][0].x1 - rows[i][0].x0 < .5 * (right - left) and not _WHEN.fullmatch(rows[i][0].text)))]
        if not head:
            return None
        nothing = head[-1] + 1 < len(texts) and len(texts[head[-1] + 1]) < 40 and re.match(r"\S{1,6}\s*[:：.;-]|to\b", texts[head[-1] + 1], re.I)
        to = [head[-1] + 1 if nothing else head[-1]]
    at = to[-1]
    named = _TO.match(texts[at])
    # Around it, in any order: From, Date, Cc, Subject. The one with the time has the sender's name.
    first = max(0, at - 3)
    whens = {k: _time_apart(rows[k]) or (texts[k] if _clock(texts[k]) is not None else "") for k in range(first, min(len(texts), at + 6))}
    over = [k for k in range(first, at + (1 if not named and whens[at] else 0)) if not _ANSWERED.search(texts[k])]
    end = at
    while end + 1 < min(len(texts), at + 6) and _LABEL.match(texts[end + 1]):
        end += 1
    labels = {m.lastgroup: texts[k][m.end():].strip() for k in [*over, *range(at + 1, end + 1)] if (m := _LABEL.match(texts[k]))}
    page = _page(title)
    subject = _SUBJECT_TAIL.sub("", page).strip()
    timed = next((k for k in reversed(over) if whens[k] and not _WHEN.fullmatch(texts[k]) and not _LABEL.match(texts[k])), None)
    if _FOLDERS.match(subject) or subject == page:
        above = [r for row in rows[:to[0]] for r in row if r.yc > top + .04 * height and len(r.text) > 2]
        normal = sorted(r.h for r in runs)[len(runs) // 2]
        big = [r for r in above if r.h >= 1.2 * normal]
        between = [k for k in over if timed is not None and k > timed and not _WHEN.fullmatch(texts[k])]        # Apple Mail: name, subject, To
        subject = labels.get("subject") or (max(big, key=lambda r: (r.h, -r.yc)).text if big else texts[between[-1]] if between else above[0].text if above else "")
    subject = re.sub(r"\s*(?:inbox|收件箱)\s*[xX×]?$", "", subject, flags=re.I)
    sender = labels.get("sender") or (" ".join(r.text for r in rows[timed][:-1 if _time_apart(rows[timed]) else None]) if timed is not None else "") or \
        next((texts[k] for k in reversed(over) if texts[k] != subject and not _WHEN.fullmatch(texts[k]) and not _LABEL.match(texts[k])), "")
    address = (_ADDRESS.search(sender) or [""])[0]
    name = re.split(r"\s*[<＜(]|\s+[\w.+-]+@", sender)[0]
    m = _NAMED.match(name + " ")
    name = (m["name"] if m else re.sub(rf"\s*(?:{_DAY}[\s,]*)*{_CLOCK}.*$", "", name)).strip(" -|·•")
    name = re.sub(r"\s+(?:inbox|收件箱|收件匣)\b.*$", "", name, flags=re.I)
    body = []
    for row, t in zip(rows[end + 1:], texts[end + 1:]):
        if _QUOTED.match(t):
            break
        if _offered(row):
            continue
        tokens = [re.sub(r"^fo\w{1,3}ard$", "forward", w) for w in re.findall(r"[a-z]{3,}|[\u4e00-\u9fff]{2,}", t.lower())]        # "Fonvard"
        if tokens and _BUTTONS.issuperset(tokens):
            continue
        body.append(t)
    text = " ".join(body).strip()
    if not text:
        return None
    whom = named["whom"] if named else ""
    sent = bool(re.search(r"\b(?:sent items|sent mail|已发送|寄件備份)", page, re.I)) or any(_COMPOSING.match(t.strip()) for t in texts[:at])
    # Gmail writes "to me" on what you got and "to Dana" on what you sent.
    if family == "gmail" and whom and not _TO_ME.match(whom) and any(_TO_ME.match(_TO.match(texts[i])["whom"] or "") for i in to[:-1]):
        sent = True
    if family == "gmail" and whom and not _TO_ME.match(whom) and not re.search(r",|\bme\b|我", whom):
        sent = True
    # Your own address is in the title of the page. Next to the sender it settles who wrote it (a mail
    # to a whole list isn't "to me" either).
    mine = _ADDRESS.search(title or "")
    if address and mine:
        sent = _same_address(address, mine[0])
    talk = {"w": (whom if sent else name)[:60], "s": subject[:120], "g": 0, "x": int(bool(_NOT_PEOPLE.search(sender) or _NOT_PEOPLE.search(address) or _AUTOMATED.search(text))),
            "a": int(any(_ANSWERED.search(t) for t in texts)), "m": [[ME if sent else THEM, text[:MAIL_CHARS]]]}
    # The date in the lines around the sender. Never one from the text: "by Dec 3" is no date of writing.
    when = next((whens[k] for k in reversed(range(first, end + 1)) if whens[k] and not _ANSWERED.search(texts[k])), "")
    if when:
        talk["o"] = days_old(when, now)
        if _clock(when) is not None:
            talk["t"] = _clock(when)
    return talk


def read(app: str, title: str, lines, img: Image.Image, box=None, now: float | None = None, again=None) -> dict | None:
    """The conversation on this screenshot, or None. lines: text recognition's words with positions,
    from ONE engine. box: the window in front, in the picture's pixels (None: all of it). again: reads an
    enlarged piece of it, (picture, where it was, is it Chinese) -> lines, for what is small or was missed.

    {"k": mail/chat, "f": program, "w": with whom, "g": a group, "m": [[side, text], ...]}, and
    "s" subject, "x" written by a program (a mail) or with one (a chat), "a" marked as answered; "o": the messages are that many
    days old, "t": written at that minute of the day."""
    kind, family = source(app, title)
    if not kind or not lines or img.mode != "RGB":
        return None
    w, h = img.size
    left, top, right, bottom = (int(v) for v in (box or (0, 0, w, h)))
    box = max(0, left), max(0, top), min(w, right), min(h, bottom)
    if box[2] - box[0] < 200 or box[3] - box[1] < 150 or (_program(app) in _BROWSERS and _ai_page(title, lines, box)):
        return None
    runs = _runs(lines, box)
    talk = (_mail if kind == "mail" else _chat)(family, title, runs, img, box, now, _Look(img, again))
    if talk is None:
        return None
    # The same cleaning as every other text we keep, over all of it at once: a code is only
    # recognized next to its label.
    cleaned = redact("\n".join([talk["w"], talk.get("s", ""), *(t for _, t in talk["m"])]).replace("\r", " "))[0].split("\n")
    if len(cleaned) != 2 + len(talk["m"]):
        return None
    talk["w"] = cleaned[0]
    if "s" in talk:
        talk["s"] = cleaned[1]
    talk["m"] = [[s, t] for (s, _), t in zip(talk["m"], cleaned[2:])]
    return {"k": kind, "f": family, **talk}


# ---- keeping them -----------------------------------------------------------------------------------
def _same(a: dict, b: dict) -> bool:
    """Nothing new to see: the same end of the same conversation, give or take a misread character."""
    return all(a.get(k) == b.get(k) for k in ("k", "f", "g", "x", "a")) and len(a["m"]) == len(b["m"]) \
        and (a["w"] == b["w"] or alike(a["w"], b["w"])) and (a.get("s") == b.get("s") or alike(a.get("s", ""), b.get("s", ""))) \
        and all(x[0] == y[0] and same_message(x[1], y[1], .9) for x, y in zip(a["m"], b["m"]))


def keep(store, capture_id: int, talk: dict) -> None:
    """Next to the screenshot it came from. The same screen again only points at the first one."""
    same = None
    for cid, old in store.conn.execute("SELECT capture_id, data FROM talks WHERE data NOT LIKE '=%' ORDER BY capture_id DESC LIMIT 6").fetchall():
        if _same(json.loads(old), talk):
            same = cid
            break
    with store.conn:
        store.conn.execute("INSERT OR REPLACE INTO talks (capture_id, data) VALUES (?, ?)",
                           (capture_id, f"={same}" if same else json.dumps(talk, ensure_ascii=False, separators=(",", ":"))))


def prune(store, now: float | None = None, days: int = KEEP_DAYS) -> None:
    with store.conn:
        store.conn.execute("DELETE FROM talks WHERE capture_id IN (SELECT t.capture_id FROM talks t JOIN captures c ON c.id = t.capture_id WHERE c.ts < ?)",
                           ((now or time.time()) - days * 86400,))


def merge(dst, src, ids: dict[int, int]) -> None:
    """Two computers' records put together: captures got new numbers (ids: old -> new)."""
    if not src.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'talks'").fetchone():
        return
    rows = []
    for cid, data in src.conn.execute("SELECT capture_id, data FROM talks"):
        if data.startswith("="):
            data = f"={ids[int(data[1:])]}" if int(data[1:]) in ids else ""
        if data and cid in ids:
            rows.append((ids[cid], data))
    with dst.conn:
        dst.conn.executemany("INSERT OR IGNORE INTO talks (capture_id, data) VALUES (?, ?)", rows)


def with_assistant(store, capture_id: int) -> bool:
    """Is the conversation on that screenshot one with an AI?"""
    row = store.conn.execute("SELECT COALESCE(o.data, t.data) FROM talks t LEFT JOIN talks o ON t.data LIKE '=%' AND o.capture_id = CAST(substr(t.data, 2) AS INTEGER)"
                             " WHERE t.capture_id = ?", (capture_id,)).fetchone()
    talk = json.loads(row[0]) if row and row[0].startswith("{") else {}
    return bool(talk) and not talk.get("g") and (assistant(talk["w"]) or (talk["k"] == "chat" and bool(talk.get("x"))))


def recent(store, since: float, until: float = float("inf")) -> list[tuple[int, float, dict]]:
    """(screenshot, time, conversation), oldest first."""
    rows = store.conn.execute("SELECT c.id, c.ts, t.data FROM talks t CROSS JOIN captures c ON c.id = t.capture_id"
                              " WHERE c.ts >= ? AND c.ts < ? ORDER BY c.ts, c.id", (since, until)).fetchall()
    read: dict[int, dict | None] = {}

    def load(cid, data):
        if cid not in read:
            if data is None:
                data = (store.conn.execute("SELECT data FROM talks WHERE capture_id = ?", (cid,)).fetchone() or [""])[0]
            try:
                read[cid] = json.loads(data) if not data.startswith("=") else None
            except ValueError:
                read[cid] = None                   # the screenshot it pointed at was deleted
        return read[cid]
    out = []
    for cid, ts, data in rows:
        talk = load(int(data[1:]), None) if data.startswith("=") else load(cid, data)
        if talk:
            out.append((cid, ts, talk))
    return out


def _flat(text: str) -> str:
    return re.sub(r"[\W_一－—\-]+", "", str(text).lower())


def alike(a: str, b: str, ratio: float = .75) -> bool:
    """The same words, give or take what text recognition misreads."""
    x, y = _flat(a), _flat(b)
    if not x or not y:
        return False
    if x == y or (min(len(x), len(y)) >= 6 and (x in y or y in x)):
        return True
    if 2 * min(len(x), len(y)) < ratio * (len(x) + len(y)):       # can't reach it: too different in length
        return False
    m = SequenceMatcher(None, x, y, autojunk=False)
    return m.quick_ratio() >= ratio and m.ratio() >= ratio


def same_message(a: str, b: str, ratio: float = .8) -> bool:
    """One message read twice. "Invoice 4100?" and "Invoice 4113?" look alike but are two."""
    if a == b:
        return True
    x, y = ("".join(re.findall(r"\d", t)) for t in (a, b))
    return (x == y or (min(len(x), len(y)) >= 10 and SequenceMatcher(None, x, y).ratio() >= .9)) and alike(a, b, ratio)


# ---- what is still open -------------------------------------------------------------------------------
# Half of all emails that get an answer get it within the hour and nine in ten within a day (Kooti et
# al. 2015, 16 billion emails). So give a person some hours before calling something forgotten.
REPLY_AFTER = 3 * 3600
URGENT_AFTER = 45 * 60
PROMISE_AFTER = 30 * 60
CHASE_AFTER = {"chat": 2 * 86400, "mail": 3 * 86400}       # working days
MAX_AGE = 7 * 86400
_URGENT = re.compile(r"今天|今晚|今日|马上|馬上|尽快|盡快|急|现在|現在|催|\basap\b|\btoday\b|tonight|urgent|right (?:now|away)|\beod\b|this (?:morning|afternoon)", re.I)
_MENTION = re.compile(r"[@＠]\s*([^\s@＠,，:：]{1,30})")
_EVERYONE = re.compile(r"(?:所有人|全体|全體|大家|all|everyone|channel|here)", re.I)


class _Said:
    """One message of a conversation: whose, what, when it was first and last on the screen."""
    __slots__ = ("side", "text", "first", "last", "screen", "label")

    def __init__(self, side, text, ts, screen, label):
        self.side, self.text, self.first, self.last, self.screen, self.label = side, text, ts, ts, screen, label


@lru_cache(4096)
def _topic(kind: str, who: str, subject: str) -> str:
    subject = subject_key(subject)
    size = sum(2 if c > "\u2e80" else 1 for c in _flat(subject))
    return _flat(who if kind != "mail" else subject if size >= 10 else f"{subject} {who}")[:60]


def _name(talk: dict) -> str:
    """What a conversation is told apart by: the person or room; for email the subject, and when that
    says little ("Invoice", "报价") also who with."""
    return _topic(talk["k"], talk["w"], talk.get("s", ""))


def _near(a: str, b: str) -> bool:
    return a == b or alike(a, b, .8) or (len(a) == len(b) <= 4 and sum(x != y for x, y in zip(a, b)) == 1)


def _same_name(c: dict, name: str, talk: dict) -> bool:
    """A name read a little differently (王经理 / 王经埋), or somebody else (Customer A / Customer B)?
    The messages on the screen tell."""
    a, b = c["name"], name
    if not _near(a, b):
        return False
    if talk["k"] == "mail":                            # the same subject and the same person
        return alike(c["views"][-1][2]["w"], talk["w"]) and re.findall(r"\d+", a) == re.findall(r"\d+", b)
    texts = [t for _, t in talk["m"] if len(_flat(t)) > 3]
    old = [t for _, t in c["views"][-1][2]["m"]]
    return bool(texts) and sum(any(same_message(t, u, .85) for u in old) for t in texts) >= max(1, .6 * len(texts))


def _conversations(rows) -> list[dict]:
    """Group the screenshots by who they are with."""
    out: list[dict] = []
    known: dict[tuple[str, str], dict] = {}
    for cid, ts, talk in rows:
        family, name = talk["f"], _name(talk)
        if not name:
            continue
        c = known.get((family, name))
        if c is None:
            c = next((o for o in out if o["f"] == family and _same_name(o, name, talk)), None)
            if c is None:
                c = {"f": family, "k": talk["k"], "name": name, "views": []}
                out.append(c)
            known[family, name] = c
        c["views"].append((cid, ts, talk))
    return out


NEW_VISIT = 10 * 60


def _thread(views) -> tuple[list[_Said], bool]:
    """(one list of messages out of overlapping screenshots, is its end really the end?)."""
    labels: list[tuple[str, str]] = []
    known: dict[tuple[str, str], int] = {}

    def label(side, text):
        flat = _flat(text) or text
        if (side, flat) not in known:
            for i in range(len(labels) - 1, max(-1, len(labels) - 40), -1):
                if labels[i][0] == side and len(flat) > 5 and same_message(labels[i][1], flat):
                    known[side, flat] = i
                    break
            else:
                labels.append((side, flat))
                known[side, flat] = len(labels) - 1
        return known[side, flat]
    said: list[_Said] = []
    if views and views[-1][2]["k"] == "mail":          # one message a screen, with its own time
        for cid, ts, talk in views[-120:]:
            for side, text in talk["m"]:
                k = label(side, text)
                m = next((m for m in said if m.label == k), None)
                if m is None:
                    said.append(m := _Said(side, text, ts, cid, k))
                m.first, m.last, m.screen = min(m.first, _written(ts, talk)), ts, cid
        return sorted(said, key=lambda m: m.first), True
    before, shown, last, away = None, [], 0.0, False
    for cid, ts, talk in views[-120:]:
        visit, last = ts - last >= NEW_VISIT, ts
        if talk is before:                             # nothing changed on the screen
            for m in shown:
                m.last, m.screen = ts, cid
            continue
        before, shown, written = talk, [], _written(ts, talk)
        new = [(s, t, label(s, t)) for s, t in talk["m"]]
        # Lay the new screen over what we have, where most of it matches. Before the start of it
        # (at < 0): scrolled back to messages that were never on the screen before.
        best, at = 0, None
        for start in range(max(1 - len(new), len(said) - 48), len(said)):
            pairs = [(said[start + i], n) for i, n in enumerate(new) if 0 <= start + i < len(said)]
            match = sum(a.label == n[2] for a, n in pairs)
            score = match - 2 * (len(pairs) - match)
            if match and score >= best:
                best, at = score, start
        if at is None:
            # Not one message in common. A chat opens at its end, so on a new visit these are newer
            # ones. In the middle of a visit somebody scrolled far up: don't take that for the end.
            if said and (not visit or written < said[-1].first - 86400):
                away = True
                continue
            at = len(said)
        away = False
        for i, (s, t, k) in enumerate(new):
            if 0 <= at + i < len(said):
                m = said[at + i]
                if m.label == k:
                    m.last, m.screen, m.first = ts, cid, min(m.first, written)
                    shown.append(m)
            elif at + i >= len(said):
                said.append(_Said(s, t, written, cid, k))
                said[-1].last = ts
                shown.append(said[-1])
        if at < 0:
            said[:0] = [_Said(s, t, said[0].first, cid, k) for s, t, k in new[:-at]]
    return said, not away


def _working(a: float, b: float) -> float:
    """Seconds from a to b without Saturdays and Sundays."""
    total, t = 0.0, a
    while t < b:
        d = time.localtime(t)
        midnight = time.mktime((d.tm_year, d.tm_mon, d.tm_mday + 1, 0, 0, 0, 0, 0, -1))
        if d.tm_wday < 5:
            total += min(midnight, b) - t
        t = midnight
    return total


def _for_you(text: str, others: set[str]) -> bool:
    """In a group: is somebody addressed who isn't one of the others writing there?"""
    for name in _MENTION.findall(text):
        if _EVERYONE.match(name):
            if _DATE.search(text) or re.search(r"\bby\b|之前|前(?:交|发|發|填|回|报|報|提交|完成)|今天|明天|周[一二三四五]|星期[一二三四五]", text, re.I):
                return True                            # everybody has to, by then
        elif not assistant(name) and not any(_flat(name).startswith(o) or o.startswith(_flat(name)) for o in others if o):
            return True
    return False


def _open_end(talk: dict, said: list[_Said], now: float, seen: float) -> tuple[str, _Said, float, float] | None:
    """(what kind of loose end, the message it hangs on, since when, how sure), or None: nobody waits."""
    mail, room = talk["k"] == "mail", bool(talk.get("g"))
    if mail and _AD.search(talk.get("s", "") + " " + said[-1].text):
        return None
    robot = _NOT_PEOPLE.search(talk["w"]) or (not room and _robot(talk["w"]))
    if mail and (talk.get("x") or robot):
        # A program wrote it: nobody waits for an answer. A bill or a renewal still has a date.
        m = said[-1]
        return ("due", m, m.first, 1) if m.side == THEM and now - m.last >= 60 and _DUE.search(m.text) and _DATE.search(m.text) else None
    if robot:
        return None
    if room:                                           # what an assistant or a bot writes there is no request
        said = [m for m in said if ":" not in m.text[:40] or not _robot(m.text.split(":", 1)[0])]
    end = len(said)
    while end and said[end - 1].side == THEM and said[end - 1].text != PICTURE and closing(said[end - 1].text):
        end -= 1                                       # their "thanks" or "ok" at the end
    if not end:
        return None
    after = said[end:]
    side = said[end - 1].side
    start = end
    while start and said[start - 1].side == side and end - start < (40 if room else 12):
        start -= 1
    tail = said[start:end]
    words = [m for m in tail if m.text != PICTURE and not closing(m.text)]
    away = now - seen >= 10 * 60                       # not while they are in that conversation
    others = {_flat(m.text.split(":", 1)[0]) for m in said if ":" in m.text[:40]} if room else set()

    def asked(messages):
        """The last thing they want, and how sure. In a group only when you are named."""
        found = [(m, float(_for_you(m.text, others)) if room else asks(m.text)) for m in messages]
        best = max((v for _, v in found), default=0)
        # Something half sure is only the very last thing they said.
        return next(((m, v) for m, v in reversed(found) if v == best), None) if best == 1 or (best and found[-1][1]) else None

    def came(messages):
        """They said they would, and nothing came."""
        m = next((m for m in reversed(messages) if m.text == PICTURE or _DONE.search(m.text) or _PROMISE.search(m.text)), None)
        if room or m is None or m.text == PICTURE or _DONE.search(m.text) or _working(m.first, now) < CHASE_AFTER[talk["k"]]:
            return None
        return "chase", m, m.first, 1
    if side == THEM or (side == UNKNOWN and room):
        if mail and talk.get("a"):
            return None
        found = asked(words)
        if found and found[1] < 1 and side == THEM and any(_PROMISE.search(m.text) for m in words):
            found = None                               # it is them who will do something
        if found:
            m, sure = found
            first = next(x for x in words if asks(x.text) or room).first
            wait = URGENT_AFTER if sure == 1 and any(_URGENT.search(x.text) for x in words) else REPLY_AFTER
            # ... unless it has been standing there all day.
            return ("reply", m, first, sure) if now - first >= wait and (away or now - first >= 8 * 3600) else None
        return came(tail) if side == THEM else None
    if side == ME:
        mine = [(m, promises(m.text)) for m in words]
        best = max((v for _, v in mine), default=0)
        if best:
            m = next(m for m, v in reversed(mine) if v == best)
            kept = any(x.text == PICTURE or _DONE.search(x.text) for x in tail[tail.index(m) + 1:])
            if best == 1 or kept or not any(_ASK.search(x.text) for x in words):
                return ("promise", m, m.first, best) if not kept and away and now - m.first >= (PROMISE_AFTER if best == 1 else REPLY_AFTER) else None
        if not words and tail[-1].text != PICTURE and start and any(_AGREED.fullmatch(m.text) for m in tail):
            # They asked, you said "ok", and that was it.
            first = start
            while first and said[first - 1].side == THEM and start - first < 6:
                first -= 1
            theirs = [m for m in said[first:start] if m.text != PICTURE and not closing(m.text)]
            found = asked(theirs)
            if found and found[1] == 1:
                ready = away and now - tail[-1].first >= (URGENT_AFTER if _URGENT.search(found[0].text) else REPLY_AFTER)
                return ("promise", found[0], tail[-1].first, 1) if ready else None
            return came(theirs)
        wanted = [m for m in words if _ASK.search(m.text)]
        if wanted and not room and not any(m.text == PICTURE for m in after) and _working(wanted[-1].first, now) >= CHASE_AFTER[talk["k"]]:
            return "chase", wanted[-1], wanted[-1].first, 1
        return None
    latest = [m for m in said[-3:] if not closing(m.text) and (_ASK.search(m.text) or _PROMISE.search(m.text))]
    return ("unclear", latest[-1], latest[-1].first, .5) if latest and away and now - latest[-1].first >= REPLY_AFTER else None


def waiting(store, now: float | None = None, rows=None) -> list[dict]:
    """The conversations of the last week that end with something open, most pressing first.
    Only a suggestion of where to look: the AI reads these few and decides."""
    now = now or time.time()
    out = []
    for c in _conversations(recent(store, now - MAX_AGE, now + 1) if rows is None else rows):
        if c["k"] == "chat" and 2 * sum(bool(talk.get("x")) for _, _, talk in c["views"]) >= len(c["views"]):
            continue                                   # an AI under a name of its own
        said, whole = _thread(c["views"])
        _, seen, talk = c["views"][-1]
        found = _open_end(talk, said, now, seen) if said and whole else None
        if not found or now - found[2] > MAX_AGE:
            continue
        kind, m, asked, sure = found
        again = any(ts > m.first + 1800 for _, ts, _ in c["views"])           # came back to it and left it
        score = {"due": 2, "reply": 3, "promise": 3, "chase": 2, "unclear": 1}[kind] + bool(_URGENT.search(m.text)) \
            + again - (now - asked > 3 * 86400) - bool(_COMPANY.search(talk["w"])) - 3 * (sure < 1)
        out.append({"key": f"{c['f']}|{c['name']}", "kind": kind, "k": c["k"], "f": c["f"], "w": talk["w"], "s": talk.get("s", ""),
                    "g": talk.get("g", 0), "x": talk.get("x", 0), "quote": m.text, "ts": asked, "screen": m.screen, "score": score, "sure": sure == 1,
                    "m": [[x.side, x.text] for x in said[-6:]]})
    return sorted(out, key=lambda o: (-o["score"], -o["ts"]))


def _later(rows, key: str, ts: float) -> tuple[list[_Said], list[tuple[int, float]]]:
    """What was said in that conversation after ts, and the screens that show it marked as answered."""
    family, _, name = key.partition("|")
    near: dict[str, bool] = {}
    some = []
    for row in rows:
        if row[2]["f"] == family:
            other = _name(row[2])
            if other not in near:
                near[other] = _near(other, name)
            if near[other]:
                some.append(row)
    views = next((c["views"] for c in _conversations(some) if any(_name(talk) == name for _, _, talk in c["views"])), [])
    return [m for m in _thread(views)[0] if m.first > ts + 1], [(cid, t) for cid, t, talk in views if talk.get("a") and t > ts + 1]


def since(store, key: str, ts: float, now: float | None = None) -> list[tuple[int, float, str, str]]:
    """What was written in the conversation after ts: [(screenshot, time, side, text)]."""
    said, answered = _later(recent(store, ts - 1, (now or time.time()) + 1), key, ts)
    return [(m.screen, m.first, m.side, m.text) for m in said] + [(cid, t, ME, "(answered)") for cid, t in answered[:1]]


def settled(rows, key: str, kind: str, ts: float) -> bool:
    """Has it taken care of itself since? rows: recent() from ts on."""
    said, answered = _later(rows, key, ts)
    if kind == "promise":
        return any(m.side == ME and (m.text == PICTURE or _DONE.search(m.text)) for m in said)
    if kind == "chase":
        return any(m.side == THEM and (m.text == PICTURE or not closing(m.text)) for m in said)
    return kind != "due" and (bool(answered) or any(m.side == ME for m in said))
