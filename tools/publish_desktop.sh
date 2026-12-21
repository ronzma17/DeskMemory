#!/bin/bash
# From a fresh HTTPS main clone on the signing Mac:
#   bash tools/publish_desktop.sh FULL_SHA
# After manually testing the signed DMG:
#   bash tools/publish_desktop.sh --upload-mac FULL_SHA
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
mode=windows
if [[ "${1:-}" == --upload-mac ]]; then mode=arm64; shift; fi
[[ $# == 1 && "${1:-}" =~ ^[a-f0-9]{40}$ ]] || die "Pass the reviewed full commit SHA, optionally after --upload-mac."
sha=$1
repo=ronzma17/DeskMemory
url=https://github.com/$repo
export GH_HOST=github.com GIT_TERMINAL_PROMPT=0 PYTHONNOUSERSITE=1
unset PYTHONHOME PYTHONPATH
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] || die "Run in a native Apple silicon Terminal."
command -v python3.12 >/dev/null || die "Install Python 3.12 first (brew install python@3.12)."
command -v gh >/dev/null || die "Install GitHub CLI (brew install gh), then run gh auth login."
[[ $(git remote get-url --all origin) == "$url.git" && $(git remote get-url --push --all origin) == "$url.git" ]] ||
    die "Use a fresh clone of $url.git."
gh auth status -h github.com >/dev/null 2>&1 || die "Run gh auth login -h github.com first."
[[ $(gh api "repos/$repo" --jq .permissions.push) == true ]] || die "The current GitHub account cannot push to $repo."
login=$(gh api user --jq .login)
uid=$(gh api user --jq .id)
[[ -n "$login" && "$uid" =~ ^[0-9]+$ ]] || die "Could not identify the publishing account."

# Use gh credentials for this command only. Do not configure a permanent Git helper.
remote_git() { git -c credential.helper= -c 'credential.helper=!gh auth git-credential' -c push.followTags=false "$@"; }
refresh() {
    local changes
    changes=$(git status --porcelain)
    [[ -z "$changes" && $(git branch --show-current) == main ]] || die "Use a clean main checkout."
    remote_git fetch --no-tags origin refs/heads/main:refs/remotes/origin/main
    git merge --ff-only origin/main
    base=$(git rev-parse origin/main)
    [[ $(git rev-parse HEAD) == "$base" ]] && git merge-base --is-ancestor "$sha" "$base" ||
        die "The checkout or reviewed SHA diverged from origin/main."
    [[ $(git rev-parse "$sha:deskmemory/__init__.py") == "$(git rev-parse "$base:deskmemory/__init__.py")" ]] ||
        die "main has another app version. Stop and review it."
}
refresh
version=$(python3.12 - <<'PY'
import tomllib
from deskmemory import __version__
from deskmemory.changelog import CHANGES
with open("pyproject.toml","rb") as src:
    if tomllib.load(src)["project"]["version"] != __version__ or CHANGES[0]["version"] != __version__:
        raise SystemExit("Version and changelog do not match.")
print(__version__)
PY
)
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Expected a stable x.y.z release."
tag=v$version
check_tag() {
    local refs
    refs=$(remote_git ls-remote --tags origin 'refs/tags/v*')
    published=$(python3.12 -c '
import re,sys
tag=sys.argv[1]
refs={ref.removeprefix("refs/tags/"):sha for sha,ref in (s.split() for s in sys.stdin if s.strip())}
for other in refs:
    if re.fullmatch(r"v\d+\.\d+\.\d+",other) and tuple(map(int,other[1:].split(".")))>tuple(map(int,tag[1:].split("."))):
        raise SystemExit(f"Newer release tag {other} exists.")
print(refs.get(tag+"^{}",refs.get(tag,"")))
' "$tag" <<< "$refs")
    if [[ -z "$published" && "${1:-}" == allow-new && "$mode" == windows && "$base" == "$sha" ]]; then
        return 0
    fi
    [[ "$published" == "$sha" ]] || die "Missing or mismatched $tag. No tag will be replaced."
}
check_tag allow-new
if [[ -z "$published" ]]; then
    # Git will reject a concurrently created, different tag.
    remote_git push origin "$sha:refs/tags/$tag"
    check_tag
fi
echo "Checking $url/actions/workflows/release.yml for $tag ($sha)."
until_time=$((SECONDS+2400))
while :; do
    run=$(gh run list -R "$repo" --workflow release.yml --commit "$sha" --event push \
        --json headBranch,status,conclusion,url --jq "map(select(.headBranch==\"$tag\" or .headBranch==null or .headBranch==\"\"))[0] | select(.!=null) | [.status,.conclusion,.url] | join(\" \")")
    if [[ "$run" == "completed success "* ]]; then break; fi
    [[ "$run" != completed* ]] || die "Windows release stopped: $run"
    (( SECONDS < until_time )) || die "Timed out waiting for Windows. Check $url/actions/workflows/release.yml and resume with the same command."
    echo "${run:-Waiting for the tag workflow...}"
    sleep 20
done
[[ $(gh release view "$tag" -R "$repo" --json isDraft,isPrerelease,tagName \
    --jq 'select(.isDraft==false and .isPrerelease==false) | .tagName') == "$tag" ]] || die "No stable public $tag release."

refresh
check_tag
mac="$PWD/dist/signed-$sha"
export DM_DESKTOP_WRAPPER=1
tmp=$(mktemp -d)
stage="$tmp/stage"
git worktree add --detach "$stage" "$sha"
cleanup() {
    git -C "$stage" restore --worktree -- site/config.js
    rm -f "$stage/dist-verified.js"
    git worktree remove "$stage" && rmdir "$tmp"
}
trap cleanup EXIT
if [[ "$mode" == windows ]]; then
    python3.12 "$stage/tools/verify_download.py" windows "$version"
else
    grep -Fq "/releases/download/$tag/DeskMemory-Setup.exe" site/config.js || die "Publish the verified Windows installer first."
    [[ -d "$mac" && $(git -C "$mac" rev-parse HEAD) == "$sha" ]] || die "Missing signed build. Run the first step."
    dmg="$mac/dist/mac-arm64/DeskMemory-$version-macos-arm64.dmg"
    mkdir -p "$stage/dist/mac-arm64"
    cp "$dmg" "$dmg.sha256" "$dmg.checked" "$stage/dist/mac-arm64/"
    bash "$stage/tools/release_mac.sh" --upload
fi

# Only transplant the verified fields, leaving all other current main edits intact.
cp "$stage/site/config.js" "$stage/dist-verified.js"
git -C "$stage" restore --worktree -- site/config.js
refresh
check_tag
git -C "$stage" checkout --detach "$base"
python3.12 - "$stage" "$mode" "$version" <<'PY'
from pathlib import Path
import re,sys
root=Path(sys.argv[1])
path=root/"site/config.js"
content=path.read_text()
verified=(root/"dist-verified.js").read_text()
wanted=tuple(map(int,sys.argv[3].split(".")))
for v in re.findall(r'(?:version: "|/releases/download/v)(\d+\.\d+\.\d+)',content):
    if tuple(map(int,v.split(".")))>wanted:
        raise SystemExit("The website already points to a newer release.")
for field in (["download","beta","version"] if sys.argv[2]=="windows" else ["macDownload"]):
    pattern=rf"^  {field}: [^,\n]+,"
    matches=re.findall(pattern, verified, re.M)
    if len(matches)!=1 or len(re.findall(pattern,content,re.M))!=1:
        raise SystemExit("Unexpected download configuration.")
    content=re.sub(pattern,lambda _:matches[0],content,flags=re.M)
path.write_text(content)
PY
if ! git -C "$stage" diff --quiet -- site/config.js; then
    git -C "$stage" diff -- site/config.js
    git -C "$stage" -c "user.name=$login" -c "user.email=$uid+$login@users.noreply.github.com" \
        commit --only -m "Publish verified $mode download for $tag" -- site/config.js
    next=$(git -C "$stage" rev-parse HEAD)
    [[ $(git -C "$stage" diff --name-only "$base" "$next") == site/config.js ]] || die "Unexpected website changes."
    remote_git push origin "$next:refs/heads/main"
    refresh
fi
echo "Verified $mode download. Check $url/actions/workflows/pages.yml for the website deployment."
if [[ "$mode" == windows ]]; then
    if [[ ! -d "$mac" ]]; then
        mkdir -p dist
        git worktree add --detach "$mac" "$sha"
    fi
    [[ $(git -C "$mac" rev-parse HEAD) == "$sha" ]] || die "Unexpected Mac checkout."
    bash "$mac/tools/release_mac.sh"
    echo "After testing the signed app, run from the main checkout:"
    echo "bash tools/publish_desktop.sh --upload-mac $sha"
fi
