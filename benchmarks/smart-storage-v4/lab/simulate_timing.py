"""Reproduce tests/test_smart_timing.py without accessing a live screen."""
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path.cwd()))
from deskmemory.timing import SmartTiming

phases = [("load", 1, 3), ("reply", 2, 6), ("typing", 1, 20), ("draft", 2, 8),
          ("scroll", 1, 8), ("final", 2, 5), ("sent", 1, 5), ("reading", 3, 18)]
transient = {"load", "typing", "scroll"}

def replay(smart):
    ticks = probes = interim = 0
    seen = set()
    for seed in range(20):
        rng = random.Random(seed)
        last = -1e9
        t = 0
        idle = 90.
        timer = SmartTiming(idle=lambda: idle)
        for task in range(120):
            for phase, low, high in phases:
                for step in range(rng.randint(low, high)):
                    switched = task > 0 and phase == "load" and step == 0
                    active = switched or phase in ("typing", "scroll") or (phase == "sent" and step == 0)
                    idle = .1 if active else idle + 1
                    due = switched or t - last >= 5
                    if smart:
                        due = timer.due(t, last, 5, switched=switched, changed=switched, new_app=switched)
                    if due:
                        last = t
                        probes += 1
                        if phase in transient:
                            interim += 1
                        else:
                            seen.add((seed, task, phase))
                        if smart and phase == "load":
                            timer.observe(t, "Loading...")
                    t += 1
        ticks += t
    return ticks, probes, interim, seen

ticks, probes, interim, old = replay(False)
length, attempts, moving, new = replay(True)

assert ticks == length
def stats(count, transient, seen):
    return dict(due_probes=count, transient_probes=transient,
                useful_phases_seen=len(seen), useful_fraction=len(seen)/12000,
                by_phase={s:sum(p[-1]==s for p in seen) for s,_,_ in phases if s not in ("load","typing","scroll")})

print(json.dumps(dict(tasks=2400, useful_phases=12000, seconds_observed=ticks,
                      previous=stats(probes, interim, old), current=stats(attempts, moving, new)), indent=2))
