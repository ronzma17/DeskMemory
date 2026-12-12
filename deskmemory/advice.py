"""What suits this computer (12-11): Settings marks the choice that fits it ("Suits your PC"),
from what the PC has (memory, cores, free disk) and how fast it last uploaded. Only where it
differs from the usual default; the user still decides.
"""
from __future__ import annotations

from pathlib import Path

GB = 1000 ** 3
SMALL_RAM = 4.5 * GB        # "4 GB" laptops report a bit under 4 GiB = 4.3e9
FEW_CORES = 2
TIGHT_DISK = 50 * GB        # under this: clean up every 3 days (under retention.LOW_DISK: daily)
SLOW_UP = 512 * 1024        # bytes/s (~4 Mbit/s): upload every 3 hours
MEDIUM_UP = 2 * 1024 * 1024  # (~16 Mbit/s): every hour


def facts(data_dir: Path, store=None) -> dict:
    """{ram, cores, free, disk, up_rate}; 0 where it can't be told."""
    import shutil
    out = {"ram": 0, "cores": 0, "free": 0, "disk": 0, "up_rate": 0}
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
    if store is not None:
        from .cloud import LINE_RATE
        try:
            out["up_rate"] = int(float(store.get_meta(LINE_RATE) or 0))
        except ValueError:
            pass
    return out


def suggest(f: dict) -> dict:
    """{setting: {"value": v, "why": [reason, figure]}} for each setting where this PC is
    better off with something other than the usual default."""
    from .retention import LOW_DISK
    out = {}
    weak = []
    if f.get("ram") and f["ram"] < SMALL_RAM:
        weak = ["ram", f"{f['ram'] / 2 ** 30:.0f} GB"]
    elif f.get("cores") and f["cores"] <= FEW_CORES:
        weak = ["cores", str(f["cores"])]
    if weak:
        out["capture_every"] = {"value": 10, "why": weak}
    free = f.get("free") or 0
    if free and free < LOW_DISK:
        out["every"] = {"value": 1, "why": ["free", f"{free / GB:.0f} GB"]}
    elif free and free < TIGHT_DISK:
        out["every"] = {"value": 3, "why": ["free", f"{free / GB:.0f} GB"]}
    up = f.get("up_rate") or 0
    if up and up < SLOW_UP:
        out["cloud_every_min"] = {"value": 180, "why": ["up", f"{up * 8 / 1e6:.1f} Mbit/s"]}
    elif up and up < MEDIUM_UP:
        out["cloud_every_min"] = {"value": 60, "why": ["up", f"{up * 8 / 1e6:.0f} Mbit/s"]}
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
    tips = suggest(facts(data_dir, store))
    cur = {"capture_every": getattr(s, "capture_every", 5),
           "cloud_every_min": getattr(s, "cloud_every_min", 30) if getattr(s, "cloud_mode", "off") == "convenient" else None}
    defaults = {"capture_every": 5, "cloud_every_min": 30}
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
