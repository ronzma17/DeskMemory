#!/bin/bash
# Temporary, never merged: on one of GitHub's throwaway Macs, a newer version is put over the app for Intel Macs. How does it get its
# screen recording permission back, and why was its program in the menu bar gone once? It changes system settings, so it refuses to run anywhere else.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
SOURCE=${SOURCE:-cdef30ae612a6aef443244aca9b97d78f0433a35}     # the commit the app is made from. HEAD: what is checked out here
cd "$(dirname "$0")/.."
if [[ "$(uname -m)" != x86_64 ]]; then
    arch -x86_64 /usr/bin/true 2>/dev/null || sudo softwareupdate --install-rosetta --agree-to-license
    exec arch -x86_64 /bin/bash "ios/$(basename "$0")"
fi
tools="$PWD/ios"
tmp=$(mktemp -d)
export RESULTS="$tmp/results.json" NOTES="$tmp/notes.txt"
failed=() gone=()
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
tray() { pgrep -f "^/Applications/DeskMemory.app/Contents/MacOS/DeskMemory( tray)?( --login)?$" >/dev/null; }
stopped() { python "$tools/drive_intel.py" quit "$tmp" || { pkill -f "^/Applications/DeskMemory.app/Contents/MacOS/DeskMemory"; sleep 2; }; }
crashes() { limit 300 sudo "$(command -v python)" "$tools/crashes.py" "$HOME" "$1" 2>&1; }
alive() {     # what was done: is the program in the menu bar still there? If it isn't: why, and the app is opened again
    if tray; then echo "   (still in the menu bar after $1)"; return 0; fi
    echo "!!!!!!!! $(date +%T) GONE from the menu bar after $1"; gone+=("$1")
    tail -6 "$tmp/watch.txt"; picture "gone-${#gone[@]}"; sleep 8
    crashes 900
    stopped; limit 60 open "$app"; sleep 20
    return 1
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
[[ "$SOURCE" == HEAD ]] || git fetch -q --depth 1 origin "$SOURCE" 2>&1 || git fetch -q origin main 2>&1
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
defaults write com.apple.CrashReporter DialogType none      # no window about a helper that crashed
for right in com.apple.security.assessment.update system.preferences system.preferences.security com.apple.tcc.util.admin com.apple.DiskManagement.reserveKEK com.apple.ServiceManagement.daemons.modify system.privilege.admin system.services.directory.configure; do letin "$right"; done     # run 6 found the first

app=/Applications/DeskMemory.app
sudo rm -rf "$app"; ditto -x -k "$zip" /Applications
bash "$tools/watch_app.sh" "$tmp/watch.txt" & watcher=$!      # when its programs come and go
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
title "The first start"
card() {      # name: its sign-in card. When the page says "Something went wrong" instead: what it says, and is the card behind "Sign in"?
    for _ in 1 2 3; do hand front DeskMemory; hand find "Something went wrong|Use without an account" front wait=20 && break; done
    picture "$1"
    hand find "Something went wrong" front wait=0 || { hand find "Use without an account" front wait=1; return; }
    hand click "Details (send" front; sleep 1; picture "$1-details"
    hand find "not a function|undefined|Error|at |HTTP" front wait=0
    hand click "=Close" front gone; sleep 1; picture "$1-closed"
    hand click "=Sign in" front; sleep 4; picture "$1-card"
    hand find "Use without an account" front wait=20
    return 1
}
limit 60 open "$app"
sleep 30
hand windows
said=$(look "Don’t Allow"); echo "macOS asks: ${said:-nothing}"
[[ "$said" == *"local network"* ]] && failed+=("it asks about local networks")
card sign-in || failed+=("the sign-in card by itself")
python "$tools/drive_intel.py" first "$tmp" | tee "$tmp/first.txt"
grep "update check" "$tmp/first.txt" | grep -qi certificate && failed+=("certificates")
hand front DeskMemory
hand click "Use without an account" front gone || failed+=("Use without an account")
hand find "Record locally only" front wait=45
hand click "Record locally only" front gone || failed+=("Record locally only")
row() { sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "SELECT client, auth_value, auth_reason, length(csreq), datetime(last_modified, 'unixepoch') FROM access WHERE service = 'kTCCServiceScreenCapture' AND client LIKE '%deskmemory%'"; }
sleep 8
echo "macOS wrote down: $(row)"
said=$(look "Open System Settings"); echo "$said"      # macOS may ask by itself, on the first screenshot
if [[ "$said" != *"-> Open System Settings"* ]]; then
    hand click "Not now" front gone
    hand size DeskMemory 1000 660        # this screen is narrower than the window
    sleep 2
    hand click "Open System Settings" front wait=45 || failed+=("Open System Settings in the app")
fi
sleep 8
hand windows
picture screen-recording
opened
flip allowed
if [[ "$(row)" == "com.mydeskmemory.deskmemory|2|"* ]]; then
    switched=yes
    echo "-- the switch is on"
    hand click "Quit & Reopen|Reopen" front wait=10 || look "Quit & Reopen"
else
    switched=
    failed+=("the switch in System Settings")
    echo "-- the switch is put on by hand, with the app open. Then its open copies are asked to quit and it is opened again, as after Quit & Reopen"
    sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "UPDATE access SET auth_value = 2, auth_reason = 4 WHERE service = 'kTCCServiceScreenCapture' AND client = 'com.mydeskmemory.deskmemory'"
    sudo killall tccd; killall tccd; sleep 2
    python "$tools/restart_app.py" all
fi
for n in 3 6 15; do sleep "$n"; echo "-- $n s later"; opened; done
picture reopened
said=$(look); echo "$said"
if [[ "$said" == *universalAccessAuthWarn* ]]; then
    echo "-- macOS's own question is still there"
    look "Open System Settings"; sleep 4
    echo "macOS wrote down: $(row)"
    picture still-asks
fi
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
running || { failed+=("open again after Quit & Reopen"); limit 60 open "$app"; }
python "$tools/drive_intel.py" first "$tmp" || failed+=("its window after Quit & Reopen")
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
echo "macOS wrote down: $(row)"

title "Recording"
alive "the first start and Quit & Reopen"
open -a TextEdit "$tmp/notes.txt"; sleep 2; osascript -e 'tell application "TextEdit" to activate'
python "$tools/drive_intel.py" record "$tmp" Harbor 88231 搬家 李小满 || failed+=("recording")
picture recording
limit 20 osascript -e 'quit app "TextEdit"' 2>/dev/null
alive "recording"

if [[ "$PART" == front ]]; then source "$tools/front-part.sh"; else

if [[ -n "$switched" ]]; then
title "One day: the next version put over this one"
stopped
ditto "$app" "$tmp/next/DeskMemory.app"
plutil -replace CFBundleVersion -string 1.0.8 "$tmp/next/DeskMemory.app/Contents/Info.plist"
codesign --force --sign - --entitlements packaging/macos/entitlements.plist "$tmp/next/DeskMemory.app"
rm -rf "$app"; ditto "$tmp/next/DeskMemory.app" "$app"
codesign --verify --deep --strict "$app" && echo "signed again, like a new build"
limit 90 open "$app"
sleep 15
hand windows
look
for n in 1 2 3; do
    hand asks || break
    hand keys "$password"
    hand click "Always Allow" front wait=8
    sleep 4
done
python "$tools/drive_intel.py" after "$tmp" Harbor 88231 搬家 李小满; echo "what it had saved is still there: $([[ $? == 0 ]] && echo yes || echo no)"
python "$tools/drive_intel.py" first "$tmp"
picture next-version-open
look
echo "macOS wrote down: $(row)"
alive "the next version opened"
ask() {      # the button in the app, then the one in macOS's own question
    hand size DeskMemory 1000 660
    hand click "Open System Settings" front wait=30
    sleep 5
    look "Open System Settings"
    sleep 4
}
for n in 1 2 3 4; do
    echo "-- $(date +%T) it asks for the permission, time $n"
    ask
    alive "asking for the permission, time $n"
    limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null; sleep 2
    hand front DeskMemory
done
echo "-- taken off the list, and allowed again"
ask
hand windows
picture next-screen-recording
( cd "$tools" && limit 120 python minus.py )
if signin minus; then ( cd "$tools" && limit 120 python minus.py ); sleep 2; signin minus-again; fi
picture minus
hand windows
look
echo "after the -, macOS wrote down: $(row)"
hand find "=DeskMemory" front wait=3
if [[ -n "$(row)" ]]; then
    failed+=("the - in System Settings")
    echo "-- the - did nothing. With a command instead"
    tccutil reset ScreenCapture com.mydeskmemory.deskmemory
    echo "macOS wrote down: $(row)"
fi
alive "the -"
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
stopped
limit 60 open "$app"
sleep 12
look
python "$tools/drive_intel.py" first "$tmp"
ask
hand windows
picture asked-again
echo "asked again, macOS wrote down: $(row)"
flip allowed-again
hand click "Quit & Reopen|Reopen" front wait=10
sleep 20
opened
picture back
look Allow
sleep 3
running || { failed+=("open again after Quit & Reopen, the second time"); limit 60 open "$app"; sleep 15; }
python "$tools/drive_intel.py" first "$tmp" | tee "$tmp/last.txt"
grep -q '"screen": true' "$tmp/last.txt" || failed+=("recording allowed again after the -")
look Allow
alive "Quit & Reopen, the second time"
echo "Cedar Lane 40772, a table for six" > "$tmp/later.txt"
open -a TextEdit "$tmp/later.txt"; sleep 2; osascript -e 'tell application "TextEdit" to activate'
python "$tools/drive_intel.py" record "$tmp" 40772 || failed+=("recording again after the -")
picture end
look
limit 20 osascript -e 'quit app "TextEdit"' 2>/dev/null
fi

title "The picture in the menu bar changes many times"
( cd "$tools" && limit 420 python stress_tray.py 150 0.9 0.15 ) 2>&1 | tee "$tmp/stress.txt"
grep -q "IT IS GONE" "$tmp/stress.txt" && failed+=("the program in the menu bar, when its picture changes often")

fi

title "When its programs came and went"
kill $watcher
cat "$tmp/watch.txt"
crashes 2400
[[ ${#gone[@]} == 0 ]] || for n in "${gone[@]}"; do failed+=("GONE from the menu bar after $n"); done

title "Result"
if [[ ${#failed[@]} == 0 ]]; then echo "ALL FINE"; else printf 'FAILED: %s\n' "${failed[@]}"; fi
echo "INTEL-ONCE END"
exit 0        # what it found is in this log
