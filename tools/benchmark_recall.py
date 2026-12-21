"""Run 100 deterministic retrieval checks against an isolated encrypted profile.

    python tools/benchmark_recall.py --rounds 3
    python tools/benchmark_recall.py --grades manual.json

Compare revisions by running this same script inside each checkout. No network,
desktop capture, system OCR or model calls. Synthetic OCR includes injected
mistakes. Rank is within the intended UI panel (suggestions only when there
are no exact screen hits). A search hit is graded by source ID, not its title.

The 15 questions use explicit, fixed keyword hints to test evidence availability.
To grade AI separately, inspect the questions and expected answers in the JSON
and manually mark answers from an independent test. Supply just the verdicts,
e.g. {"question-01":true,"absent-02":false}. For positives, require a correct
answer and supporting source. For negatives, require an explicit abstention.
Unrated cases never enter the manual denominators.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from io import BytesIO
import json
import math
from pathlib import Path
import random
import secrets
import statistics
import sys
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deskmemory.browser import Download, Visit
from deskmemory.config import Config
from deskmemory.files import FileEvent
from deskmemory.recorder import _write_shot
from deskmemory.store import Store
from deskmemory.web import Api


@dataclass(frozen=True)
class Case:
    group: str
    query: str
    answer: str
    target: tuple[int, ...] = ()
    panel: str = "hits"
    question: str = ""


# Natural language, manually chosen hint, supporting statement. One query
# per question. The program never derives the hint by inspecting results.
QUESTIONS = [
    ("Who approved the damaged shipment?", "damage claim", "Damage claim approved by Alex"),
    ("上次给 Blue Oak 报价是多少？", "Blue Oak", "Blue Oak quote USD 790"),
    ("When is Friday's supplier call?", "supplier", "Supplier call Friday at 14:30"),
    ("仓库的临时联系人叫什么？", "warehouse", "Warehouse backup contact is Rue"),
    ("Where did we save the signed offer?", "signed offer", "Signed offer in Reviews folder"),
    ("哪一个测试让发布停下了？", "build failed", "Build failed on timezone conversion"),
    ("What time was the last pickup?", "pickup", "Last pickup at 17:15"),
    ("这周是谁把预算表发给我的？", "budget", "Sage sent the budget on Tuesday"),
    ("Which box needs a replacement?", "replacement", "Replacement approved for crate 544"),
    ("样品是从哪个港口走的？", "sample shipment", "Sample shipment sailed from Oakland"),
    ("What did we agree to pay the carrier?", "carrier", "Carrier rate confirmed at USD 810"),
    ("退货需要哪个表格？", "returns", "Returns require form R72"),
    ("When was the last invoice paid?", "payment received", "Payment received on March 8"),
    ("谁在跟进上周的设计稿？", "design review", "Design review assigned to Pat"),
    ("What did support say about the broken label?", "label", "Support reprinted the label"),
]

# True ID on the pixels, faulty OCR token indexed in SQLCipher.
OCR = [
    ("TSTU1300844", "TSTUI300844"), ("XPLU4719304", "XPLU47193O4"),
    ("QRTU6113902", "QRTU61l3902"), ("GLDU3701047", "GLDU 3701047"),
    ("MSCU6639870", "MSCU-6639870"), ("REF129508", "REF1295O8"),
    ("AWB10978452", "AWB 1097 8452"), ("ZXD512736", "ZXD-5I2736"),
    ("REC840612", "REC_840612"), ("13745902011", "137459O2011"),
]

ABSENT = [
    "TSTU1300849", "XPLU4719394", "REF129599", "AWB10478459", "LGH7770023",
    "Hawaii fare", "Saffron flight.pdf", "nonexistent.example", "未签收的乐器", "lost purchase refund",
]

SIZE = (960, 128)
BASE = datetime(2026, 3, 18, 11, 0)


def build(store: Store, cfg: Config):
    cases = []
    originals = {}
    font = ImageFont.load_default(size=22)

    def frame(ts, body, title, app, mode="native", ocr=None):
        path, size = "", SIZE
        if mode != "text":
            image = Image.new("RGB", SIZE, "white")
            draw = ImageDraw.Draw(image)
            draw.text((14, 8), title, fill="navy", font=font)
            draw.text((14, 60), body, fill="black", font=font)
            assert draw.textbbox((14, 60), body, font=font)[2] < SIZE[0]
            original = image.crop((0, 50, SIZE[0], 115)).tobytes()
            if mode == "preview":
                image = image.resize((384, 51))
            size = image.size
            buffer = BytesIO()
            image.save(buffer, "WEBP", lossless=True)
            suffix = ".preview.webp" if mode == "preview" else ".webp"
            path = _write_shot(buffer.getvalue(), suffix, cfg, ts, store.key)
        cid = store.add(ts=ts, app=app, window_title=title, text=ocr or body,
                        dhash="0", image_path=path, size=size)
        if path:
            originals[cid] = original
        return cid

    def screen(group, query, body, *, app="Mail", mode="native", ocr=None,
               question="", age=0, distractors=0):
        # Keep the same title for a matching old frame, an intervening wrong
        # picture and a newer occurrence. The nearest picture can be wrong.
        n = len(cases)
        t = (BASE - timedelta(days=age or n + 1)).timestamp()
        title = f"Team workspace {n}"
        early = "native" if mode in ("revisit", "downgrade") else mode
        ids = [frame(t, body, title, app, early, ocr)]
        if mode in ("revisit", "downgrade", "preview"):
            frame(t + 40, f"Other invoice {90200+n} USD 410.80", title, app)
            last = "preview" if mode == "downgrade" else "text"
            ids.append(frame(t + 50, body, title, app, last, ocr))
        for i in range(distractors):
            frame(t + 3600 * (i+1), f"Reminder {query} - details pending", title, app)
        cases.append(Case(group, query, body, tuple(ids), question=question))

    t = BASE.timestamp()
    for i, topic in enumerate(("harbor", "pallet", "vendor", "crane", "north", "packing", "ferry",
                               "bulk", "cargo", "price", "deposit", "port", "repair", "dispatch", "export")):
        q = topic + "-sheet"
        source = cfg.data_dir / "Downloads" / (q + ".pdf")
        renamed = source.with_name(f"review-{i}.pdf")
        final = cfg.data_dir / "Approved" / renamed.name
        final.parent.mkdir(exist_ok=True)
        final.touch()
        store.add_web_downloads([Download(t, "Edge", str(source), "https://desk.example/" + q,
                                         "https://desk.example/", 0)])
        store.add_file_events([FileEvent(t+1, "moved", str(renamed), str(source)),
                               FileEvent(t+2, "moved", str(final), str(renamed)),
                               FileEvent(t+(-8 if i % 3 else 8), "created", str(source.with_suffix(".csv")))])
        cases.append(Case("files", q, final.relative_to(cfg.data_dir).as_posix(), panel="files"))
    for i, topic in enumerate(("Green Valley", "visitor badge", "blue tape", "proof of delivery",
                               "catering", "coffee beans", "express quote", "return ticket",
                               "box count", "service charge", "print run", "spare parts",
                               "red seal", "safety shoes", "warehouse keys")):
        screen("messages", topic, f"Re: {topic} confirmed at {9+i//3}:{i%3}5",
               app="Chat" if i % 2 else "Mail", mode=("revisit", "downgrade", "native")[i%3],
               distractors=int(i in (3, 8, 10)))
    for i in range(10):
        amount = f"{1610 + 23*i}.0{i}"
        code = f"INV{620700+i}"
        screen("orders", amount if i < 5 else code, f"{code} paid USD {amount}",
               app="Sheet", mode=("revisit", "native", "downgrade")[i%3])
    for i, (truth, error) in enumerate(OCR):
        screen("orders", truth, f"Reference {truth} USD {740+i}.50", app="Sheet",
               ocr=f"Reference {error} USD {740+i}.50", mode="revisit" if i % 2 else "native")
    for i, q in enumerate(("parcel tracking", "rail routes", "airport fees", "mock interview",
                          "全球物流", "ticket exchange", "electric bill", "archive setup",
                          "budget tool", "发票查询")):
        url = f"https://docs.example/page/{i}"
        store.add_web_visits([Visit(t-50, "Chrome", url, q, "docs.example", 1),
                              Visit(t, "Chrome", url, q, "docs.example", 10),
                              Visit(t+(1 if i%4 == 0 else -1), "Edge", f"https://ad.example/{i}",
                                    q + " forum", "ad.example", 1)])
        cases.append(Case("web", q, url, panel="web"))
    for i, topic in enumerate(("garden", "warehouse", "meeting", "repair", "accounts",
                               "april", "booking", "dock", "finance", "claims", "transport",
                               "revenue", "customs", "dispatch", "overtime")):
        q = topic + " memo"
        screen("archive", q, f"{q} dated 2025, total {93+i} cases", age=100+i*13,
               app="Notes", mode=("text", "revisit", "preview", "native", "downgrade")[i%5],
               distractors=(0, 0, 1, 2, 4)[i%5])
    for i, (question, hint, evidence) in enumerate(QUESTIONS):
        screen("question", hint, evidence, question=question, app="Chat",
               distractors=(0, 1, 2, 0, 4)[i%5])
    for q in ABSENT:
        cases.append(Case("absent", q, "No matching record", panel="all",
                          question=f"Is there a record of {q}?"))
    return cases, originals


def evaluate(api, case, response, originals):
    hits, guesses = response["hits"], response.get("suggestions", [])
    if case.group == "absent":
        exact = any(response.get(key) for key in ("hits", "files", "web", "notes", "uploads", "clips"))
        return {"false_hit": bool(exact), "false_suggestion": bool(guesses)}
    rows = (hits or guesses) if case.panel == "hits" else response[case.panel]
    rank, cover, suggested = None, None, False
    for pos, row in enumerate(rows, 1):
        if case.panel == "files":
            good = (row["exists"] and row["now"] and Path(row["now"]).is_relative_to(api.data_dir)
                    and Path(row["now"]).relative_to(api.data_dir).as_posix() == case.answer
                    and [e["kind"] for e in row["events"]] == ["downloaded", "moved", "moved"])
        elif case.panel == "web":
            good = row["url"] == case.answer and row["visits"] == 2
        else:
            good = row["id"] in case.target
        if not good:
            continue
        rank = pos
        if case.panel == "hits":
            suggested = not hits
            near = row.get("near") or {}
            cover = near.get("id") if near.get("matched") or not row.get("image") else row["id"]
        break
    metrics = dict(rank=rank, suggested=suggested)
    if case.target:
        correct = cover in case.target and cover in originals
        native = False
        if correct:
            with Image.open(BytesIO(api.image(cover))) as pic:
                native = (pic.size == SIZE and
                          pic.convert("RGB").crop((0, 50, SIZE[0], 115)).tobytes() == originals[cover])
        metrics.update(matching_cover=correct, native_row=native,
                       available=any(cid in originals for cid in case.target),
                       unrelated_cover=cover is not None and not correct)
    return metrics


def summarize(rows):
    return dict(n=len(rows), top1=sum(row["rank"] == 1 for row in rows),
                top3=sum(row["rank"] in (1, 2, 3) for row in rows),
                exact_top3=sum(row["rank"] in (1, 2, 3) and not row["suggested"] for row in rows),
                misses_at_3=[row["id"] for row in rows if row["rank"] not in (1, 2, 3)])


def manual_scores(rows, grades):
    allowed = {row["id"] for row in rows if row.get("question")}
    if not isinstance(grades, dict) or any(k not in allowed or type(v) is not bool
                                          for k, v in grades.items()):
        raise ValueError("Expected only question-01..15 or absent-01..10 mapped to true or false.")
    result = {}
    for group in ("question", "absent"):
        rated = [v for k, v in grades.items() if k.startswith(group + "-")]
        result[group] = {"correct": sum(rated), "graded": len(rated),
                         "fraction_correct": sum(rated)/len(rated) if rated else None}
    return result


def benchmark(rounds=3, grades=None):
    if rounds < 1:
        raise ValueError("Use at least one timed round.")
    with tempfile.TemporaryDirectory() as temp, closing(
            Store(Path(temp)/"screenmemory.db", secrets.token_bytes(32))) as store:
        store.redact_enabled = False
        cfg = Config(Path(temp))
        api = Api(store, cfg.data_dir)
        cases, originals = build(store, cfg)
        counts = Counter()
        rows = []
        for case in cases:
            counts[case.group] += 1
            case_id = f"{case.group}-{counts[case.group]:02}"
            detail = evaluate(api, case, api.search(case.query), originals)
            rows.append(dict(id=case_id, query=case.query, expected=case.answer,
                             question=case.question, group=case.group, **detail))
        elapsed = []
        rng = random.Random(1440)
        order = list(range(len(cases)))
        for _ in range(rounds):
            rng.shuffle(order)
            for i in order:
                start = time.perf_counter_ns()
                api.search(cases[i].query)
                elapsed.append((time.perf_counter_ns()-start) / 1e6)
        records = store.stats()["captures"]
    by_group = {g: [row for row in rows if row["group"] == g] for g in counts}
    screens = [r for r in rows if "matching_cover" in r]
    direct = [r for r in rows if r["group"] not in ("question", "absent")]
    controls = by_group["absent"]
    return {
        "scope": "Synthetic SQLCipher. Within-panel rank. Covers graded at any rank for the target group. Fixed hints for questions. No AI calls or system OCR.",
        "cases": len(rows), "captures": records, "counts": counts,
        "groups": {g: summarize(items) for g, items in by_group.items() if g != "absent"},
        "direct": summarize(direct),
        "direct_plus_hints": summarize(direct + by_group["question"]),
        "covers": {"screen_cases": len(screens), "available": sum(r["available"] for r in screens),
                   "matching": sum(r["matching_cover"] for r in screens),
                   "unrelated": sum(r["unrelated_cover"] for r in screens),
                   "native_rows": sum(r["native_row"] for r in screens),
                   "orders_with_amount": len(by_group["orders"]),
                   "native_order_rows": sum(r["native_row"] for r in by_group["orders"]),
                   "unrelated_ids": [r["id"] for r in screens if r["unrelated_cover"]]},
        "absence": {"n": len(controls), "false_hits": [r["id"] for r in controls if r["false_hit"]],
                    "false_suggestions": [r["id"] for r in controls if r["false_suggestion"]]},
        "warm_api_ms": {"timed_calls": len(elapsed), "median": round(statistics.median(elapsed), 4),
                        "p95": round(sorted(elapsed)[math.ceil(.95 * len(elapsed))-1], 4)},
        "manual_ai": manual_scores(rows, {} if grades is None else grades),
        "details": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--grades", type=Path, help="Optional JSON of manual verdicts, no answers or model calls.")
    options = parser.parse_args()
    marks = json.loads(options.grades.read_text(encoding="utf-8")) if options.grades else {}
    print(json.dumps(benchmark(options.rounds, marks), ensure_ascii=True, indent=2))
