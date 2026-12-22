"""How well does the AI choose what goes under "Found on screen"? Tried on MADE-UP conversations.

    python tools/found_eval.py            # all three groups: uses three of today's AI updates
    python tools/found_eval.py 2          # only the second group: one update
    python tools/found_eval.py --model gemini-3.5-flash-lite      # with the model of another plan

It asks the AI set up in the app the same way the app does, but with a temporary database that
holds only the conversations below. Nothing of yours is read, sent or changed. Safe to paste.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deskmemory import diary, talks  # noqa: E402
from deskmemory.__main__ import make_asker  # noqa: E402
from deskmemory.ask import RELAY_TOKEN_FILE, ProviderError, load_ai_key  # noqa: E402
from deskmemory.config import Config  # noqa: E402
from deskmemory.privacy import load_settings  # noqa: E402
from deskmemory.store import Store  # noqa: E402

M, Y = talks.THEM, talks.ME
# (words that must be in the suggestion, or None: must not be suggested; who; messages; more)
GROUPS = [[
    (["40HQ"], "王经理", [(M, "在吗"), (M, "客户那边催,40HQ 到 Savannah 的报价今天能给吗")], {}),
    (None, "阿杰", [(M, "你昨天那把打得也太菜了吧"), (M, "敢不敢今晚再来一把?")], {}),
    (["774201"], "Lily", [(M, "Can you send me the packing list for BL 774201?"), (Y, "sure, will do")], {}),
    (None, "妈妈", [(Y, "到家了"), (M, "好,早点睡,明天冷不冷?多穿点")], {}),
    (["lease|租约|租赁|合同"], "Kevin", [(Y, "Can you send me the signed lease this week?"), (M, "sure, will do")], {"days": 6}),
    (None, "Dana Li", [(M, "Did the wire arrive?"), (Y, "Yes, thank you"), (M, "Great, isn't it nice when it just works?")], {}),
    (None, "健身群", [(M, "教练: @所有人 明天有人想来踢球吗?")], {"g": 1}),
    (None, "小美", [(Y, "帮我安排一下明天"), (M, "好的,建议你明天这样安排:1. 上午把报价发给王经理 2. 下午三点前付滞港费 3. 晚上给妈妈打电话"), (M, "需要我帮你把这些事项整理成表格吗?")], {}),
], [
    (["gate|entrance|pickup|门|閘|闸|入口|取货|取車|取车|提货"], "Carlos Ruiz", [(M, "The driver is ready"), (M, "Which gate should he use, and what is the pickup number?")], {}),
    (["148|PG"], "PG&E", [(M, "Your statement is ready. Amount due $148.20. Payment due by January 8, 2027. Please do not reply.")], {"mail": "Your electricity bill is ready", "x": 1}),
    (None, "Orbit Rewards", [(M, "Can you believe it? Your points expire on December 24. Use them on a new kettle today.")], {"mail": "Your points are about to expire"}),
    (None, "Tom Baker", [(M, "Can you believe that referee?"), (M, "are you kidding me")], {}),
    (["合同|contract"], "赵总", [(M, "合同第三条付款方式要改成 30 天"), (Y, "明白,我明天上午改完发您"), (M, "好的")], {}),
    (None, "Priya Nair", [(M, "Could you look at the invoice?"), (Y, "Fixed and resent just now, wrong PO number"), (M, "perfect")], {}),
    (None, "Grace Kim", [(M, "How are you? Hope the move went well!")], {"mail": "Hello"}),
    (None, "Nova", [(Y, "what should I do before the trip"), (M, "Here is your checklist: 1. Renew your passport 2. Book the hotel by Friday 3. Tell your bank"), (M, "Would you like me to add packing tips?")], {}),
], [
    (["Wednesday|Thursday|周三|周四|time|时间"], "Rachel Adams", [(M, "Are you available for a 45 minute call on Wednesday or Thursday afternoon? Please send me two times that work.")], {"mail": "Interview availability"}),
    (["盘点|count|inventory"], "公司群", [(M, "行政: @所有人 盘点数据周五下班前必须交到共享表格")], {"g": 1}),
    (None, "采购群", [(M, "老陈: @Lily 你能不能把单子发一下?"), (M, "Lily: 马上")], {"g": 1}),
    (["续|lease|租"], "陈房东", [(M, "租约一月底到期,你们续不续?续的话这周五之前告诉我")], {}),
    (None, "小刘", [(M, "你是不是又迟到了哈哈哈"), (M, "笑死")], {}),
    (None, "Weekly Digest", [(M, "What do you think will change in shipping next year? Read our five predictions.")], {"mail": "Five predictions for 2027"}),
    (None, "Amy Chen", [(M, "Lunch at noon?"), (Y, "yes!"), (M, "see you there")], {}),
]]


def build(path: Path, group: list, now: float) -> Store:
    store = Store(path / "t.db", bytes(32))
    for n, (_, who, said, more) in enumerate(group, 1):
        mail = more.get("mail")
        app, title = ("OUTLOOK.EXE", "Inbox - Outlook") if mail else ("Weixin.exe", "微信")
        cid = store.add(ts=now - more.get("days", 0) * 86400 - 5 * 3600 + 60 * n, image_path="", dhash=str(n), app=app, window_title=title,
                        size=(1, 1), text="\n".join([who, *(t for _, t in said)]))
        talks.keep(store, cid, {"k": "mail" if mail else "chat", "f": "outlook" if mail else "wechat", "w": who, "g": more.get("g", 0),
                                "m": [list(m) for m in said], **({"s": mail, "x": more.get("x", 0), "a": 0} if mail else {})})
    for k in range(8):          # some work today, so there is a day to write about
        store.add(ts=now - 600 + 60 * k, image_path="", dhash=f"w{k}", app="WINWORD.EXE", window_title="Quote - Word", size=(1, 1), text=f"Quote draft {k}")
    return store


def here(program: str) -> str:
    """How to start it from this folder: .\\.venv\\Scripts\\python.exe"""
    try:
        path = Path(program).relative_to(Path.cwd())
        return f".{os.sep}{path}"
    except ValueError:
        return program


def main() -> int:
    args = sys.argv[1:]
    model = args.pop(args.index("--model") + 1) if "--model" in args else ""
    chosen = [int(a) for a in args if a != "--model"] or list(range(1, len(GROUPS) + 1))
    cfg = Config()
    diary.FOUND_A_DAY = diary.FOUND_SHOWN = 99
    settings = load_settings(cfg.data_dir)
    if not settings.ai_enabled:
        print("Note: automatic AI is off in the settings of this computer, so \"Found on screen\" stays empty in the app.")
    now, right, wrong = time.time(), 0, 0
    for g in chosen:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = build(Path(tmp), GROUPS[g - 1], now)
            # The same model as the daily update. You started this yourself and it only sends made-up
            # conversations, so it runs with automatic AI off too.
            asker, why = make_asker(cfg, store, relay_model=model or settings.diary_model or "", interactive=True)
            if not asker:
                if settings.ai_provider == "relay" and load_ai_key(cfg.data_dir, RELAY_TOKEN_FILE):
                    print(why)
                else:
                    print("Not signed in on this computer. This opens Google's sign-in in your browser:\n\n"
                          f"    {here(sys.executable)} -m deskmemory login\n\nThen run this again.")
                return 1
            provider = asker.provider
            if asker.auto:
                provider.model = asker.auto["simple"]
            provider.purpose, provider.diary_task = "diary", "day"
            asked = {c["with"] for c in diary.todo_candidates(store, datetime.fromtimestamp(now).strftime("%Y-%m-%d"), now)}
            for attempt in range(3):
                try:
                    diary.summarize(store, provider, datetime.fromtimestamp(now).strftime("%Y-%m-%d"), diary.LANGS.get(settings.ui_lang, "English"))
                    break
                except (ProviderError, ValueError) as e:
                    if getattr(e, "code", None) == 409 and attempt < 2:             # the server allows one update a minute
                        wait = int(float(getattr(e, "retry_after", None) or 60)) + 2
                        print(f"Group {g}: waiting {wait} s, one update a minute")
                        time.sleep(wait)
                        continue
                    print(f"Group {g}: {e}")
                    store.close()
                    return 1
            found = {o["quote"]: o["text"] for o in diary.all_loops(store)["suggestions"]}
            print(f"\nGroup {g} ({getattr(provider, 'model', '?')})")
            for want, who, said, _ in GROUPS[g - 1]:
                got = next((text for quote, text in found.items() if any(quote[:200] == t[:200] for _, t in said)), "")
                ok = (not got) if want is None else bool(got) and all(any(w.lower() in got.lower() for w in one.split("|")) for one in want)
                right, wrong = right + ok, wrong + (not ok)
                note = got or ("left out before the AI" if who not in asked else "left out by the AI")
                print(f"  {'ok   ' if ok else 'WRONG'} {who:<14} {'should be there' if want else 'should not   '}  ->  {note}")
            store.close()
    print(f"\n{right} right, {wrong} wrong")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
