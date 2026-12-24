"""What suits this computer (12-11): Settings marks the choice that fits it ("Suits your PC"),
from what the PC has (memory, cores, free disk). Only where it differs from the usual default;
the user still decides.
"""
from __future__ import annotations

from pathlib import Path

GB = 1000 ** 3
SMALL_RAM = 4.5 * GB        # "4 GB" laptops report a bit under 4 GiB = 4.3e9
FEW_CORES = 2


def facts(data_dir: Path) -> dict:
    """{ram, cores, free, disk}; 0 where it can't be told."""
    import shutil
    out = {"ram": 0, "cores": 0, "free": 0, "disk": 0}
    try:
        import psutil
        out["ram"] = int(psutil.virtual_memory().total)
        out["cores"] = int(psutil.cpu_count(logical=False) or psutil.cpu_count() or 0)
    except Exception:
        pass
    try:
        du = shutil.disk_usage(data_dir)
        out["free"], out["disk"] = int(du.free), int(du.total)
    except OSError:
        pass
    return out


def suggest(f: dict) -> dict:
    """{setting: {"value": v, "why": [reason, figure]}} for each setting where this PC is
    better off with something other than the usual default."""
    from .retention import recommended_every
    out = {}
    weak = []
    if f.get("ram") and f["ram"] < SMALL_RAM:
        weak = ["ram", f"{f['ram'] / 2 ** 30:.0f} GB"]
    elif f.get("cores") and f["cores"] <= FEW_CORES:
        weak = ["cores", str(f["cores"])]
    if weak:
        out["capture_every"] = {"value": 10, "why": weak}
    free = f.get("free") or 0
    days = recommended_every(free if free or f.get("disk") else None)
    if days in (1, 3):
        out["every"] = {"value": days, "why": ["free", f"{free / GB:.0f} GB"]}
    return out


TOLD = "pcfit_told"         # meta: the settings we've already suggested (JSON list), each once


def tell(store, data_dir: Path, s, now: float | None = None, after: float = 0) -> list[str]:
    """12-11: one note in the speaker per setting where this PC is better off with another
    choice than the one in use (still the default: the user never picked), once ever per
    setting. The note says why and opens that part of Settings. Returns what was said."""
    import json
    from . import jobs
    try:
        told = set(json.loads(store.get_meta(TOLD) or "[]"))
    except ValueError:
        told = set()
    tips = suggest(facts(data_dir))
    cur = {"capture_every": getattr(s, "capture_every", 5)}
    defaults = {"capture_every": 5}
    said = []
    for k, d in defaults.items():
        tip = tips.get(k)
        if not tip or k in told or cur[k] != d or tip["value"] == d:
            continue
        if jobs.notice(store, "pcfit", [k, str(tip["value"]), *tip["why"]], 0, now, after):
            told.add(k)
            said.append(k)
    if said:
        store.set_meta(TOLD, json.dumps(sorted(told)))
    return said
