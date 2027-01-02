"""Download the packages of the release to try (a draft is fine) and of the public versions to update from.

Needs GH_TOKEN with permission to read drafts. Puts everything in files/<version>/, with GitHub's own answer in release.json.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

repo, mac = os.environ["GITHUB_REPOSITORY"], sys.platform == "darwin"


def gh(path, *more, to=subprocess.PIPE):
    for attempt in range(3):
        done = subprocess.run(["gh", "api", path, *more], stdout=to)
        if not done.returncode:
            return done.stdout
        if to is not subprocess.PIPE:
            to.seek(0)
            to.truncate()
    sys.exit(f"GitHub did not answer: {path}")


def versions():
    """The new one first, then the old ones."""
    clean = lambda x: x.strip().lstrip("v")
    return [clean(os.environ["VERSION"]), *(clean(x) for x in os.environ.get("OLD", "").split(",") if x.strip())]


def main():
    releases = json.loads(gh(f"repos/{repo}/releases?per_page=50"))
    newest = versions()[0]
    store = "store" in os.environ.get("ONLY", "")            # then the older packages for the Microsoft Store as well
    for version in dict.fromkeys(versions()):
        found = [r for r in releases if r["tag_name"] == "v" + version]
        if len(found) != 1:
            sys.exit(f"{len(found)} releases are called v{version}. There are: {[r['tag_name'] for r in releases]}")
        release, folder = found[0], Path("files") / version
        folder.mkdir(parents=True)
        (folder / "release.json").write_text(json.dumps(release), "utf-8")
        print(f"v{version}: {'a draft' if release['draft'] else 'public'}, {len(release['assets'])} files", flush=True)
        for asset in release["assets"]:
            name = asset["name"]
            lock = mac and version == newest and name.endswith("windows-x64.zip")     # the key of extra.bin
            if Path(name).name != name or (".dmg" in name) != mac and not lock or (version != newest and name.endswith(".msix") and not store):
                continue                                     # not for this computer
            with open(folder / name, "wb") as out:
                gh(f"repos/{repo}/releases/assets/{asset['id']}", "-H", "Accept: application/octet-stream", to=out)
            data = (folder / name).read_bytes()
            digest = "sha256:" + hashlib.sha256(data).hexdigest()
            if len(data) != asset["size"] or asset.get("digest") not in (None, digest):
                sys.exit(f"{name} did not arrive whole: {len(data)} of {asset['size']} bytes, {digest}")
            print(f"   {len(data):>11,}  {digest[7:]}  {name}", flush=True)


if __name__ == "__main__":
    main()
