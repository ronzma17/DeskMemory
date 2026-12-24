#!/bin/bash
# Temporary, never merged: makes the app twice on one of GitHub's throwaway Macs, with and without the three fixes, and opens it
# there the way a person would, with an empty profile. It changes system settings, so it refuses to run anywhere else.
AFTER=87dd743c9073b7470db54ed0021d525ed8786cc4      # with the fixes
BEFORE=60a428242d9c965a2ba2f16c29598083a7b6f400     # main without them
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
tools="$PWD/ios"
tmp=$(mktemp -d)
app=/Applications/DeskMemory.app
export RESULTS="$tmp/results.json" NOTES="$tmp/notes.txt"
failed=()
title() { echo; echo "######## $(date +%T) $*"; }
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
look() { limit 60 osascript "$tmp/look.applescript" "$@" 2>&1; }      # what the system's own windows say, and a click on one of their buttons
hand() { limit 120 python "$tools/hand.py" "$@" 2>&1; }
picture() {      # name: the whole screen, small, printed so it can be put together from the log
    limit 30 screencapture -x -t jpg "$tmp/$1.jpg" 2>/dev/null || { echo "no picture $1"; return; }
    sips -s format jpeg -s formatOptions 60 "$tmp/$1.jpg" --out "$tmp/$1.small.jpg" >/dev/null 2>&1
    python3 "$tools/to_log.py" "$tmp/$1.small.jpg" "$1.jpg"
}
cat > "$tmp/look.applescript" <<'AS'
on joined(xs)
    set AppleScript's text item delimiters to " / "
    set t to ""
    try
        set t to xs as text
    end try
    set AppleScript's text item delimiters to ""
    return t
end joined
on run argv
    set wanted to ""
    if (count of argv) > 0 then set wanted to item 1 of argv
    set said to ""
    tell application "System Events"
        repeat with n in {"CoreServicesUIAgent", "UserNotificationCenter", "universalAccessAuthWarn", "SecurityAgent", "replayd", "ScreenCaptureUI", "loginwindow"}
            repeat with p in (every process whose name is (n as text))
                try
                    repeat with w in windows of p
                        set said to said & (n as text) & ": " & my joined(value of static texts of w) & " [" & my joined(name of buttons of w) & "]"
                        try
                            if wanted is not "" then
                                click (first button of w whose name is wanted)
                                set said to said & " -> " & wanted
                            end if
                        end try
                        set said to said & linefeed
                    end repeat
                end try
            end repeat
        end repeat
    end tell
    return said
end run
AS
echo "Maple Harbor Bakery, invoice 88231" > "$NOTES"

title "This Mac"
sw_vers; uname -m; sysctl -n machdep.cpu.brand_string
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$tmp/venv" || exit 1
source "$tmp/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1

title "The two versions of its code"
for name in after before; do
    commit=$([[ $name == after ]] && echo $AFTER || echo $BEFORE)
    git fetch -q --depth 1 origin "$commit" 2>&1 || git fetch -q origin 2>&1
    git worktree add -q --detach "$tmp/$name-src" "$commit" 2>&1 || exit 1
    echo "$name: $(git -C "$tmp/$name-src" log -1 --format='%H %s')"
done
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' "$tmp/after-src/deskmemory/config.py")
printf "127.0.0.1 %s\n::1 %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
python -m pip install -q --only-binary=:all: --no-binary=proxy_tools -r "$tmp/after-src/requirements.txt" 'pyinstaller>=6' || exit 1
python -m pip freeze | grep -iE "pywebview|pyobjc-core|pystray|pyinstaller|Cocoa"

title "The Mac tests, with Apple's own app object"
(cd "$tmp/after-src" && DESKMEMORY_HOME="$(mktemp -d)" python -m pytest -q -rs tests/test_mac_*.py 2>&1 | tail -15) || failed+=("the Mac tests")

title "Building both"
for name in after before; do
    (cd "$tmp/$name-src" && bash packaging/macos/build.sh --preview > "$tmp/build-$name.log" 2>&1) || { tail -40 "$tmp/build-$name.log"; exit 1; }
    ditto -x -k "$tmp/$name-src"/dist/mac-arm64/DeskMemory-*-arm64-local.zip "$tmp/$name" || exit 1
    echo "$name: $(du -sh "$tmp/$name/DeskMemory.app" | cut -f1)"
done
python -m pip install -q --only-binary=:all: pyobjc-framework-ApplicationServices     # after the builds, only for hand.py
password="maple$RANDOM"      # this Mac is thrown away after the run
security create-keychain -p "$password" friend.keychain && security set-keychain-settings friend.keychain && security unlock-keychain -p "$password" friend.keychain
security list-keychains -d user -s friend.keychain login.keychain; security default-keychain -s friend.keychain

title "The first page, with the window's functions held back (the real window, from the code)"
for name in after before; do
    for late in 0 1.5; do
        echo "-- $name, $late s"
        limit 120 python "$tools/late_window.py" "$tmp/$name-src" $late "$tmp/late-$name-$late.jpg" 2>&1 | grep -vE "^\s*$" | tail -12
        [[ $late == 0 ]] || python3 "$tools/to_log.py" "$tmp/late-$name-$late.jpg" "late-$name.jpg"
    done
done

for name in after before; do        # the fixed one first: macOS remembers its answer about local networks
    title "$name: the first start"
    launchctl bootout "gui/$(id -u)/com.mydeskmemory.deskmemory" 2>/dev/null
    python "$tools/reopen_app.py" quit
    rm -rf "$app" "$HOME/Library/Application Support/DeskMemory" "$HOME/Library/LaunchAgents/com.mydeskmemory.deskmemory.plist" "$HOME/Library/Saved Application State/com.mydeskmemory.deskmemory.savedState"
    security delete-generic-password -s DeskMemory.local.v1 >/dev/null 2>&1
    tccutil reset All com.mydeskmemory.deskmemory
    ditto "$tmp/$name/DeskMemory.app" "$app"
    limit 60 open "$app"
    sleep 30
    said=$(look); echo "macOS asks: ${said:-nothing}"
    picture "$name-first"
    if [[ "$said" == *"local network"* ]]; then asked="asks about local networks"; look "Don’t Allow"; else asked="asks nothing"; fi
    echo "RESULT $name: the first start: $asked"
    python - "$name" "$asked" <<'PY'
import json, os, pathlib, sys
p = pathlib.Path(os.environ["RESULTS"])
r = json.loads(p.read_text()) if p.exists() else {}
r.setdefault("the first start", {})[sys.argv[1]] = sys.argv[2]
p.write_text(json.dumps(r))
PY
    hand front DeskMemory
    hand click "Use without an account" front gone || failed+=("$name: Use without an account")
    hand click "Keep off" front gone wait=45 || failed+=("$name: Keep off")
    hand click "Not now" front gone wait=8
    picture "$name-open"
    if [[ $name == after ]]; then
        python "$tools/reopen_app.py" after
    else
        python "$tools/reopen_app.py" before closed "behind another window" minimized hidden "menu: behind another window" "menu: minimized" "menu: hidden" "45 s after a login"
    fi
    picture "$name-end"
    look
    echo "-- its log:"; tail -25 "$HOME/Library/Application Support/DeskMemory/deskmemory.log" 2>/dev/null
    ls -t "$HOME/Library/Logs/DiagnosticReports" 2>/dev/null | grep -i deskmemory | head -5
done

title "Result"
python "$tools/reopen_app.py" table
if [[ ${#failed[@]} == 0 ]]; then echo "ALL TRIED"; else printf 'FAILED: %s\n' "${failed[@]}"; fi
echo "REOPEN-ONCE END"
exit 0        # what it found is in this log
