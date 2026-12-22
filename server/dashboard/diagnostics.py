"""Read only anonymous daily counters, without invoking notification or digest code."""
import re
from datetime import datetime, timedelta, timezone

LIMIT = 2000


def _counters(relay, start, stop):
    backend = relay.get_usage()
    if isinstance(backend, relay.Usage):
        # This table is created lazily on the first diagnostic. Use its primary
        # key for the range scan and leave a new installation untouched.
        with backend.lock:
            db = backend.db
            if not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='diagnostics'").fetchone():
                return []
            return db.execute(
                "SELECT id,day,substr(id,length(day)+2),n FROM diagnostics WHERE id>=? AND id<? "
                "ORDER BY id DESC LIMIT ?", (start + ":", stop + ":", LIMIT + 1)).fetchall()

    from google.cloud.firestore_v1.base_query import FieldFilter
    query = (backend.db.collection("diagnostics")
             .where(filter=FieldFilter("date", ">=", start))
             .where(filter=FieldFilter("date", "<", stop))
             .order_by("date", direction="DESCENDING")
             .select(["date", "signature", "n"]).limit(LIMIT + 1))
    counters = []
    for doc in query.stream():
        data = doc.to_dict() or {}
        counters.append((doc.id, data.get("date"), data.get("signature"), data.get("n")))
    return counters


def diagnostic_rows(relay, days):
    """Project a closed set of fields. Exclude legacy overwritten counters and malformed data."""
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(days)]
    counters = _counters(relay, dates[-1], (today + timedelta(days=1)).isoformat())
    rows = []
    for key, day, signature, count in counters[:LIMIT]:
        if (day not in dates or not isinstance(signature, str) or len(signature) > 256
                or key != day + ":" + signature or type(count) is not int or not 0 < count < 2**53):
            continue
        parts = signature.split("-")
        if len(parts) != 5:
            continue
        module, code, system, version, site = parts
        if (module not in relay.DIAG_MODULES or system not in {"Windows", "macOS", "other"}
                or not re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){2}", version)
                or not relay._valid_diag_site(site)):
            continue
        detail = relay._drive_detail(code) if module == "backup" else None
        if not detail and code not in relay.DIAG_CODES:
            continue
        rows.append(dict(date=day, module=module, code="drive" if detail else code,
                         os=system, version=version, site=site, count=count, **(detail or {})))
    return dict(today=dates[0], days=days, rows=rows, truncated=len(counters) > LIMIT)
