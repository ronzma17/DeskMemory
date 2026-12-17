"""Export website release notes up to the version available for download."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from deskmemory.changelog import CHANGES  # noqa: E402
from tools.build_site import version_of  # noqa: E402


def export(site):
    version = version_of(site)
    # App development can be ahead of the public installer. CHANGES is newest first.
    start = next((i for i, entry in enumerate(CHANGES) if entry["version"] == version), None)
    if start is None:
        raise ValueError(f"Missing website changelog entry for configured download {version!r}")
    entries = CHANGES[start:]
    out = site / "changelog.json"
    out.write_text(json.dumps({"version": version, "entries": entries}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"wrote {out} ({len(entries)} versions)")


if __name__ == "__main__":
    export(ROOT / "site")
