"""Grade the Q&A on YOUR real memory with questions whose answers you know.

    python tools/ask_eval.py --init              # write a question file to fill in
    python tools/ask_eval.py --label base --no-dates   # baseline: search has no date range
    python tools/ask_eval.py --label dates             # with the date range (11-25)
    python tools/ask_eval.py --compare base dates      # side by side

The question file and the results hold real company text, so they live NEXT TO the
repo (..\\ask_eval.json, ..\\ask_eval_results\\), never inside it.

Each question:
    "q":      the question, as you'd type it
    "expect": words that MUST all be in a good answer (IDs, names; case ignored)
    "any":    optional: at least one of these must be in it
    "reject": optional: words that must NOT be in it (e.g. a wrong container number)
    "kind":   lookup / time / count / file / web / none (for the summary)
A question with no expect/any is not graded (marked "?"): read the answer yourself.
"today" at the top fixes the date, so "last week" means the same week in every run.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from screenmemory.__main__ import make_asker  # noqa: E402
from screenmemory.ask import ProviderError  # noqa: E402
from screenmemory.config import Config  # noqa: E402
from screenmemory.store import Store  # noqa: E402

QFILE = ROOT.parent / "ask_eval.json"
RESULTS = ROOT.parent / "ask_eval_results"

TEMPLATE = {
    "today": "2026-11-25 Wednesday",
    "questions": [
        {"kind": "lookup", "q": "ZIMUSNH22830962 对应的 HBL 是哪个？船名是什么？", "expect": ["wa26100016", "JASPER"]},
        {"kind": "lookup", "q": "（填一个你知道的柜号）是哪个客户的？", "expect": []},
        {"kind": "lookup", "q": "（填一个提单号）从哪个港口出发、到哪个港口？", "expect": []},
        {"kind": "lookup", "q": "（填一个客户名）最近那票货的柜号是什么？", "expect": []},
        {"kind": "lookup", "q": "（某个邮件主题/人名）那封邮件说了什么？", "expect": []},
        {"kind": "time", "q": "上周在 GoFreight 里看过哪些 ZIMU 开头的提单？", "expect": [], "reject": []},
        {"kind": "time", "q": "昨天我主要在处理哪几票货？", "expect": []},
        {"kind": "time", "q": "这周一我看过哪些 CMAU 开头的柜子？", "expect": []},
        {"kind": "time", "q": "11 月 18 号下午我在看什么？", "expect": []},
        {"kind": "time", "q": "上周哪天看过（某个客户）的单子？", "expect": []},
        {"kind": "count", "q": "上周一共看过几个不同的 ZIMU 提单号？", "expect": []},
        {"kind": "count", "q": "这周有多少个 CMAU 开头的柜子？", "expect": []},
        {"kind": "count", "q": "（某客户）这个月一共有几票？", "expect": []},
        {"kind": "file", "q": "（某个文件名的一部分）那个文件现在在哪个文件夹？", "expect": []},
        {"kind": "file", "q": "上周下载的提单 PDF 有哪些？", "expect": []},
        {"kind": "web", "q": "我上次查（某船公司）船期是在哪个网站？", "expect": []},
        {"kind": "web", "q": "（某个网站）我最近一次打开是什么时候？", "expect": []},
        {"kind": "lookup", "q": "（填一个订舱号 booking no.）是哪条船、什么时候开？", "expect": []},
        {"kind": "none", "q": "我有没有看过柜号 ABCD1234567？", "any": ["没有", "没找到", "未找到", "no "]},
        {"kind": "none", "q": "上个月去夏威夷的机票是多少钱？", "any": ["没有", "没找到", "未找到", "no "]},
    ],
}


def grade(text: str, q: dict) -> str:
    t = text.lower()
    expect, any_, reject = q.get("expect") or [], q.get("any") or [], q.get("reject") or []
    if not expect and not any_ and not reject:
        return "?"
    ok = all(w.lower() in t for w in expect)
    ok &= (not any_) or any(w.lower() in t for w in any_)
    ok &= not any(w.lower() in t for w in reject)
    return "PASS" if ok else "FAIL"


def run(label: str, dates: bool, only: set[int] | None) -> int:
    data = json.loads(QFILE.read_text(encoding="utf-8"))
    cfg = Config()
    store = Store(cfg.db_path)
    asker, why = make_asker(cfg, store, dates=dates)
    if not asker:
        print(why)
        return 1
    print(f"Model {asker.provider.model}, date range {'ON' if dates else 'OFF'},"
          f" today = {data['today']}\n")
    out = []
    for n, q in enumerate(data["questions"], 1):
        if only and n not in only:
            continue
        if "（" in q["q"]:
            print(f"{n:>2}  skipped: fill in the question first")
            continue
        t0 = time.perf_counter()
        try:
            a = asker.ask(q["q"], today=data["today"])
            text, steps, sent = a.text, a.steps, sum(len(x["text"]) for x in a.sent)
        except ProviderError as e:
            text, steps, sent = f"ERROR {e}", 0, 0
        secs = time.perf_counter() - t0
        g = grade(text, q) if not text.startswith("ERROR") else "ERROR"
        out.append({"n": n, "kind": q.get("kind", ""), "q": q["q"], "grade": g, "secs": round(secs, 1),
                    "steps": steps, "chars_sent": sent, "answer": text})
        print(f"{n:>2} {g:5} {secs:5.1f}s {steps} steps {sent:>6,} chars  {q['q'][:40]}")
        if g in ("FAIL", "?"):
            print("      " + text.replace("\n", "\n      ")[:600])
    store.close()
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{label}-{datetime.now():%Y%m%d-%H%M}.json"
    path.write_text(json.dumps({"label": label, "dates": dates, "today": data["today"],
                                "model": asker.provider.model, "results": out},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    summary(out)
    print(f"\nSaved {path}")
    return 0


def summary(out: list[dict]) -> None:
    graded = [r for r in out if r["grade"] in ("PASS", "FAIL", "ERROR")]
    p = sum(r["grade"] == "PASS" for r in graded)
    print(f"\nPASS {p}/{len(graded)} graded ({sum(r['grade'] == '?' for r in out)} not graded)")
    kinds = sorted({r["kind"] for r in graded})
    print("  " + "   ".join(f"{k} {sum(r['grade'] == 'PASS' for r in graded if r['kind'] == k)}"
                           f"/{sum(1 for r in graded if r['kind'] == k)}" for k in kinds))
    if out:
        print(f"  median {statistics.median(r['secs'] for r in out):.1f} s,"
              f" {statistics.median(r['steps'] for r in out):.0f} steps,"
              f" {statistics.median(r['chars_sent'] for r in out):,.0f} chars sent")


def latest(label: str) -> dict:
    files = sorted(RESULTS.glob(f"{label}-*.json"))
    if not files:
        raise SystemExit(f"no results for '{label}' in {RESULTS}")
    return json.loads(files[-1].read_text(encoding="utf-8"))


def compare(a: str, b: str) -> int:
    A, B = latest(a), latest(b)
    rb = {r["n"]: r for r in B["results"]}
    print(f"{'':3} {a:>8} {b:>8}")
    for r in A["results"]:
        o = rb.get(r["n"])
        if o:
            mark = "  <- better" if (r["grade"], o["grade"]) == ("FAIL", "PASS") else (
                   "  <- worse" if (r["grade"], o["grade"]) == ("PASS", "FAIL") else "")
            print(f"{r['n']:>3} {r['grade']:>8} {o['grade']:>8}  {r['q'][:40]}{mark}")
    for label, X in ((a, A), (b, B)):
        print(f"\n[{label}]", end="")
        summary(X["results"])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--label", default="run")
    ap.add_argument("--no-dates", action="store_true", help="baseline: no date range in search")
    ap.add_argument("--only", help="e.g. 1,6,11")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    args = ap.parse_args()
    if args.init:
        if QFILE.exists():
            print(f"{QFILE} already exists (not overwritten).")
            return 1
        QFILE.write_text(json.dumps(TEMPLATE, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Wrote {QFILE}. Fill in the （...） questions and their expect words.")
        return 0
    if args.compare:
        return compare(*args.compare)
    only = {int(x) for x in args.only.split(",")} if args.only else None
    return run(args.label, not args.no_dates, only)


if __name__ == "__main__":
    raise SystemExit(main())
