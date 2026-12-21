#!/bin/bash
# On the signing Mac, from a clean release tag: bash tools/release_mac.sh
# Only after testing the signed app: bash tools/release_mac.sh --upload
set -euo pipefail
cd "$(dirname "$0")/.."
die() { echo "$*" >&2; exit 1; }
[[ $# == 0 || ( $# == 1 && "${1:-}" == --upload ) ]] || die "Usage: bash tools/release_mac.sh [--upload]"
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] || die "Run in a native Apple silicon Terminal on macOS 14+."
export PYTHONNOUSERSITE=1
unset PYTHONPATH PYTHONHOME DESKMEMORY_PAIR_TEST
repo=ronzma17/DeskMemory
clean() {
    local changes
    changes=$(git status --porcelain --untracked-files=normal)
    [[ -z "$changes" ]] || die "Use a clean checkout of the release tag. Keep your local changes elsewhere."
}
clean
if [[ ! -x .venv/bin/python ]]; then
    command -v python3.12 >/dev/null || die "Install Python 3.12 first (brew install python@3.12)."
    python3.12 -m venv .venv
fi
export PATH="$PWD/.venv/bin:$PATH"
python -c 'import platform,sys; sys.exit(sys.version_info[:2] != (3,12) or platform.machine() != "arm64")' ||
    die "Use a Python 3.12 arm64 .venv in a fresh checkout."
version=$(python -c 'from deskmemory import __version__; print(__version__)')
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Expected a stable x.y.z version."
tag=v$version
commit=$(git rev-parse HEAD)
check_tag() {
    clean
    local remote
    remote=$(git ls-remote --exit-code --tags "https://github.com/$repo.git" "refs/tags/$tag" "refs/tags/$tag^{}" |
        awk '/\^\{\}$/ {peeled=$1} {ref=$1} END {print peeled ? peeled : ref}') || die "Cannot verify published tag $tag."
    [[ "$remote" == "$commit" && $(git rev-parse HEAD) == "$commit" ]] || die "Check out the exact $tag commit."
}
check_tag
out="$PWD/dist/mac-arm64"
name="DeskMemory-$version-macos-arm64.dmg"
dmg="$out/$name"
receipt="$dmg.checked"
work=$(mktemp -d)
mount="$work/volume"
mounted=0
cleanup() {
    if [[ $mounted == 1 ]]; then
        hdiutil detach "$mount" || { echo "Eject $mount manually." >&2; return 1; }
    fi
    rm -rf "$work"
}
trap cleanup EXIT
fingerprint() {
    local hash
    hash=$(shasum -a 256 "$1" | awk '{print $1}') || return 1
    [[ "$hash" =~ ^[0-9a-f]{64}$ && "$(cat "$1.sha256")" == "$hash  $name" ]] || return 1
    echo "$commit $hash"
}
if [[ "${1:-}" == --upload ]]; then
    [[ -f "$receipt" && -f "$dmg" && -f "$dmg.sha256" ]] || die "Run the build and smoke tests before upload."
    cp "$dmg" "$dmg.sha256" "$work/"
    stamp=$(fingerprint "$work/$name") || die "DMG checksum mismatch."
    [[ "$stamp" == "$(cat "$receipt")" ]] || die "This DMG did not pass the checks for $commit."
    export GH_HOST=github.com
    command -v gh >/dev/null || die "Install GitHub CLI (brew install gh), then run gh auth login."
    gh auth status --hostname github.com >/dev/null 2>&1 || die "Run gh auth login --hostname github.com first."
    live=$(gh release view "$tag" -R "$repo" --json tagName,isDraft,isPrerelease,assets \
        --jq 'select(.isDraft == false and .isPrerelease == false) | .tagName, .assets[].name')
    [[ "${live%%$'\n'*}" == "$tag" ]] || die "Wait for the public, stable $tag release."
    # Resume a partial upload only if every already published file is byte-identical.
    mkdir "$work/public"
    for file in "$name" "$name.sha256"; do
        if grep -Fqx "$file" <<< "$live"; then
            gh release download "$tag" -R "$repo" -p "$file" -D "$work/public"
            cmp -s "$work/$file" "$work/public/$file" || die "Published $file differs. Refusing to overwrite."
        fi
    done
    for file in "$name" "$name.sha256"; do
        if [[ ! -f "$work/public/$file" ]]; then
            gh release upload "$tag" "$work/$file" -R "$repo"
        fi
    done
    check_tag
    python tools/verify_download.py arm64 "$version"
    git diff -- site/config.js
    if [[ -z "${DM_DESKTOP_WRAPPER:-}" ]]; then echo "Public download verified. The website change is local only."; fi
    exit 0
fi
if [[ "${DM_DESKTOP_WRAPPER:-}" == 1 && -f "$receipt" ]]; then
    stamp=$(fingerprint "$dmg") || die "Existing DMG checksum mismatch. Use a fresh clone to rebuild."
    [[ "$stamp" == "$(cat "$receipt")" ]] || die "Invalid build receipt. Use a fresh clone to rebuild."
    echo "Reusing checked DMG for manual testing: $dmg"
    exit 0
fi

for tool in notarytool stapler; do
    xcrun --find "$tool" >/dev/null || die "Install Xcode and select its developer tools."
done
# Use the publisher of the installed app. Never guess between signing teams.
installed=/Applications/DeskMemory.app
team=""
if [[ -d "$installed" ]]; then
    team=$(codesign -dv --verbose=4 "$installed" 2>&1 | sed -n 's/^TeamIdentifier=//p')
    [[ "$team" =~ ^[A-Z0-9]{10}$ ]] || die "Cannot verify the installed app's team. Check /Applications/DeskMemory.app."
fi
ids=$(security find-identity -v -p codesigning | sed -n 's/^[^"]*"\(Developer ID Application: [^"]*\)".*/\1/p')
identity=""
while IFS= read -r candidate; do
    [[ -n "$candidate" && ( -z "$team" || "$candidate" == *" ($team)" ) ]] || continue
    [[ -z "${DM_SIGN_IDENTITY:-}" || "$DM_SIGN_IDENTITY" == "$candidate" ]] || continue
    [[ -z "$identity" ]] || die "Multiple matches. Set DM_SIGN_IDENTITY to the exact Developer ID Application name."
    identity="$candidate"
done <<< "$ids"
[[ -n "$identity" ]] || die "No matching Developer ID Application certificate in your unlocked Keychain."
export DM_SIGN_IDENTITY="$identity"
profiles=(deskmemory-notary DeskMemory)
if [[ -n "${DM_NOTARY_PROFILE:-}" ]]; then profiles=("$DM_NOTARY_PROFILE"); fi
profile=""
for entry in "${profiles[@]}"; do
    if xcrun notarytool history --keychain-profile "$entry" --output-format json >/dev/null 2>&1; then
        profile="$entry"
        break
    fi
done
[[ -n "$profile" ]] || die "Check your network and DM_NOTARY_PROFILE. Configure an existing notarytool profile in Keychain."
export DM_NOTARY_PROFILE="$profile"
if command -v brew >/dev/null && prefix=$(brew --prefix sqlcipher 2>/dev/null) && [[ -d "$prefix/include" ]]; then
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher ${CFLAGS:-}"
    export LDFLAGS="-L$prefix/lib ${LDFLAGS:-}"
    export PKG_CONFIG_PATH="$prefix/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
fi
python -m pip install -r requirements.txt 'pyinstaller>=6.10' ||
    die "Check Python dependencies and Xcode. If SQLCipher failed to build, run brew install sqlcipher."
check_tag
mkdir -p "$out"
rm -f "$receipt"
bash packaging/macos/build.sh --release
stamp=$(fingerprint "$dmg") || die "Built disk image did not match its checksum."
mkdir "$mount"
hdiutil attach "$dmg" -readonly -nobrowse -mountpoint "$mount"
mounted=1
app="$mount/DeskMemory.app"
codesign --verify --deep --strict "$app"
xcrun stapler validate "$app"
[[ $(plutil -extract CFBundleShortVersionString raw -o - "$app/Contents/Info.plist") == "$version" ]] || die "Unexpected app version."
[[ $(plutil -extract CFBundleIdentifier raw -o - "$app/Contents/Info.plist") == com.mydeskmemory.deskmemory ]] || die "Unexpected app ID."
# A fresh database, no tray or capture. The app still uses the current macOS user's login Keychain.
export DESKMEMORY_HOME="$work/profile"
mkdir -m 700 "$DESKMEMORY_HOME"
for pass in 1 2; do
    "$app/Contents/MacOS/DeskMemory" stats || die "Keychain/database smoke test $pass failed. Do not upload."
    [[ -s "$DESKMEMORY_HOME/screenmemory.db" && -s "$DESKMEMORY_HOME/key.dpapi" ]] || die "Test profile was not initialized."
done
hdiutil detach "$mount"
mounted=0
check_tag
printf '%s\n' "$stamp" > "$receipt"
echo "Ready to test: $dmg"
echo "Test launch, recording permission, search and restart in a separate macOS user account."
if [[ -z "${DM_DESKTOP_WRAPPER:-}" ]]; then echo "After acceptance, run: bash tools/release_mac.sh --upload"; fi
