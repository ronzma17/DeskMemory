#!/bin/bash
# Temporary: times DeskMemory's windows on one of GitHub's throwaway Macs, with made-up data. It presses keys and starts the app, so it refuses to run anywhere else.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
sw_vers
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/"$(uname -m | sed s/x86_64/x64/)"/bin/python3 | tail -1)
"$python" -m venv "$RUNNER_TEMP/venv" && source "$RUNNER_TEMP/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1
if ! python -m pip install -q --only-binary=:all: 'sqlcipher3>=0.6'; then
    brew install -q sqlcipher
    prefix="$(brew --prefix sqlcipher)"
    export CFLAGS="-I$prefix/include -I$prefix/include/sqlcipher" LDFLAGS="-L$prefix/lib" PKG_CONFIG_PATH="$prefix/lib/pkgconfig"
fi
python -m pip install -q -r requirements.txt psutil mss
perl -e 'alarm shift; exec @ARGV or die' 600 python tools/mac_once.py
exit 1
