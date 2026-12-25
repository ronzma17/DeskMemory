#!/bin/bash
# Temporary, never merged: writes down when the app's programs come and go.   watch_app.sh FILE
before=
while :; do
    now=$(ps -axww -o pid=,command= | sed -n 's|^ *\([0-9]*\) /Applications/DeskMemory.app/Contents/MacOS/DeskMemory *\([a-z-]*\).*|\1 \2|p' | sed 's/ $/ tray/' | tr '\n' ',')
    [[ "$now" == "$before" ]] || echo "$(date +%T) ${now:-nothing}" >> "$1"
    before=$now
    sleep .5
done
