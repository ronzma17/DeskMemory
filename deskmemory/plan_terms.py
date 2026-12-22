"""Stage the same new allowance text in desktop builds and the later Pages release.

The live website still serves the older relay. Once that relay is ready,
run python -m deskmemory.plan_terms --prepare-site and review site/plans.js.
This command does not publish anything.
"""
from __future__ import annotations

import argparse
from pathlib import Path


CHANGES = (
    ("8/day for 30 days", "Up to 2/day for 30 days"),
    ("Up to 30/day", "Up to 6/day"),
    ("Up to 50/day", "Up to 12/day"),
    ("前 30 天每天 8 次", "前 30 天每天最多 2 次"),
    ("每天最多 30 次", "每天最多 6 次"),
    ("每天最多 50 次", "每天最多 12 次"),
    ("A larger model or longer input can use up the budget before the run limit.",
     "Long inputs can exhaust the budget sooner. Existing gifts and renewals keep their limits. "
     "Switching plans or billing cycles applies the new limits."),
    ("模型越大、内容越多，越可能先用完预算。",
     "内容越多，越可能先用完预算。已领取的礼包和原套餐续费保留原额度，换套餐或更改付费周期后按新额度执行。"),
    ("模型越大、內容越多，越可能先用完預算。",
     "內容越多，越可能先用完預算。已領取的禮包和原方案續訂保留原額度，變更方案或付款週期後適用新額度。"),
    ("Extra Credits.</b> Pro", "Extra Credits.</b> One-time purchases. Pro"),
    ("可加购 3,000", "可一次性加购 3,000"),
    ("可加購 3,000", "可一次性加購 3,000"),
)


def plan_copy(script: str) -> str:
    for old, new in CHANGES:
        script = script.replace(old, new)
    return script


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare-site", action="store_true", required=True)
    parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "site" / "plans.js"
    proposed = plan_copy(path.read_text(encoding="utf-8"))
    if any(new not in proposed for _, new in CHANGES):
        raise SystemExit("Plans text has changed. Review the comparison rows and notes manually.")
    path.write_text(proposed, encoding="utf-8")
