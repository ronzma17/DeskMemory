# Temporary, never merged: a part of again-once.sh. Every way of opening the app's window, before and after someone has double-clicked the
# app. Then macOS's question for the permission right after a start, again and again: its program in the menu bar was gone once, just then.
title "Every way of opening its window"
menus=("menu: behind another window" "menu: minimized" "menu: hidden" "menu: closed")
clicks=("behind another window" "closed" "closed, in the Finder" "minimized" "hidden" "closed, twice in a row")
( cd "$tools" && limit 900 python reopen_app.py after "${menus[@]}" "${clicks[@]}" )
alive "every way of opening its window"
title "The same ways of the menu, now that it has been double-clicked"
( cd "$tools" && limit 400 python reopen_app.py again "${menus[@]}" )
title "After a login"
( cd "$tools" && limit 400 python reopen_app.py after "6 s after a login" "45 s after a login" && limit 100 python reopen_app.py again "menu: behind another window" )
picture after-login
limit 20 osascript -e 'quit app "TextEdit"' 2>/dev/null
alive "a login"

title "The next version asks for the permission, right after a start"
stopped
ditto "$app" "$tmp/next/DeskMemory.app"
plutil -replace CFBundleVersion -string 1.0.8 "$tmp/next/DeskMemory.app/Contents/Info.plist"
codesign --force --sign - --entitlements packaging/macos/entitlements.plist "$tmp/next/DeskMemory.app"
rm -rf "$app"; ditto "$tmp/next/DeskMemory.app" "$app"
limit 90 open "$app"
sleep 15
for n in 1 2 3; do
    hand asks || break
    hand keys "$password"
    hand click "Always Allow" front wait=8
    sleep 4
done
for n in 1 2 3 4 5 6 7; do
    echo "-- $(date +%T) time $n"
    python "$tools/drive_intel.py" first "$tmp" | grep -E "^open|^system" | cut -c1-200
    hand size DeskMemory 1000 660
    hand click "Open System Settings" front wait=30
    sleep 5
    look "Open System Settings"
    sleep 4
    alive "asking for the permission, time $n"
    limit 20 osascript -e 'quit app "System Settings"' 2>/dev/null
    stopped
    limit 60 open "$app"
    sleep 14
done
