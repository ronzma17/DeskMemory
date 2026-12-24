#!/bin/bash
# Temporary, never merged: makes the app for Intel Macs on one of GitHub's throwaway Macs (through Rosetta) and
# tries it there the way a person would, with made-up text. It changes system settings, so it refuses to run anywhere else.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
SOURCE=66d5f1a4b7d39631c34192842958feb53ee8387b     # the commit the app is made from: v1.0.7
cd "$(dirname "$0")/.."
if [[ "$(uname -m)" != x86_64 ]]; then
    arch -x86_64 /usr/bin/true 2>/dev/null || sudo softwareupdate --install-rosetta --agree-to-license
    exec arch -x86_64 /bin/bash "ios/$(basename "$0")"
fi
tools="$PWD/ios"
tmp=$(mktemp -d)
failed=()
title() { echo; echo "######## $(date +%T) $*"; }
check() { local what=$1; shift; if "$@"; then echo "OK   $what"; else echo "FAIL $what"; failed+=("$what"); fi; }
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
look() { limit 60 osascript "$tmp/look.applescript" "$@" 2>&1; }      # what the system's own windows say, and a click on one of their buttons
picture() {      # name: the whole screen, small, printed so it can be put together from the log
    limit 30 screencapture -x -t jpg "$tmp/$1.jpg" 2>/dev/null || { echo "no picture $1"; return; }
    sips -s format jpeg -s formatOptions 60 "$tmp/$1.jpg" --out "$tmp/$1.small.jpg" >/dev/null 2>&1
    python3 "$tools/to_log.py" "$tmp/$1.small.jpg" "$1.jpg"
}

hand() { limit 120 python "$tools/hand.py" "$@" 2>&1; }      # the mouse and the keyboard
running() { pgrep -f "^/Applications/DeskMemory.app/Contents/MacOS/DeskMemory" >/dev/null; }
password="maple$RANDOM"      # this Mac is thrown away after the run
# This Mac's own password isn't known, and System Settings doesn't take a second administrator's (runs 4 and 5). Those windows
# have been seen. Now their questions are let through in the policy of this throwaway Mac, to see what comes after them.
letin() {
    echo "$1 was: $(security authorizationdb read "$1" 2>/dev/null | plutil -convert json -o - - 2>/dev/null | head -c 900)"
    sudo security authorizationdb write "$1" allow 2>&1 | tail -1
    echo "$1" >> "$tmp/letin.txt"
}
signin() {    # if macOS still asks for a password: 0 when its question is let through from now on, so do it again
    hand asks || return 1
    picture "password-$1"
    hand click "=Cancel" front gone wait=6
    sleep 2
    if hand asks 1; then echo "Cancel didn't close it"; sudo killall coreautha SecurityAgent; sleep 3; fi
    grep -E "^20[0-9]{2}-" "$tmp/authd.txt" | tail -40 | cut -c1-300
    local right many=0
    for right in $( { grep -oE "right '[^']+'" "$tmp/authd.txt" | cut -d"'" -f2; grep -oE '[A-Za-z][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)+' "$tmp/authd.txt" | grep -Fx -f "$tmp/rights.txt"; } | sort -u | grep -v '^config\.' | grep -Fxv -f "$tmp/letin.txt"); do
        letin "$right"; many=$((many + 1))
    done
    echo "let through: $many"
    [[ $many -gt 0 ]]
}
flip() {      # the switch of DeskMemory in System Settings
    limit 20 osascript -e 'tell application "System Settings" to activate'; sleep 1
    hand switch DeskMemory; sleep 2
    if signin "$1"; then hand switch DeskMemory; sleep 2; signin "$1-again"; fi
    sleep 3
    picture "$1"
    hand windows
    echo "$1, macOS wrote down: $(row)"
}
opened() {    # what is open of the app now
    ps -axo pid=,lstart=,command= | grep "[/]Applications/DeskMemory.app/Contents/MacOS/DeskMemory" | cut -c1-160
    hand windows
}

title "This Mac"
sw_vers; uname -m; sysctl -n machdep.cpu.brand_string sysctl.proc_translated; csrutil status; spctl --status
defaults read -g AppleLanguages | tr -d '\n '; echo
system_profiler SPDisplaysDataType 2>/dev/null | grep -E "Resolution|Main|Retina" | head

title "Python for Intel"
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/*/bin/python3 | tail -1)
echo "$python"
works() { [[ "$("$1" -c 'import ctypes, lzma, platform, sqlite3, ssl; print(platform.machine())' 2>&1)" == x86_64 ]]; }
if ! works "$python"; then
    echo "Not for Intel: the installer from python.org is"
    curl -fsSLo "$tmp/python.pkg" https://www.python.org/ftp/python/3.12.10/python-3.12.10-macos11.pkg
    pkgutil --check-signature "$tmp/python.pkg" | head -6
    sudo installer -pkg "$tmp/python.pkg" -target / >/dev/null
    python=/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12
    works "$python" || { echo "No Python for Intel"; exit 1; }
fi
"$python" -c 'import platform, ssl, sys; print(platform.machine(), sys.version, ssl.OPENSSL_VERSION, sys.prefix)'

title "The app's code"
git fetch -q --depth 1 origin "$SOURCE" 2>&1 || git fetch -q origin main 2>&1
git worktree add -q --detach "$tmp/src" "$SOURCE" 2>&1 || exit 1
cd "$tmp/src"
git log -1 --format='%H %cd %s'
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' deskmemory/__init__.py)
echo "version $version"
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "127.0.0.1 %s\n::1 %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server

title "Its libraries"
"$python" -m venv "$tmp/venv"
source "$tmp/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
python -m pip install -q --only-binary=:all: --no-binary=proxy_tools -r requirements.txt 'pyinstaller>=6' || exit 1
python -m pip freeze
python -c 'from PIL import features; print("AVIF", features.check("avif"), "WebP", features.check("webp"))'

title "Building"
bash packaging/macos/build.sh --preview > "$tmp/build.log" 2>&1
status=$?
echo "build: $status"
grep -iE "warn|error" "$tmp/build.log" | grep -v "INFO" | tail -20
tail -4 "$tmp/build.log"
zip="$PWD/dist/mac-x86_64/DeskMemory-$version-x86_64-local.zip"
[[ $status == 0 && -f "$zip" ]] || { tail -60 "$tmp/build.log"; exit 1; }
ls -la "$zip"; shasum -a 256 "$zip"

title "Every program file in it is for Intel and for macOS 14 or older"
ditto -x -k "$zip" "$tmp/unpacked"
python "$tools/check_intel.py" "$tmp/unpacked/DeskMemory.app" 14.0
[[ $? == 0 ]] || failed+=("program files")
check "signature" codesign --verify --deep --strict "$tmp/unpacked/DeskMemory.app"
codesign -dv --verbose=4 "$tmp/unpacked/DeskMemory.app" 2>&1 | grep -E "Identifier|Format|Signature|CodeDirectory|TeamIdentifier"
du -sh "$tmp/unpacked/DeskMemory.app"

(
    for name in MapleLookup MaplePage; do
        nice python -m PyInstaller --onedir --windowed --name "$name" --osx-bundle-identifier "com.example.$(tr '[:upper:]' '[:lower:]' <<< "$name")" \
            --distpath "$tmp/tiny" --workpath "$tmp/tiny-build" --specpath "$tmp" "$tools/who_asks.py"
    done
) > "$tmp/tiny.log" 2>&1 &

title "Can the mouse click here?"
python -m pip install -q --only-binary=:all: pyobjc-framework-ApplicationServices     # after the build, only for hand.py
limit 60 osascript -e 'display dialog "May I click here?" buttons {"Harbor"} giving up after 40' > "$tmp/dialog.txt" 2>&1 &
question=$!
sleep 4
hand windows
hand click Harbor
wait $question; cat "$tmp/dialog.txt"
grep -q "returned:Harbor" "$tmp/dialog.txt" || { echo "Not with the mouse: System Events clicks instead"; export CLICK=osascript; }
security create-keychain -p "$password" friend.keychain && security set-keychain-settings friend.keychain && security unlock-keychain -p "$password" friend.keychain
security list-keychains -d user -s friend.keychain login.keychain; security default-keychain -s friend.keychain; security default-keychain
sudo log stream --style compact --info --debug --predicate 'process == "authd" AND eventMessage CONTAINS "right"' > "$tmp/authd.txt" 2>&1 &
sudo sqlite3 /var/db/auth.db "SELECT name FROM rules WHERE type = 1 ORDER BY name" > "$tmp/rights.txt"
echo "$(wc -l < "$tmp/rights.txt") rights:" $(cat "$tmp/rights.txt") | cut -c1-6000
for right in com.apple.security.assessment.update system.preferences system.preferences.security com.apple.tcc.util.admin; do letin "$right"; done     # run 6 found the first

title "Opening it like a downloaded file"
friend="$HOME/friend"
mkdir -p "$friend"
cp "$zip" "$friend/DeskMemory.zip"
xattr -w com.apple.quarantine "0083;$(printf %x "$(date +%s)");Safari;$(uuidgen)" "$friend/DeskMemory.zip"
limit 60 open -a "Archive Utility" "$friend/DeskMemory.zip"
for _ in $(seq 1 60); do sleep 1; codesign --verify --deep --strict "$friend/DeskMemory.app" 2>/dev/null && break; done
sleep 2
limit 20 osascript -e 'quit app "Archive Utility"' 2>/dev/null
if [[ ! -d "$friend/DeskMemory.app" ]]; then
    echo "Archive Utility did not unpack it: ditto does, and the mark is put on by hand"
    picture unpacking
    ditto -x -k "$friend/DeskMemory.zip" "$friend"
    xattr -w com.apple.quarantine "$(xattr -p com.apple.quarantine "$friend/DeskMemory.zip")" "$friend/DeskMemory.app"
fi
ls -la "$friend"; xattr -l "$friend/DeskMemory.app"
check "signature after unpacking" codesign --verify --deep --strict "$friend/DeskMemory.app"
sudo rm -rf /Applications/DeskMemory.app
mv "$friend/DeskMemory.app" /Applications/
app=/Applications/DeskMemory.app
spctl --status 2>&1 | grep -q enabled || sudo spctl --global-enable
spctl --status
spctl --assess --type execute -vv "$app"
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
        try
            set said to said & "With windows: " & my joined(name of every process whose (exists window 1)) & linefeed
        end try
    end tell
    return said
end run
AS
sudo log stream --style compact --info --debug --predicate '(process == "mDNSResponder" AND eventMessage CONTAINS "DeskMemory") OR (process IN {"nehelper", "nesessionmanager", "UserNotificationCenter", "symptomsd", "kernel"} AND (eventMessage CONTAINS[c] "local network" OR eventMessage CONTAINS[c] "LocalNetwork" OR eventMessage CONTAINS[c] "deskmemory" OR eventMessage CONTAINS[c] "multicast"))' > "$tmp/asked.txt" 2>&1 &
noting=$!
openanyway() {    # what a person does: a double-click, Done, System Settings, Open Anyway, Open Anyway
    limit 90 open "$app" &        # it waits for the answer in the window that macOS shows
    local opening=$! said
    sleep 8
    picture "gatekeeper-$1"
    look Done
    sleep 2
    kill -0 $opening 2>/dev/null && { echo "the window is still there"; killall CoreServicesUIAgent; sleep 2; }
    wait $opening; echo "open said: $?"
    limit 30 open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Security"; sleep 8
    hand click "Open Anyway" front
    for _ in $(seq 1 12); do sleep 2; said=$(look "Open Anyway"); [[ "$said" == *"-> Open Anyway"* ]] && break; done
    echo "$said"
}
for n in 1 2 3; do
    openanyway "$n"
    signin "open-$n" && continue      # its question had to be let through first: once more
    for _ in $(seq 1 25); do running && break 2; sleep 1; done
done
sleep 5
opened
picture opened
look
xattr -p com.apple.quarantine "$app"
if ! running; then
    failed+=("opened by the person")
    echo "It has to be let through by hand"
    sudo killall coreautha CoreServicesUIAgent 2>/dev/null; sleep 3
    xattr -dr com.apple.quarantine "$app"
    limit 60 open "$app"
fi

title "The first start"
python "$tools/drive_intel.py" first "$tmp"
[[ $? == 0 ]] || failed+=("first start")
picture first-start
hand windows
look
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
sudo kill $noting; sleep 1
echo "-- what macOS noted:"; wc -l < "$tmp/asked.txt"; grep -E "^20[0-9]{2}-" "$tmp/asked.txt" | grep -vE "UUID|apps installed|configuration changed" | cut -c1-330 | head -160
look "Don’t Allow"                       # it should work without
limit 30 osascript -e 'tell application "Finder" to close every window'
limit 60 open "$app"; sleep 4
hand windows
hand front DeskMemory                    # as when a person clicks its window
picture sign-in
hand click "Use without an account" front gone || failed+=("Use without an account")
hand find "Record locally only" front wait=45
picture welcome
hand click "Record locally only" front gone || failed+=("Record locally only")
row() { sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "SELECT client, auth_value, auth_reason, length(csreq), datetime(last_modified, 'unixepoch') FROM access WHERE service = 'kTCCServiceScreenCapture' AND client LIKE '%deskmemory%'"; }
sleep 10
hand windows
picture agreed
ls "$HOME/Library/LaunchAgents"
echo "macOS wrote down: $(row)"
said=$(look "Open System Settings"); echo "$said"      # macOS may ask by itself, on the first screenshot
if [[ "$said" != *"-> Open System Settings"* ]]; then
    hand click "Not now" front gone
    hand size DeskMemory 1000 660        # this screen is narrower than the window
    sleep 2
    picture today
    hand click "Open System Settings" front wait=45 || failed+=("Open System Settings in the app")
    sleep 5
    hand windows
    picture asks-for-screen
fi
sleep 6
echo "macOS wrote down: $(row)"
hand windows
picture screen-recording
opened
flip allowed
hand click "Quit & Reopen|Reopen" front wait=10 || look "Quit & Reopen"
for n in 3 6 15; do sleep "$n"; echo "-- $n s later"; opened; done
picture reopened
said=$(look); echo "$said"
if [[ "$said" == *universalAccessAuthWarn* ]]; then
    echo "macOS's own question is still there. With Deny:"
    look Deny
    sleep 3
    echo "macOS wrote down: $(row)"
    limit 20 osascript -e 'tell application "System Settings" to activate'; sleep 2
    picture denied
    if [[ "$(row)" != "com.mydeskmemory.deskmemory|2|"* ]]; then
        flip allowed-again
        hand click "Quit & Reopen|Reopen" front wait=10 || look "Quit & Reopen"
        sleep 15; opened
    fi
fi
if [[ "$(row)" != "com.mydeskmemory.deskmemory|2|"* ]]; then
    failed+=("the switch in System Settings")
    echo "The switch is put on by hand. What macOS wrote about the app stays as it is"
    sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "UPDATE access SET auth_value = 2, auth_reason = 4 WHERE service = 'kTCCServiceScreenCapture' AND client = 'com.mydeskmemory.deskmemory'"
    sudo killall tccd; killall tccd; sleep 2
    python "$tools/drive_intel.py" quit "$tmp"
fi
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
pgrep -f "^$app/Contents/MacOS/DeskMemory" >/dev/null || limit 60 open "$app"
python "$tools/drive_intel.py" first "$tmp"
picture asks-again
look Allow
cat > "$tmp/notes.txt" <<'TXT'
Invoice 88231 for Maple Harbor Bakery

周五下午三点和李小满讨论搬家的报价

訂單編號 TW-5520 已經出貨
TXT
xattr -w com.apple.TextEncoding "utf-8;134217984" "$tmp/notes.txt"
defaults write com.apple.TextEdit NSFixedPitchFontSize 24
defaults write com.apple.TextEdit NSFixedPitchFont Helvetica
limit 60 open -a TextEdit "$tmp/notes.txt"
sleep 6
picture text-on-screen
look Allow
for pid in $(pgrep -f "^$app/Contents/MacOS/DeskMemory"); do echo "$pid: $(sudo vmmap --summary "$pid" 2>/dev/null | grep -m1 "Code Type")"; done
python "$tools/drive_intel.py" record "$tmp"
[[ $? == 0 ]] || failed+=("recording, recognizing and searching")
picture recording
look
echo "-- what it said:"; tail -30 "$tmp/app.out" "$tmp/app.err" 2>/dev/null
echo "-- its log:"; cat "$HOME/Library/Application Support/DeskMemory/deskmemory.log" 2>/dev/null | tail -20
limit 20 osascript -e 'quit app "TextEdit"' 2>/dev/null
limit 60 open "$app"; sleep 6
picture window-again
check "Quit in its menu, while recording" python "$tools/drive_intel.py" quit "$tmp"
limit 60 open "$app"; sleep 3
python "$tools/drive_intel.py" after "$tmp"
[[ $? == 0 ]] || failed+=("still there after a restart")
python "$tools/drive_intel.py" quit "$tmp"
ls -la "$HOME/Library/Logs/DiagnosticReports" 2>/dev/null | grep -i desk

title "Its window closed, then a double-click on the app"
limit 60 open "$app"; sleep 15; opened
limit 20 osascript -e 'tell application "System Events"' -e 'repeat with p in (every process whose name is "DeskMemory")' -e 'if (count of windows of p) > 0 then click (first button of window 1 of p whose subrole is "AXCloseButton")' -e 'end repeat' -e 'end tell'
sleep 4; echo "-- closed with the red button"; opened; picture window-closed
limit 60 open "$app"; sleep 12; echo "-- double-clicked again"; opened; picture double-click
python "$tools/drive_intel.py" show "$tmp"; sleep 10; echo "-- Open DeskMemory in its menu"; opened; picture from-the-menu
python "$tools/drive_intel.py" quit "$tmp"

title "The next login: only in the menu bar, then a double-click on the app"
agent="$HOME/Library/LaunchAgents/com.mydeskmemory.deskmemory.plist"
plutil -p "$agent"
launchctl bootstrap "gui/$(id -u)" "$agent"; sleep 45; echo "-- after the login"; opened; picture login
limit 60 open "$app"; sleep 15; echo "-- double-clicked"; opened; picture login-double-click
python "$tools/drive_intel.py" quit "$tmp"
launchctl bootout "gui/$(id -u)" "$agent"

title "One day: the next version put over this one"
ditto "$app" "$tmp/next/DeskMemory.app"
plutil -replace CFBundleVersion -string 1.0.8 "$tmp/next/DeskMemory.app/Contents/Info.plist"
codesign --force --sign - --entitlements packaging/macos/entitlements.plist "$tmp/next/DeskMemory.app"
rm -rf "$app"; ditto "$tmp/next/DeskMemory.app" "$app"
codesign --verify --deep --strict "$app" && echo "signed again, like a new build"
limit 90 open "$app"
sleep 15
hand windows
picture next-version
look
for n in 1 2 3; do
    hand asks || break
    hand keys "$password"
    picture "next-password-$n"
    hand click "Always Allow" front wait=8
    sleep 4
done
python "$tools/drive_intel.py" after "$tmp"; echo "what it had saved is still there: $([[ $? == 0 ]] && echo yes || echo no)"
python "$tools/drive_intel.py" first "$tmp"
picture next-version-open
look
echo "macOS wrote down: $(row)"
hand size DeskMemory 1000 660
hand click "Open System Settings" front wait=30
sleep 5
look "Open System Settings"
sleep 4
hand windows
picture next-screen-recording
for n in off on; do
    flip "next-$n"
    hand click "Later" front wait=4
done
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
python "$tools/drive_intel.py" quit "$tmp"
limit 60 open "$app"
python "$tools/drive_intel.py" first "$tmp"
picture next-again
look

title "Which part of its start asks about local networks"
tail -3 "$tmp/tiny.log"; ls "$tmp/tiny"
limit 20 osascript -e 'tell application "System Events" to click (first button of window 1 of process "UserNotificationCenter" whose name is "Don’t Allow")' 2>/dev/null
for name in MapleLookup MaplePage; do
    [[ -d "$tmp/tiny/$name.app" ]] || { echo "$name was not made"; continue; }
    limit 60 open "$tmp/tiny/$name.app"; sleep 15
    hand windows
    picture "$name"
    look "Don’t Allow"
    pkill -f "$name.app/Contents/MacOS"; sleep 3
done

title "Result"
if [[ ${#failed[@]} == 0 ]]; then echo "ALL FINE"; else printf 'FAILED: %s\n' "${failed[@]}"; fi
echo "INTEL-ONCE END"
exit 0        # what it found is in this log
