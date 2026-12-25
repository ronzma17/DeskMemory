#!/bin/bash
# Temporary, never merged: the connections on GitHub's throwaway Macs, with made-up data only.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
title() { echo; echo "######## $(date +%T) $*"; }
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
sw_vers | tr '\n' ' '; uname -m
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$RUNNER_TEMP/venv" && source "$RUNNER_TEMP/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
if ! python -m pip install -q --only-binary=:all: 'sqlcipher3>=0.6'; then
    brew install -q sqlcipher
    prefix="$(brew --prefix sqlcipher)"
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher" LDFLAGS="-L$prefix/lib" PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
fi
python -m pip install -q -r requirements.txt

if [[ "$1" == app ]]; then
    title "Package the app"
    python -m pip install -q 'pyinstaller>=6'
    bash packaging/macos/build.sh --preview 2>&1 | tail -2
    ditto -x -k dist/mac-arm64/DeskMemory-*-arm64-local.zip "$RUNNER_TEMP/app"
    title "The packaged app"
    perl -e 'alarm shift; exec @ARGV or die' 300 python tools/mac_app.py "$RUNNER_TEMP/app/DeskMemory.app/Contents/MacOS/DeskMemory"
    title "DONE $?"
    exit 0
fi

python -m pip install -q playwright pytest-xdist zxing-cpp -r server/requirements.txt httpx
python -m playwright install chromium webkit > "$RUNNER_TEMP/browsers.txt" 2>&1 || tail -5 "$RUNNER_TEMP/browsers.txt"
pages="tests/test_connect_ui.py tests/test_connect_apps_ui.py tests/test_chat_ui_memory.py"
title "The tests"
python -m pytest -q -n 3 $pages tests/test_connect.py tests/test_connect_apps.py tests/test_mailbox.py tests/test_calendars.py tests/test_team_connect.py \
    tests/test_redact.py tests/test_live.py tests/test_learn.py server/tests/test_app_with_claude.py server/tests/test_assistant.py 2>&1 | tail -40
title "The pages in WebKit, which the Mac app shows them with"
PYTHONPATH="$PWD/tools" python -m pytest -q -n 3 -p webkit_instead $pages 2>&1 | tail -40
title "What the services say about themselves (nobody signs in)"
python tools/mac_hosts.py
title "Pictures"
PYTHONPATH="$PWD/tools:$PWD/tests:$PWD" python tools/mac_shots.py "$RUNNER_TEMP/shots"
for f in "$RUNNER_TEMP"/shots/*.jpg; do python ios/to_log.py "$f" "$(basename "$f")"; done
title "DONE"
