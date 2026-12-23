#!/bin/bash
# Temporary: tries the Mac import on one of GitHub's throwaway Macs, with the real Reminders, Calendar and
# permission windows, and made-up entries. It adds entries and clicks Allow, so it refuses to run anywhere else.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
out="$PWD/ios/build/reports"
mkdir -p "$out"
tmp=$(mktemp -d)
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
title() { echo; echo "######## $(date +%T) $*"; }
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }

title "This Mac"
sw_vers; csrutil status; readlink /etc/localtime; defaults read -g AppleLanguages | tr -d '\n '; echo
echo "ENTITLEMENTS that tccd knows:"
strings -a /System/Library/PrivateFrameworks/TCC.framework/Support/tccd | grep personal-information

title "What the permission windows say"
python3 - <<'PY'
import glob, json, plistlib, re, subprocess
places = {"Mac": ""}
for r in json.loads(subprocess.check_output(["xcrun", "simctl", "list", "runtimes", "-j"]))["runtimes"]:
    if r.get("isAvailable") and "iOS" in r["name"]:
        places["iOS " + r["version"].split(".")[0]] = r.get("runtimeRoot") or r["bundlePath"] + "/Contents/Resources/RuntimeRoot"
LANGS = {"en", "zh_CN", "zh_TW", "zh_HK", "zh-Hans", "zh-Hant"}
for name, root in places.items():
    base = root + "/System/Library/PrivateFrameworks/TCC.framework"
    files = [f for kind in ("loctable", "strings") for f in glob.glob(base + "/**/*." + kind, recursive=True)]
    print("==", name, len(files), "files")
    for f in files:
        try:
            with open(f, "rb") as h:
                data = plistlib.load(h)
        except Exception as e:
            print("unreadable", f, type(e).__name__)
            continue
        part = re.search(r"/([^/]+)\.lproj/", f)
        for lang, texts in (data.items() if f.endswith("loctable") else [(part[1] if part else "?", data)]):
            if lang in LANGS and isinstance(texts, dict):
                for key, text in sorted(texts.items()):
                    if re.search(r"Reminders|Calendar|ALLOW|DENY|_OK", key):
                        print(name, lang, key, "=", json.dumps(text, ensure_ascii=False))
PY

title "The app is built in the background"
(
    set -e
    python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/"$(uname -m | sed s/x86_64/x64/)"/bin/python3 | tail -1)
    "$python" -m venv "$tmp/venv"
    source "$tmp/venv/bin/activate"
    export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
    if ! python -m pip install -q --only-binary=:all: 'sqlcipher3>=0.6'; then
        brew install -q sqlcipher
        prefix="$(brew --prefix sqlcipher)"
        export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher" LDFLAGS="-L$prefix/lib" PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
    fi
    python -m pip install -q -r requirements.txt 'pyinstaller>=6'
    echo 'import sys; sys.stdout and sys.stdout.reconfigure(line_buffering=True)' >> packaging/macos/pairtest_runtime.py
    bash packaging/macos/build.sh --pair-test
) > "$tmp/build.log" 2>&1 &
building=$!

title "A small helper app that adds the made-up entries"
cat > "$tmp/Helper.swift" <<'SWIFT'
import EventKit
import Foundation

@main struct Helper {
    static var lines: [String] = []
    static func say(_ text: String) {
        lines.append(text)
        try? lines.joined(separator: "\n").write(toFile: CommandLine.arguments[2], atomically: true, encoding: .utf8)
    }
    static let gregorian = Calendar(identifier: .gregorian)
    static let name = "DeskMemory Test"

    static func reminders(_ store: EKEventStore) async -> [EKReminder] {
        let lists = store.calendars(for: .reminder)
        guard !lists.isEmpty else { return [] }
        return await withCheckedContinuation { answer in
            store.fetchReminders(matching: store.predicateForReminders(in: lists)) { answer.resume(returning: $0 ?? []) }
        }
    }

    static func events(_ store: EKEventStore) -> [EKEvent] {
        let calendars = store.calendars(for: .event).filter { $0.title == name }
        guard !calendars.isEmpty else { return [] }
        return store.events(matching: store.predicateForEvents(withStart: .now.addingTimeInterval(-86400), end: .now.addingTimeInterval(30 * 86400), calendars: calendars))
    }

    static func dump(_ store: EKEventStore) async {
        for r in await reminders(store).sorted(by: { ($0.title ?? "") < ($1.title ?? "") }) {
            say("REMINDER \(r.title ?? "") | due \(r.dueDateComponents?.description ?? "none") | item zone \(r.timeZone?.identifier ?? "none") | done \(r.isCompleted) | priority \(r.priority) | notes \(r.notes?.debugDescription ?? "-") | url \(r.url?.absoluteString ?? "-") | alarms \(r.alarms?.count ?? 0) | rules \(r.recurrenceRules?.count ?? 0) | changed \(r.lastModifiedDate?.timeIntervalSince1970 ?? 0) | id \(r.calendarItemExternalIdentifier ?? "-")")
        }
        for e in events(store) {
            say("EVENT \(e.title ?? "") | \(e.startDate.timeIntervalSince1970) - \(e.endDate.timeIntervalSince1970) | all day \(e.isAllDay) | place \(e.location ?? "-") | url \(e.url?.absoluteString ?? "-") | changed \(e.lastModifiedDate?.timeIntervalSince1970 ?? 0) | id \(e.calendarItemExternalIdentifier ?? "-")")
        }
    }

    static func folder(_ store: EKEventStore, _ type: EKEntityType, _ usual: EKCalendar?) throws -> EKCalendar {
        let made = EKCalendar(for: type, eventStore: store)
        made.title = name
        made.cgColor = CGColor(red: 1, green: 0, blue: 0, alpha: 1)
        guard let source = usual?.source ?? store.sources.first(where: { $0.sourceType == .local }) ?? store.sources.first
        else { throw CocoaError(.featureUnsupported) }
        made.source = source
        try store.saveCalendar(made, commit: true)
        return made
    }

    static func add(_ store: EKEventStore) throws {
        let list = try folder(store, .reminder, store.defaultCalendarForNewReminders())
        func remind(_ title: String, _ due: DateComponents? = nil, _ edit: (EKReminder) -> Void = { _ in }) throws {
            let item = EKReminder(eventStore: store)
            item.title = title
            item.calendar = list
            item.dueDateComponents = due
            edit(item)
            try store.save(item, commit: true)
        }
        let morning = DateComponents(calendar: gregorian, year: 2026, month: 12, day: 24, hour: 9, minute: 5)
        var theirs = morning
        theirs.timeZone = TimeZone(identifier: "Asia/Shanghai")
        try remind("Someday")
        try remind("That day", DateComponents(calendar: gregorian, year: 2026, month: 12, day: 24))
        try remind("That morning", morning)
        try remind("Their morning", theirs)
        try remind("Every Thursday", morning) {
            $0.notes = "Two\nlines"
            $0.priority = 1
            $0.addRecurrenceRule(EKRecurrenceRule(
                recurrenceWith: .weekly, interval: 1, daysOfTheWeek: [EKRecurrenceDayOfWeek(.thursday)], daysOfTheMonth: nil,
                monthsOfTheYear: nil, weeksOfTheYear: nil, daysOfTheYear: nil, setPositions: nil, end: nil))
        }
        try remind("With a link") { $0.url = URL(string: "https://example.com/list") }
        try remind("Finished") { $0.isCompleted = true }

        let calendar = try folder(store, .event, store.defaultCalendarForNewEvents)
        let today = gregorian.startOfDay(for: .now)
        func at(_ day: Int, _ hour: Int) -> Date { gregorian.date(byAdding: DateComponents(day: day, hour: hour), to: today)! }
        func plan(_ title: String, _ from: Date, _ to: Date, _ edit: (EKEvent) -> Void) throws {
            let item = EKEvent(eventStore: store)
            item.title = title
            item.calendar = calendar
            item.startDate = from
            item.endDate = to
            edit(item)
            try store.save(item, span: .futureEvents, commit: true)
        }
        try plan("Coffee", at(1, 15), at(1, 16)) { $0.location = "Café"; $0.url = URL(string: "https://example.com/coffee") }
        try plan("Hike", at(2, 0), at(3, 12)) { $0.isAllDay = true }
        try plan("Standup", at(1, 9), at(1, 10)) {
            $0.addRecurrenceRule(EKRecurrenceRule(recurrenceWith: .daily, interval: 1, end: EKRecurrenceEnd(occurrenceCount: 3)))
        }
    }

    static func change(_ store: EKEventStore) async throws {
        for r in await reminders(store) {
            switch r.title {
            case "Someday", "Every Thursday": r.isCompleted = true
            case "That day": r.title = "That day, renamed"
            case "That morning": try store.remove(r, commit: true); continue
            case "Finished": r.isCompleted = false
            default: continue
            }
            try store.save(r, commit: true)
        }
        for e in events(store) where e.title == "Coffee" {
            e.startDate += 3600
            e.endDate += 3600
            try store.save(e, span: .thisEvent, commit: true)
        }
    }

    static func main() async {
        let mode = CommandLine.arguments[1], asking = EKEventStore()
        say("\(mode): allowed before: reminders \(EKEventStore.authorizationStatus(for: .reminder).rawValue), events \(EKEventStore.authorizationStatus(for: .event).rawValue)")
        do { say("reminders allowed: \(try await asking.requestFullAccessToReminders())") } catch { say("reminders: \(error)") }
        do { say("events allowed: \(try await asking.requestFullAccessToEvents())") } catch { say("events: \(error)") }
        let store = EKEventStore()
        say("accounts: \(store.sources.map { "\($0.title) (\($0.sourceType.rawValue))" }), lists \(store.calendars(for: .reminder).map(\.title)), calendars \(store.calendars(for: .event).map(\.title)), usual list \(store.defaultCalendarForNewReminders()?.title ?? "none"), usual calendar \(store.defaultCalendarForNewEvents?.title ?? "none")")
        do {
            if mode == "add" { try add(store) }
            if mode == "change" { try await change(store) }
        } catch { say("FAILED \(error)") }
        if mode != "ask" { await dump(EKEventStore()) }
        say("END")
    }
}
SWIFT
helper() {  # name, identifier, codesign options
    local app="$tmp/$1.app"
    mkdir -p "$app/Contents/MacOS"
    cp "$tmp/Helper" "$app/Contents/MacOS/Helper"
    cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$2</string><key>CFBundleName</key><string>$1</string>
<key>CFBundleExecutable</key><string>Helper</string><key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>14.0</string><key>LSUIElement</key><true/>
<key>NSRemindersFullAccessUsageDescription</key><string>Made-up reminders for a test.</string>
<key>NSCalendarsFullAccessUsageDescription</key><string>Made-up events for a test.</string>
</dict></plist>
PLIST
    codesign --force --sign - "${@:3}" "$app"
}
xcrun swiftc -parse-as-library "$tmp/Helper.swift" -o "$tmp/Helper" 2>&1 | grep -v "warning:" | tail -20
helper Seeder com.mydeskmemory.test.seeder
run_helper() {  # app, mode, seconds
    local answer="$tmp/$1-$2.txt"
    rm -f "$answer"
    open -n -g "$tmp/$1.app" --args "$2" "$answer"
    for _ in $(seq 1 "$3"); do
        grep -q "^END" "$answer" 2>/dev/null && break
        sleep 1
    done
    echo "-- $1 $2:"; cat "$answer" 2>/dev/null || echo "(no answer)"; echo
}

# Clicks Allow, like a person would, and keeps a picture of every window it answered.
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
    set said to ""
    tell application "System Events"
        repeat with p in (processes whose name is "UserNotificationCenter" or name is "universalAccessAuthWarn")
            repeat with w in windows of p
                set said to said & "WINDOW " & my joined(value of static texts of w) & " [" & my joined(name of buttons of w) & "]"
                if (item 1 of argv) is "click" then
                    repeat with b in buttons of w
                        if (name of b) starts with "Allow" or (name of b) is "OK" then
                            set said to said & " -> " & (name of b)
                            click b
                            exit repeat
                        end if
                    end repeat
                end if
                set said to said & linefeed
            end repeat
        end repeat
    end tell
    return said
end run
AS
(
    n=0
    while sleep 1; do
        seen=$(limit 20 osascript "$tmp/look.applescript" look 2>&1)
        [[ -z "$seen" ]] && continue
        n=$((n + 1))
        (( n > 60 )) && break
        sleep 1
        screencapture -x "$out/mac-window-$n.png"
        echo "$(date +%T) $(limit 20 osascript "$tmp/look.applescript" click 2>&1)" >> "$tmp/windows.txt"
    done
) &
clicking=$!
trap 'kill $clicking 2>/dev/null' EXIT

title "Adding the entries"
open -g -a Reminders; open -g -a Calendar; sleep 8
screencapture -x "$out/mac-apps.png"
for name in Reminders Calendar; do      # their welcome pages, if there are any
    limit 20 osascript -e "tell application \"System Events\" to tell process \"$name\"" -e 'set said to name of every window as text' \
        -e 'repeat with b in {"Continue", "Not Now"}' -e 'try' -e 'click button b of sheet 1 of window 1' -e 'end try' \
        -e 'try' -e 'click button b of window 1' -e 'end try' -e 'end repeat' -e 'return said' -e 'end tell' 2>&1
done
run_helper Seeder add 60
if ! grep -q "reminders allowed: true" "$tmp/Seeder-add.txt" 2>/dev/null; then
    echo "The windows could not be answered. What is there, and who may click:"
    cat "$tmp/windows.txt" 2>/dev/null
    osascript -e 'tell application "System Events" to get name of every process whose background only is false' 2>&1 | head -5
    osascript -e 'tell application "System Events" to get {name, count of windows} of every process' 2>&1 | head -5
    # This Mac is thrown away after the run: answer for the person in its own settings
    for id in com.mydeskmemory.test.seeder com.mydeskmemory.deskmemory; do
        for service in kTCCServiceReminders kTCCServiceCalendar; do
            sqlite3 "$HOME/Library/Application Support/com.apple.TCC/TCC.db" "INSERT OR REPLACE INTO access (service, client, client_type, auth_value, auth_reason, auth_version, indirect_object_identifier, flags, last_modified) VALUES ('$service', '$id', 0, 2, 4, 1, 'UNUSED', 0, $(date +%s))"
        done
    done
    killall tccd
    sleep 2
    run_helper Seeder add 60
fi

title "One made by the Reminders app itself"
limit 60 osascript -e 'tell application "Reminders"' -e 'make new reminder with properties {name:"From the app", body:"Its own note", due date:((current date) + 1 * days), priority:5}' \
    -e 'make new reminder with properties {name:"From the app, all day", allday due date:((current date) + 2 * days)}' -e 'end tell' 2>&1
run_helper Seeder dump 60
cp "$tmp/Seeder-dump.txt" "$tmp/before.txt"

title "Does the signed app need one more line for Reminders?"
cp packaging/macos/entitlements.plist "$tmp/now.plist"
cp packaging/macos/entitlements.plist "$tmp/more.plist"
/usr/libexec/PlistBuddy -c 'Add :com.apple.security.personal-information.reminders bool true' "$tmp/more.plist"
helper Hardened com.mydeskmemory.test.hardened --options runtime --entitlements "$tmp/now.plist"
helper HardenedMore com.mydeskmemory.test.hardenedmore --options runtime --entitlements "$tmp/more.plist"
codesign -d --entitlements - "$tmp/HardenedMore.app" 2>&1 | grep -E "Key|flags" | head
run_helper Hardened ask 40
run_helper HardenedMore ask 40
log show --last 3m --style compact --predicate 'subsystem == "com.apple.TCC" AND (eventMessage CONTAINS "personal-information" OR eventMessage CONTAINS "hardened")' 2>/dev/null | cut -c1-400 | tail -20

title "Building the app"
wait $building; echo "build: $?"
tail -5 "$tmp/build.log"
app=$(ls -d dist/mac-*/pair-test.*/DeskMemory.app | tail -1)
codesign -d --entitlements - "$app" 2>&1 | head -12

title "The app imports"
open -n -g --stdout "$tmp/app.out" --stderr "$tmp/app.err" "$app" --args ui --no-browser
cat > "$tmp/drive.py" <<'PY'
import json, re, subprocess, sys, time, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
tmp, out = Path(sys.argv[1]), Path(sys.argv[2])
for _ in range(90):
    found = re.search(r"http://127\.0\.0\.1:(\d+)/\?t=(\S+)", (tmp / "app.out").read_text() if (tmp / "app.out").exists() else "")
    if found:
        break
    time.sleep(1)
else:
    sys.exit("the app gave no address:\n" + (tmp / "app.err").read_text()[-3000:])
base, token = f"http://127.0.0.1:{found[1]}", found[2]


def ask(path, body=None):
    request = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Token": token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as answer:
        return json.load(answer)


def show(what):
    print("--", what)
    todos = ask("/api/loops")
    for x in sorted(todos.get("open", []), key=lambda x: x["text"]):
        print("TO-DO", json.dumps({k: x.get(k) for k in ("text", "due", "time", "repeat", "priority", "notes", "url", "list")}, ensure_ascii=False))
    print("ticked:", sorted(x["text"] for x in todos.get("done", [])))
    today = datetime.now()
    for e in ask(f"/api/events?from={today:%Y-%m-%d}&to={today + timedelta(days=9):%Y-%m-%d}")["events"]:
        print("EVENT", json.dumps(e, ensure_ascii=False))


print("offered:", ask("/api/import", {"action": "sources"}))
began = time.time()
print("click:", ask("/api/import", {"action": "connect", "source": "apple"})["job"])
while time.time() - began < 130:
    state = ask("/api/import", {"action": "sources"})
    if not state["job"].get("running"):
        break
    time.sleep(1)
print(f"after {time.time() - began:.0f} s:", state["job"], state["connected"])
show("imported")
read = time.time()
subprocess.run(["open", "-n", "-g", str(tmp / "Seeder.app"), "--args", "change", str(tmp / "change.txt")])
time.sleep(max(20, 63 - (time.time() - read)))
print((tmp / "change.txt").read_text())
print("again:", ask("/api/import", {"action": "refresh"}))
show("after the changes over there")
print("undo:", ask("/api/import", {"action": "undo", "source": "apple"}))
show("undone")
PY
limit 330 "$tmp/venv/bin/python" "$tmp/drive.py" "$tmp" "$out"
echo "-- the app said:"; tail -20 "$tmp/app.err"; grep -v "http://" "$tmp/app.out" | tail -20
run_helper Seeder dump 60
echo "Did anything change over there because of the import and the undo?"
diff <(grep -E "^(REMINDER|EVENT)" "$tmp/change.txt") <(grep -E "^(REMINDER|EVENT)" "$tmp/Seeder-dump.txt") && echo "no, all the same"

pkill -f "$app/Contents/MacOS/DeskMemory"
title "The Mac tests that run after a merge"
(
    source "$tmp/venv/bin/activate"
    export PYTHONUTF8=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 DESKMEMORY_HOME="$(mktemp -d)"
    limit 420 python -m pytest -q -rs tests/test_mac_*.py tests/test_outside.py tests/test_phone_import.py tests/test_importing.py \
        tests/test_updater.py::test_mac_quit_swap_without_reopening tests/test_update_staging.py::test_mac_private_volume_and_cleanup 2>&1 | tail -40
)

title "The windows that were answered"
cat "$tmp/windows.txt" 2>/dev/null
ls "$out"
echo "MAC-ONCE END"
