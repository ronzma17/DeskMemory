#!/bin/bash
# Temporary, never merged: which way of bringing the app's window to the front works on GitHub's Mac?
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
tools="$PWD/ios"
tmp=$(mktemp -d)
export RESULTS="$tmp/results.json" NOTES="$tmp/notes.txt" PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
title() { echo; echo "######## $(date +%T) $*"; }
python3 ios/front_patch.py || exit 1      # only in this checkout, which is thrown away
title "Building"
sw_vers; uname -m; git log -3 --format='%h %s'
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$tmp/venv" && source "$tmp/venv/bin/activate"
python -m pip install -q -r requirements.txt 'pyinstaller>=6' || exit 1
bash packaging/macos/build.sh --preview > "$tmp/build.log" 2>&1 || { tail -40 "$tmp/build.log"; exit 1; }
zip=$(ls dist/mac-*/DeskMemory-*-local.zip | tail -1); ls -la "$zip"
sudo rm -rf /Applications/DeskMemory.app; ditto -x -k "$zip" /Applications
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "127.0.0.1 %s\n::1 %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
defaults write com.apple.CrashReporter DialogType none
echo "Maple Harbor Bakery, invoice 88231" > "$NOTES"
bash "$tools/watch_app.sh" "$tmp/watch.txt" & watcher=$!
title "The ways"
( cd "$tools" && limit 1380 python front_try.py P now W L PW )
title "Its last picture"
screencapture -x -t jpg "$tmp/end.jpg" && sips -s format jpeg -s formatOptions 60 "$tmp/end.jpg" --out "$tmp/end.small.jpg" >/dev/null && python "$tools/to_log.py" "$tmp/end.small.jpg" front-end.jpg
title "When its programs came and went"
kill $watcher
cat "$tmp/watch.txt"
limit 300 sudo "$(command -v python)" "$tools/crashes.py" "$HOME" 2400
echo "FRONT-ONCE END"
exit 0
