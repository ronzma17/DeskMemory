"""Additional synthetic clocks to compare revisions from the repository root.

No screen access, keyboard hooks, user records or system OCR. Each phase counts
once per task. Input age on an active poll is either 0.1 seconds (as in the
main replay) or a uniform fraction of a second. Run the same file from both
checkouts. The outputs are directly comparable for the same profile and age.
"""
from pathlib import Path
from random import Random
import json
import sys

sys.path.insert(0, str(Path.cwd()))
from deskmemory.timing import SmartTiming

PROFILES = {
    "standard": [
        ("load", 1, 3), ("reply", 2, 6), ("typing", 1, 20), ("draft", 2, 8),
        ("scroll", 1, 8), ("final", 2, 5), ("sent", 1, 5), ("read", 3, 18),
    ],
    "short_confirmation": [
        ("load", 1, 4), ("reply", 2, 8), ("typing", 1, 24), ("draft", 1, 10),
        ("scroll", 1, 8), ("final", 2, 7), ("sent", 1, 3), ("read", 3, 20),
    ],
    "no_review": [
        ("load", 1, 6), ("reply", 2, 6), ("typing", 1, 30), ("draft", 2, 4),
        ("sent", 1, 6), ("read", 1, 9),
    ],
    "repeated_edits": [
        ("load", 1, 4), ("reply", 3, 6), ("typing", 1, 12), ("draft", 2, 8),
        ("typing", 1, 12), ("draft2", 2, 8), ("typing", 1, 12), ("draft3", 2, 8),
        ("typing", 1, 12), ("draft4", 2, 8), ("sent", 1, 4), ("read", 3, 16),
    ],
    "scroll_only": [
        ("scroll", 1, 5), ("page1", 2, 7), ("scroll", 1, 5), ("page2", 2, 7),
        ("scroll", 1, 5), ("page3", 2, 7), ("scroll", 1, 5), ("page4", 2, 7),
    ],
}
TRANSIENT = {"load", "typing", "scroll"}


def replay(profile, jitter, offset=892):
    phases = PROFILES[profile]
    total = probes = moving = 0
    seen = set()
    for seed in range(offset, offset + 12):
        rng = Random(seed)
        last, t, idle = -1e9, 0, 90.
        timer = SmartTiming(idle=lambda: idle)
        for task in range(100):
            for phase, low, high in phases:
                total += phase not in TRANSIENT
                for step in range(rng.randint(low, high)):
                    switch = task > 0 and phase == "load" and step == 0
                    active = switch or phase in ("typing", "scroll") or (phase == "sent" and step == 0)
                    idle = (rng.random() if jitter else .1) if active else idle + 1
                    if timer.due(t, last, 5, switched=switch, changed=switch, new_app=switch):
                        last = t
                        probes += 1
                        if phase in TRANSIENT:
                            moving += 1
                        else:
                            seen.add((seed, task, phase))
                        if phase == "load":
                            timer.observe(t, "Loading...")
                    t += 1
    by_phase = {phase: sum(hit[-1] == phase for hit in seen)
                for phase, _, _ in phases if phase not in TRANSIENT}
    return dict(profile=profile, random_input_age=jitter, tasks=1200,
                seeds=[offset, offset + 11], useful_phases=total, useful_phases_seen=len(seen),
                useful_fraction=len(seen) / total, by_phase=by_phase,
                due_probes=probes, transient_probes=moving)


if __name__ == "__main__":
    print(json.dumps([replay(p, jitter) for p in PROFILES for jitter in (False, True)], indent=2))
