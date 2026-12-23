#!/bin/bash
# DeskMemory 1.0.3, Apple silicon only. The build, signing, verification and
# non-overwriting upload use the existing scripts from the published tag.
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH" GH_HOST=github.com GIT_TERMINAL_PROMPT=0
export PYTHONNOUSERSITE=1 DM_DESKTOP_WRAPPER=1
unset PYTHONPATH PYTHONHOME DESKMEMORY_PAIR_TEST
repo=ronzma17/DeskMemory
url="https://github.com/$repo.git"
sha=deec678fb4f78b2c8c27ed53f454eee47f7ee275
tag=v1.0.3
file=DeskMemory-1.0.3-macos-arm64.dmg
windows=919b382f3920a69c52ccb1c10260a9957463c925
both=94c60ef28669c15bfdd321819117ebfa7e4e6009
config="repos/$repo/contents/site/config.js"
root="$HOME/DeskMemory-Release-1.0.3"
code="$root/mac"
die() { printf '%s\n' "$*" >&2; exit 1; }
say() { printf '\n%s\n' "$*"; }

[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || die '请使用 Apple 芯片 Mac 的原生终端。'
os=$(sw_vers -productVersion)
[[ "${os%%.*}" -ge 14 ]] || die '需要 macOS 14 或更高版本。'
mkdir -p -m 700 "$root"
cd "$root"
work=$(mktemp -d "$root/check.XXXXXX")
stage="$work/upload"
cleanup() {
    rm -f "$work/gh" "$work/gh.zip"
    if [[ -f "$stage/.git" ]]; then
        git -C "$stage" restore --worktree -- site/config.js || return 1
        git -C "$code" worktree remove "$stage" || return 1
    fi
    rm -f "$work/original.js" "$work/next.js" "$work/live.js" "$work/home.html"
    rmdir "$work" 2>/dev/null || true
}
trap cleanup EXIT
# Use only this process's PATH. Nothing in the shared Homebrew tree is changed.
export HOMEBREW_NO_AUTO_UPDATE=1
if ! command -v python3.12 >/dev/null; then
    for dir in /opt/homebrew/opt/python@3.12/bin /Library/Frameworks/Python.framework/Versions/3.12/bin "$HOME/DeskMemory/.venv/bin"; do
        if [[ -x "$dir/python3.12" ]]; then
            export PATH="$dir:$PATH"
            break
        fi
    done
fi
command -v python3.12 >/dev/null || die '未找到 Python 3.12，请检查之前打包时使用的 Python 路径。'
# If the shared brew metadata cache is read-only, use the installed headers directly.
if [[ -d /opt/homebrew/opt/sqlcipher/include && ! -w /opt/homebrew/var/homebrew/locks ]]; then
    prefix=/opt/homebrew/opt/sqlcipher
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher ${CFLAGS:-}"
    export LDFLAGS="-L$prefix/lib ${LDFLAGS:-}"
    export PKG_CONFIG_PATH="$prefix/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
fi
if ! command -v gh >/dev/null; then
    say '本机未找到 gh，临时下载 GitHub 官方 Apple 芯片版并校验。'
    curl -fsSL --retry 3 --proto '=https' --proto-redir '=https' \
        'https://github.com/cli/cli/releases/download/v2.108.0/gh_2.108.0_macOS_arm64.zip' -o "$work/gh.zip"
    python3.12 -I - "$work" <<'PY'
import hashlib, os, sys, zipfile
from pathlib import Path, PurePosixPath
folder = Path(sys.argv[1])
archive = folder / "gh.zip"
if hashlib.sha256(archive.read_bytes()).hexdigest() != "1d64e18a3b08c9c22109179b4c7e71efee59851afdcf36a67f0dbedbb77dc509":
    raise SystemExit("GitHub CLI 下载校验失败，未运行。")
with zipfile.ZipFile(archive) as z:
    binary, = (p for p in z.namelist() if PurePosixPath(p).parts[-2:] == ("bin", "gh"))
    with (folder / "gh").open("xb") as f:
        f.write(z.read(binary))
    os.chmod(folder / "gh", 0o700)
PY
    export PATH="$work:$PATH"
    gh --version
fi
gh auth status -h github.com >/dev/null 2>&1 || gh auth login --hostname github.com --web </dev/tty
[[ "$(gh api "repos/$repo" --jq .permissions.push)" == true ]] || die '当前 GitHub 账号没有发布权限。'
public_state() {
    [[ "$(gh api "repos/$repo/git/ref/tags/$tag" --jq .object.sha)" == "$sha" ]] || die '正式版本标签和已核对的提交不一致。'
    [[ "$(gh api "repos/$repo/releases/latest" --jq .tag_name)" == "$tag" ]] || die '最新正式版已变化，已停止。'
    gh api -H 'Accept: application/vnd.github.raw+json' "$config?ref=main" > "$work/original.js"
    current=$(git hash-object "$work/original.js")
    [[ "$current" == "$windows" || "$current" == "$both" ]] || die '官网配置已变化，未覆盖。'
}
check_live() {
    say '等待官网显示 Windows 和 Mac 1.0.3 下载。'
    local limit=$((SECONDS+600))
    while (( SECONDS < limit )); do
        if curl -fsSL --max-time 20 "https://mydeskmemory.com/config.js?v=1bf59ae70ce1" -o "$work/live.js" &&
           [[ "$(git hash-object "$work/live.js")" == "$both" ]] &&
           curl -fsSL --max-time 20 "https://mydeskmemory.com/?release=1.0.3-mac-$SECONDS" -o "$work/home.html" &&
           grep -Fq 'config.js?v=1bf59ae70ce1' "$work/home.html"; then
            say '已核对官网。Windows 和 Apple 芯片 Mac 均已更新到 1.0.3。'
            return 0
        fi
        sleep 15
    done
    die '已提交官网下载地址，尚未验证网页更新。请检查 GitHub Actions 的 website，或重跑同一命令。'
}
# Permit an early start while the Windows build and website handoff are still running.
say '检查 Windows 正式版、版本标签和官网配置。'
deadline=$((SECONDS+1800))
notified=0
while :; do
    latest=$(gh api "repos/$repo/releases/latest" --jq .tag_name)
    [[ "$latest" == "$tag" || "$latest" == v1.0.2 ]] || die '最新正式版已变化，已停止。'
    state=$(gh api "$config?ref=main" --jq .sha)
    if [[ "$state" == "$windows" || "$state" == "$both" ]]; then
        if [[ "$latest" == "$tag" ]]; then break; fi
    elif [[ "$state" != 1b4fcf5e5e8d042f46f2ca6dda110b4dd85b516b ]]; then
        die '官网下载设置有其他变动，已停止。'
    fi
    (( SECONDS < deadline )) || die 'Windows 1.0.3 或官网还没准备好，未上传。可以稍后重跑本命令。'
    if [[ $notified == 0 ]]; then
        say '正在等 Windows 1.0.3 发布并更新官网。请保持联网和开盖，准备好后会自动继续。'
        notified=1
    fi
    sleep 20
done
public_state
if [[ "$current" == "$both" ]]; then
    check_live
    exit 0
fi
for tool in notarytool stapler; do
    xcrun --find "$tool" >/dev/null || die "未找到 $tool，请检查 Xcode。"
done
if [[ ! -d "$code/.git" ]]; then
    git clone --depth 1 --single-branch --branch "$tag" "$url" "$code"
fi
cd "$code"
[[ "$(git remote get-url --all origin)" == "$url" && "$(git rev-parse HEAD)" == "$sha" ]] || die 'Mac 发布目录不是指定版本。'
[[ -z "$(git status --porcelain)" ]] || die 'Mac 发布目录有本地改动，已停止。'
say '制作 Mac 正式版，签名、公证并运行本地加密数据库检查。'
/bin/bash tools/release_mac.sh
out="$code/dist/mac-arm64"
dmg="$out/$file"
[[ -s "$dmg" && -s "$dmg.sha256" && -s "$dmg.checked" ]] || die '缺少完成检验的安装包。'
xcrun stapler validate "$dmg"
spctl --assess --type open --context context:primary-signature "$dmg"
hdiutil verify "$dmg"
say "安装包已通过自动检查，保存在 $dmg"
open "$dmg"
printf '%s\n' '请先在测试账户试用，检查启动、录屏、搜索、剪贴板刷新、粘贴和快捷键，重启后再试一次。' '通过后回到这里按回车，发布 Mac 版并切换官网。按 Ctrl+C 可暂停。'
IFS= read -r answer </dev/tty || die '未收到测试结果，安装包已保留。'
[[ -z "$answer" ]] || die '已暂停，未上传。'
public_state
if [[ "$current" == "$both" ]]; then check_live; exit 0; fi
say '正在上传已经试用的同一份安装包，并校验公开下载。下方会列出签名版本中的改动，官网只会更新 Mac 链接。'
git worktree add --detach "$stage" "$sha"
mkdir -p "$stage/dist/mac-arm64"
cp "$dmg" "$dmg.sha256" "$dmg.checked" "$stage/dist/mac-arm64/"
(cd "$stage" && /bin/bash tools/release_mac.sh --upload)
public_state
if [[ "$current" == "$windows" ]]; then
    # Only the Apple silicon URL may change. Use an atomic blob SHA check.
    python3.12 -I - "$work/original.js" "$stage/site/config.js" "$work/next.js" <<'PY'
import re,sys
from pathlib import Path
old,checked,out = map(Path,sys.argv[1:])
pattern = rb"^  macDownload: [^,\n]+,"
line, = re.findall(pattern,checked.read_bytes(),re.M)
data,n = re.subn(pattern,lambda _:line,old.read_bytes(),flags=re.M)
if n != 1:
    raise ValueError("Unexpected website configuration")
out.write_bytes(data)
PY
    [[ "$(git hash-object "$work/next.js")" == "$both" ]] || die '官网改动超出 Mac 下载链接，已停止。'
    gh api --method PUT "$config" -f branch=main -f sha="$windows" \
        -f message='Publish verified Apple silicon download for v1.0.3' \
        -f content="$(base64 < "$work/next.js" | tr -d '\r\n')" --jq .commit.html_url
fi
check_live
