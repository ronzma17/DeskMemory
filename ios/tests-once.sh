#!/bin/bash
# Temporary, never merged: the desktop app's tests on one of GitHub's throwaway Macs, before the change goes to main.   changed|workflow
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
title() { echo; echo "######## $(date +%T) $*"; }
limit() { perl -e 'alarm shift; exec @ARGV or die' "$@"; }
sw_vers | tr '\n' ' '; uname -m
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
"$python" -m venv "$RUNNER_TEMP/venv" && source "$RUNNER_TEMP/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
if ! python -m pip install -q --only-binary=:all: 'sqlcipher3>=0.6'; then
    brew install -q sqlcipher
    prefix="$(brew --prefix sqlcipher)"
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher" LDFLAGS="-L$prefix/lib" PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
fi
python -m pip install -q -r requirements.txt 'pyinstaller>=6' pytest
run() {
    title "$*"
    DESKMEMORY_HOME="$(mktemp -d)" limit 420 python -m pytest -q -rs "$@" 2>&1 | tail -60
    echo "=> ended with ${PIPESTATUS[0]}"
}
if [[ "$1" == changed ]]; then
    run tests/test_spare.py -v
    run tests/test_mac_*.py
    run tests/test_clipboard*.py tests/test_snip.py tests/test_appwindow.py tests/test_window_close.py tests/test_windows_launch_intent.py tests/test_opening.py
    run tests/test_earlier_memories.py tests/test_phone_tray.py tests/test_quicksearch.py tests/test_rescue_app.py tests/test_smart_plan_cache.py \
        tests/test_smart_storage.py tests/test_uploads.py tests/test_capture_consent.py tests/test_smart_browser.py tests/test_smart_storage_ui.py \
        tests/test_summary_ui.py tests/test_update_ui.py
else
    run tests/test_mac_*.py tests/test_updater.py::test_mac_quit_swap_without_reopening tests/test_update_staging.py::test_mac_private_volume_and_cleanup
    run tests/test_capture_consent.py tests/test_recorder_privacy.py tests/test_merge.py tests/test_privacy*.py tests/test_watcher_privacy.py \
        tests/test_clipboard_privacy.py tests/test_diagnostics.py tests/test_manual_reports.py tests/test_settings_save_feedback.py
    title "mac_preview"
    DESKMEMORY_HOME="$(mktemp -d)" limit 120 python -m deskmemory.mac_preview; echo "=> ended with $?"
    run tests/test_verification_codes.py tests/test_gift_access.py tests/test_gift_ui.py tests/test_subscription_bridge.py tests/test_subscription_ui.py tests/test_purchase_ui.py
    title "Build"
    limit 600 bash packaging/macos/build.sh --preview 2>&1 | tail -8; echo "=> ended with ${PIPESTATUS[0]}"
fi
title "DONE"
