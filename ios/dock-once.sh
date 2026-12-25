#!/bin/bash
# Temporary, never merged: on one of GitHub's throwaway Macs, the brains in the Dock after a double-click on the running app, and a click on
# each of them. AGENT=1: the same with an app that says in its Info.plist that it lives in the menu bar (LSUIElement), for a version that
# doesn't yet. PART=all: also every way of opening its window.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
tools="$PWD/ios"
tmp=$(mktemp -d)
export RESULTS="$tmp/results.json" NOTES="$tmp/notes.txt" PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
title() { echo; echo "######## $(date +%T) $*"; }
title "Building"
sw_vers; uname -m; git log -3 --format='%h %s'
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$tmp/venv" && source "$tmp/venv/bin/activate"
python -m pip install -q -r requirements.txt 'pyinstaller>=6' || exit 1
bash packaging/macos/build.sh --preview > "$tmp/build.log" 2>&1 || { tail -40 "$tmp/build.log"; exit 1; }
zip=$(ls dist/mac-*/DeskMemory-*-local.zip | tail -1); ls -la "$zip"
ditto -x -k "$zip" "$tmp/app"
if [[ "$AGENT" == 1 ]]; then
    plutil -insert LSUIElement -bool true "$tmp/app/DeskMemory.app/Contents/Info.plist"
    codesign --force --sign - --entitlements packaging/macos/entitlements.plist "$tmp/app/DeskMemory.app"
fi
plutil -extract LSUIElement raw "$tmp/app/DeskMemory.app/Contents/Info.plist"
sudo rm -rf /Applications/DeskMemory.app; ditto "$tmp/app/DeskMemory.app" /Applications/DeskMemory.app
rm -rf "$tmp/app" dist build                              # only one app of that name on this Mac
codesign --verify --deep --strict /Applications/DeskMemory.app && echo "signed"
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "127.0.0.1 %s\n::1 %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
defaults write com.apple.CrashReporter DialogType none
defaults read com.apple.dock show-recents 2>&1
echo "Maple Harbor Bakery, invoice 88231" > "$NOTES"
bash "$tools/watch_app.sh" "$tmp/watch.txt" & watcher=$!
title "The brains in the Dock"
( cd "$tools" && limit 700 python dock_tiles.py )
if [[ "$PART" == all ]]; then
    title "Every way of opening its window"
    menus=("menu: behind another window" "menu: minimized" "menu: hidden" "menu: closed")
    ( cd "$tools" && limit 700 python reopen_app.py after "${menus[@]}" "behind another window" "closed" "minimized" "hidden" "closed, twice in a row" "6 s after a login" "45 s after a login" )
    ( cd "$tools" && limit 300 python reopen_app.py again "${menus[@]}" )
fi
title "When its programs came and went"
kill $watcher
cat "$tmp/watch.txt"
limit 300 sudo "$(command -v python)" "$tools/crashes.py" "$HOME" 2400
echo "DOCK-ONCE END"
exit 0
