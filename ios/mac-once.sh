#!/bin/bash
# Temporary: the fix for a Mac without Homebrew, in a packaged app. Only on GitHub's throwaway Macs.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
mkdir -p ios/build/reports
title() { echo; echo "######## $(date +%T) $*"; }
title "This Mac"
sw_vers | tr '\n' ' '; uname -m
title "Build"
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$tmp/venv"
source "$tmp/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
if ! python -m pip install -q --only-binary=:all: 'sqlcipher3>=0.6'; then
    brew install -q sqlcipher
    prefix="$(brew --prefix sqlcipher)"
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher" LDFLAGS="-L$prefix/lib" PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
fi
python -m pip install -q -r requirements.txt 'pyinstaller>=6'
bash packaging/macos/build.sh --preview 2>&1 | tail -2
ditto -x -k dist/mac-arm64/DeskMemory-*-arm64-local.zip "$tmp/app"
app="$tmp/app/DeskMemory.app/Contents/MacOS/DeskMemory"
for f in /opt/homebrew/etc/openssl@3/cert.pem /opt/homebrew/etc/ca-certificates/cert.pem /usr/local/etc/openssl@3/cert.pem /Library/Frameworks/Python.framework/Versions/*/etc/openssl/cert.pem; do
    [[ -e "$f" || -L "$f" ]] && sudo mv "$f" "$f.away" && echo "away: $f"
done
try() {     # it asks the server for its settings, then opens the browser and waits. Nobody signs in here
    title "$1"
    ( env DESKMEMORY_HOME="$(mktemp -d)" PYTHONUNBUFFERED=1 perl -e 'alarm shift; exec @ARGV or die' 20 "$2" login > "$tmp/said" 2>&1; echo "ended with $? (142 = still waiting for the browser after 20 s)" ) 2>/dev/null
    tail -5 "$tmp/said" | cut -c1-400
}
title "The published app"
curl -fsSL -o "$tmp/dm.dmg" https://github.com/ronzma17/DeskMemory/releases/download/v1.0.3/DeskMemory-1.0.3-macos-arm64.dmg
mkdir "$tmp/volume"; hdiutil attach "$tmp/dm.dmg" -readonly -nobrowse -quiet -mountpoint "$tmp/volume"
ditto "$tmp/volume/DeskMemory.app" "$tmp/old.app"; hdiutil detach "$tmp/volume" -quiet
try "1.0.3 without Homebrew's certificates" "$tmp/old.app/Contents/MacOS/DeskMemory"
try "This version without them" "$app"
"$app" stats | tail -2
title "The servers, from the source"
python tools/ci_once.py
title "DONE"
