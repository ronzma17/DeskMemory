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
signin() {    # if macOS asks for a password: the one of the second administrator
    hand asks || return 1
    picture "password-$1"
    hand fill keys maple "$password"
    picture "password-$1-filled"
    hand confirm && return 0
    picture "password-$1-refused"
    hand escape
    return 1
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

title "Can the mouse click here?"
python -m pip install -q --only-binary=:all: pyobjc-framework-ApplicationServices     # after the build, only for hand.py
limit 60 osascript -e 'display dialog "May I click here?" buttons {"Harbor"} giving up after 40' > "$tmp/dialog.txt" 2>&1 &
question=$!
sleep 4
hand windows
hand click Harbor
wait $question; cat "$tmp/dialog.txt"
grep -q "returned:Harbor" "$tmp/dialog.txt" || { echo "Not with the mouse: System Events clicks instead"; export CLICK=osascript; }
sudo sysadminctl -addUser maple -fullName "Maple Harbor" -password "$password" -admin 2>&1 | tail -2
if ! dscl . -authonly maple "$password"; then
    sudo dscl . -create /Users/maple
    sudo dscl . -create /Users/maple UserShell /bin/zsh
    sudo dscl . -create /Users/maple RealName "Maple Harbor"
    sudo dscl . -create /Users/maple UniqueID 5055
    sudo dscl . -create /Users/maple PrimaryGroupID 20
    sudo dscl . -create /Users/maple NFSHomeDirectory /Users/maple
    sudo dscl . -passwd /Users/maple "$password"
    sudo dseditgroup -o edit -a maple -t user admin
fi
dscl . -authonly maple "$password" && dseditgroup -o checkmember -m maple admin
security create-keychain -p "$password" friend.keychain && security set-keychain-settings friend.keychain && security unlock-keychain -p "$password" friend.keychain
security list-keychains -d user -s friend.keychain login.keychain; security default-keychain -s friend.keychain; security default-keychain
plutil -convert xml1 -o - /System/Library/Security/authorization.plist | grep -ioE '<key>[^<]*(gatekeeper|syspolicy|preferences\.security|privacy|tcc)[^<]*</key>' | sort -u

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
sudo log stream --style compact --info --predicate '(process == "nehelper" OR process == "nesessionmanager" OR process == "mDNSResponder" OR process == "UserNotificationCenter" OR process == "kernel") AND (eventMessage CONTAINS[c] "deskmemory" OR eventMessage CONTAINS[c] "local network" OR eventMessage CONTAINS[c] "LocalNetwork")' > "$tmp/asked.txt" 2>&1 &
noting=$!
cat /etc/hosts; hostname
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
hand click "Open Anyway" front
for n in 1 2; do
    sleep 3
    hand windows
    picture "after-open-anyway-$n"
    look "Open Anyway"
    sleep 2
    signin "open-$n"
    for _ in $(seq 1 10); do running && break 2; sleep 1; done
    look "Open Anyway"
    for _ in $(seq 1 10); do running && break 2; sleep 1; done
    hand click "Open Anyway" front wait=3
done
picture opened
look
xattr -p com.apple.quarantine "$app"
if ! running; then
    failed+=("opened by the person")
    echo "It has to be let through by hand"
    killall CoreServicesUIAgent 2>/dev/null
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
echo "-- what macOS noted:"; wc -l < "$tmp/asked.txt"; cut -c1-330 "$tmp/asked.txt" | head -60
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
    look "Open System Settings"
fi
sleep 6
echo "macOS wrote down: $(row)"
hand windows
picture screen-recording
hand switch DeskMemory
sleep 2
signin allow
sleep 3
picture allowed
echo "macOS wrote down: $(row)"
hand click "Quit & Reopen|Quit and Reopen" front wait=10 || look "Quit & Reopen"
sleep 15
hand windows
picture reopened
pgrep -fl "^$app/Contents/MacOS/DeskMemory"
look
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
    hand switch DeskMemory
    sleep 2
    signin "next-$n"
    sleep 3
    picture "next-$n"
    echo "$n, macOS wrote down: $(row)"
    hand click "Later" front wait=4
done
limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
python "$tools/drive_intel.py" quit "$tmp"
limit 60 open "$app"
python "$tools/drive_intel.py" first "$tmp"
picture next-again
look

title "Who asks about local networks"
cat > "$tmp/calls.c" <<'C'
#include <arpa/inet.h>
#include <dns_sd.h>
#include <execinfo.h>
#include <fcntl.h>
#include <netdb.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>
#define SWAP(theirs) __attribute__((used)) static struct { const void *a, *b; } swap_##theirs \
    __attribute__((section("__DATA,__interpose"))) = { (const void *)(unsigned long)&my_##theirs, (const void *)(unsigned long)&theirs };
static void say(int trace, const char *fmt, ...) {
    char line[700];
    va_list args;
    int n = snprintf(line, sizeof line, "[%d] ", getpid());
    va_start(args, fmt);
    n += vsnprintf(line + n, sizeof line - n - 1, fmt, args);
    va_end(args);
    if (n > (int)sizeof line - 2) n = sizeof line - 2;
    line[n++] = '\n';
    int fd = open("/tmp/calls.txt", O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (fd < 0) return;
    write(fd, line, n);
    if (trace) { void *at[24]; backtrace_symbols_fd(at, backtrace(at, 24), fd); }
    close(fd);
}
static const char *shown(const struct sockaddr *a, socklen_t len, char *text, size_t size) {
    char port[16] = "";
    text[0] = 0;
    if (!a) return "(nowhere)";
    if (a->sa_family != AF_INET && a->sa_family != AF_INET6) return a->sa_family == AF_UNIX ? a->sa_data : "(other)";
    getnameinfo(a, len, text, size - 8, port, sizeof port, NI_NUMERICHOST | NI_NUMERICSERV);
    strlcat(text, " ", size); strlcat(text, port, size);
    return text;
}
static int is_local(const char *name) { size_t n = name ? strlen(name) : 0; return n > 6 && (!strcasecmp(name + n - 6, ".local") || !strcasecmp(name + n - 7, ".local.")); }
static int my_getaddrinfo(const char *host, const char *port, const struct addrinfo *hints, struct addrinfo **out) {
    int r = getaddrinfo(host, port, hints, out);
    char text[128];
    say(is_local(host), "getaddrinfo %s %s -> %d %s", host ? host : "(none)", port ? port : "", r, !r && out && *out ? shown((*out)->ai_addr, (*out)->ai_addrlen, text, sizeof text) : "");
    return r;
}
SWAP(getaddrinfo)
static struct hostent *my_gethostbyname(const char *host) { struct hostent *h = gethostbyname(host); say(is_local(host), "gethostbyname %s -> %s", host, h ? h->h_name : "nothing"); return h; }
SWAP(gethostbyname)
static struct hostent *my_gethostbyaddr(const void *a, socklen_t len, int family) {
    char text[64] = "";
    inet_ntop(family, a, text, sizeof text);
    struct hostent *h = gethostbyaddr(a, len, family);
    say(1, "gethostbyaddr %s -> %s", text, h ? h->h_name : "nothing");
    if (h) for (char **x = h->h_aliases; *x; x++) say(0, "    also called %s", *x);
    return h;
}
SWAP(gethostbyaddr)
static int my_connect(int fd, const struct sockaddr *a, socklen_t len) { char text[128]; int r = connect(fd, a, len); say(0, "connect %s -> %d", shown(a, len, text, sizeof text), r); return r; }
SWAP(connect)
static ssize_t my_sendto(int fd, const void *b, size_t n, int flags, const struct sockaddr *a, socklen_t len) { char text[128]; if (a) say(1, "sendto %s", shown(a, len, text, sizeof text)); return sendto(fd, b, n, flags, a, len); }
SWAP(sendto)
static DNSServiceErrorType my_DNSServiceGetAddrInfo(DNSServiceRef *ref, DNSServiceFlags f, uint32_t i, DNSServiceProtocol p, const char *host, DNSServiceGetAddrInfoReply cb, void *c) { say(is_local(host), "DNSServiceGetAddrInfo %s", host); return DNSServiceGetAddrInfo(ref, f, i, p, host, cb, c); }
SWAP(DNSServiceGetAddrInfo)
static DNSServiceErrorType my_DNSServiceQueryRecord(DNSServiceRef *ref, DNSServiceFlags f, uint32_t i, const char *name, uint16_t type, uint16_t cl, DNSServiceQueryRecordReply cb, void *c) { say(1, "DNSServiceQueryRecord %s type %d", name, type); return DNSServiceQueryRecord(ref, f, i, name, type, cl, cb, c); }
SWAP(DNSServiceQueryRecord)
C
clang -arch x86_64 -dynamiclib -o "$tmp/calls.dylib" "$tmp/calls.c" 2>&1 | head -20
python "$tools/drive_intel.py" quit "$tmp"
rm -f /tmp/calls.txt
DYLD_INSERT_LIBRARIES="$tmp/calls.dylib" "$app/Contents/MacOS/DeskMemory" > "$tmp/direct.txt" 2>&1 &
sleep 45
cut -c1-220 /tmp/calls.txt | head -150
head -20 "$tmp/direct.txt"
python "$tools/drive_intel.py" quit "$tmp"

title "Result"
if [[ ${#failed[@]} == 0 ]]; then echo "ALL FINE"; else printf 'FAILED: %s\n' "${failed[@]}"; fi
echo "INTEL-ONCE END"
[[ ${#failed[@]} == 0 ]]
