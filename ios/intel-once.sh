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
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server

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

title "The Mac tests, as Intel"
(
    export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 DESKMEMORY_HOME="$(mktemp -d)"
    python -c 'import platform; print(platform.machine())'
    limit 400 python -m pytest -q -rs tests/test_mac_*.py tests/test_capture_consent.py tests/test_recorder_privacy.py \
        tests/test_merge.py tests/test_privacy*.py tests/test_watcher_privacy.py tests/test_clipboard_privacy.py \
        tests/test_diagnostics.py tests/test_manual_reports.py tests/test_settings_save_feedback.py \
        tests/test_updater.py::test_mac_quit_swap_without_reopening tests/test_update_staging.py::test_mac_private_volume_and_cleanup 2>&1 | tail -30
)
[[ $? == 0 ]] || failed+=("tests")
DESKMEMORY_HOME="$(mktemp -d)" limit 120 python -m deskmemory.mac_preview
[[ $? == 0 ]] || failed+=("OCR, Keychain and search from the code")
security delete-generic-password -s DeskMemory.local.v1 -a wrapping-key >/dev/null 2>&1
rm -rf "$HOME/Library/Application Support/DeskMemory"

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
limit 90 open "$app" &        # it waits for the answer in the window that macOS shows
opening=$!
sleep 8
picture gatekeeper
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
look Done
sleep 2
kill -0 $opening 2>/dev/null && { echo "the window is still there"; killall CoreServicesUIAgent; sleep 2; }
wait $opening; echo "open said: $?"
limit 30 open "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Security"; sleep 8
picture open-anyway
limit 100 osascript -e 'tell application "System Events" to tell process "System Settings"' -e 'repeat with e in (entire contents of window 1)' -e 'try' \
    -e 'if (role of e is "AXButton") and ((name of e is "Open Anyway") or (description of e is "Open Anyway")) then' -e 'click e' -e 'return "clicked Open Anyway"' -e 'end if' \
    -e 'end try' -e 'end repeat' -e 'return "no Open Anyway button"' -e 'end tell' 2>&1
sleep 4
picture after-open-anyway
look
limit 20 osascript -e 'tell application "System Events" to key code 53'          # whoever tries it for real goes on with a password here
sleep 1; killall CoreServicesUIAgent "System Settings" 2>/dev/null; sleep 1
pgrep -fl "$app/Contents/MacOS/DeskMemory" && { ps -axo pid,stat,command | grep "[/]DeskMemory.app/"; pkill -9 -f "^$app/Contents/MacOS/DeskMemory"; sleep 1; }
xattr -dr com.apple.quarantine "$app"

title "The first start"
start() { rm -f "$tmp/app.out" "$tmp/app.err"; limit 60 open --stdout "$tmp/app.out" --stderr "$tmp/app.err" "$app"; echo "open: $?"; }
start
python "$tools/drive_intel.py" first "$tmp"
[[ $? == 0 ]] || failed+=("first start")
sleep 3
picture first-start
look
python "$tools/drive_intel.py" agree "$tmp"
sleep 10
picture asks-for-screen
look
echo "-- what it said:"; tail -20 "$tmp/app.out" "$tmp/app.err" 2>/dev/null

title "Screen recording allowed, started again"
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
check "Quit in its menu, before recording" python "$tools/drive_intel.py" quit "$tmp"
sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, indirect_object_identifier, flags, last_modified) VALUES ('kTCCServiceScreenCapture', 'com.mydeskmemory.deskmemory', 0, 2, 4, 1, 'UNUSED', 0, $(date +%s))" || echo "TCC not written"
sudo killall tccd 2>/dev/null; killall tccd 2>/dev/null; sleep 2
start
python "$tools/drive_intel.py" first "$tmp"
sleep 4
look
picture second-start
look Allow            # "... can access this computer's screen and audio": asked once more by macOS 15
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
start; sleep 3
python "$tools/drive_intel.py" after "$tmp"
[[ $? == 0 ]] || failed+=("still there after a restart")
python "$tools/drive_intel.py" quit "$tmp"
ls -la "$HOME/Library/Logs/DiagnosticReports" 2>/dev/null | grep -i desk

title "Result"
if [[ ${#failed[@]} == 0 ]]; then echo "ALL FINE"; else printf 'FAILED: %s\n' "${failed[@]}"; fi
title "The file"
shasum -a 256 "$zip"
python3 "$tools/to_log.py" "$zip" "DeskMemory-$version-Intel.zip"
echo "INTEL-ONCE END"
[[ ${#failed[@]} == 0 ]]
