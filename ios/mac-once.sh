#!/bin/bash
# Temporary, never merged: the recovery page on GitHub's throwaway Macs, with made-up data only.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
title() { echo; echo "######## $(date +%T) $*"; }
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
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
    bash packaging/macos/build.sh --preview > "$RUNNER_TEMP/build.log" 2>&1 || { tail -40 "$RUNNER_TEMP/build.log"; exit 1; }
    sudo rm -rf /Applications/DeskMemory.app
    ditto -x -k dist/mac-arm64/DeskMemory-*-arm64-local.zip /Applications || exit 1
    python -m pip install -q --only-binary=:all: pyobjc-framework-ApplicationServices     # after the build, only for hand.py
    export DM_PASSWORD="maple$RANDOM"      # this Mac is thrown away after the run
    security create-keychain -p "$DM_PASSWORD" dm.keychain && security set-keychain-settings dm.keychain && security unlock-keychain -p "$DM_PASSWORD" dm.keychain
    security list-keychains -d user -s dm.keychain login.keychain; security default-keychain -s dm.keychain; security default-keychain
    title "Can the mouse click here?"
    limit 60 osascript -e 'display dialog "May I click here?" buttons {"Harbor"} giving up after 40' > "$RUNNER_TEMP/dialog.txt" 2>&1 &
    question=$!
    sleep 4
    python ios/hand.py click Harbor
    wait $question; cat "$RUNNER_TEMP/dialog.txt"
    grep -q "returned:Harbor" "$RUNNER_TEMP/dialog.txt" || { echo "Not with the mouse: System Events clicks instead"; export CLICK=osascript; }
    title "The packaged app"
    limit 1100 python -u tools/ci_rescue_mac.py "${@:2}"
    title "DONE $?"
    exit 0
fi

python -m pip install -q playwright pytest-xdist zxing-cpp -r server/requirements.txt httpx
python -m playwright install chromium webkit > "$RUNNER_TEMP/browsers.txt" 2>&1 || tail -5 "$RUNNER_TEMP/browsers.txt"
export DESKMEMORY_HOME="$(mktemp -d)"
pages="tests/test_rescue_page.py tests/test_settings_damaged.py tests/test_sign_in_over.py"
title "The tests"
python -m pytest -q -rs -n 3 $pages tests/test_rescue.py tests/test_rescue_app.py tests/test_key_creation.py tests/test_settings_busy.py tests/test_forget.py \
    tests/test_team.py tests/test_smart_media.py tests/test_store.py server/tests/test_sign_in_lasts.py server/tests/test_account_writes.py server/tests/test_waiting.py 2>&1 | tail -40
title "The pages in WebKit, which the Mac app shows them with"
PYTHONPATH="$PWD/tools" python -m pytest -q -n 3 -p webkit_instead $pages 2>&1 | tail -40
title "What GitHub checks on a Mac after a push to main"
python -m pytest -q -rs tests/test_mac_*.py tests/test_updater.py::test_mac_quit_swap_without_reopening tests/test_update_staging.py::test_mac_private_volume_and_cleanup 2>&1 | tail -12
python -m pytest -q -rs -n 3 tests/test_capture_consent.py tests/test_recorder_privacy.py tests/test_merge.py tests/test_privacy*.py tests/test_watcher_privacy.py tests/test_clipboard_privacy.py \
    tests/test_diagnostics.py tests/test_manual_reports.py tests/test_settings_save_feedback.py tests/test_verification_codes.py tests/test_gift_access.py tests/test_gift_ui.py \
    tests/test_subscription_bridge.py tests/test_subscription_ui.py tests/test_purchase_ui.py \
    server/tests/test_billing.py server/tests/test_beta_billing.py server/tests/test_plan_transitions.py server/tests/test_paid_downgrade.py 2>&1 | tail -12
limit 300 python -m deskmemory.mac_preview 2>&1 | tail -5
title "DONE"
