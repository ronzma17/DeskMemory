"""Write site/changelog.json from deskmemory/changelog.py (12-08), so the website's
"What's new" page shows exactly what the app shows. The website workflow runs this
before publishing; run it by hand to preview the site locally:
    python tools/export_changelog.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from deskmemory import __version__  # noqa: E402
from deskmemory.changelog import CHANGES  # noqa: E402

out = ROOT / "site" / "changelog.json"
out.write_text(json.dumps({"version": __version__, "entries": CHANGES}, ensure_ascii=False, indent=1),
               encoding="utf-8")
print(f"wrote {out} ({len(CHANGES)} versions)")
