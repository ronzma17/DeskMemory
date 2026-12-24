#!/bin/bash
# Temporary, not for main (12-24): see keys_once.py.
set -eo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
root="$PWD"; tmp=$(mktemp -d); old="$tmp/old"
sw_vers
git fetch -q --depth=1 origin 9d1f36faeb33cc3ca1fb02d54bbb106586a008c8
git worktree add -q --detach "$old" FETCH_HEAD
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/"$(uname -m | sed s/x86_64/x64/)"/bin/python3 | tail -1)
"$python" -m venv "$tmp/venv"; source "$tmp/venv/bin/activate"
export PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUTF8=1 DESKMEMORY_HOME="$tmp/home"
python -m pip install -q --only-binary=:all: pillow cryptography keyring 'pyobjc-framework-Cocoa' 'pyobjc-framework-Quartz' 'sqlcipher3>=0.6' ||
    python -m pip install -q pillow cryptography keyring 'pyobjc-framework-Cocoa' 'pyobjc-framework-Quartz'
run() { (cd "$tmp" && perl -e 'alarm shift; exec @ARGV or die' 200 python "$root/ios/keys_once.py" swap "$1" "$2" $RANDOM) || echo "== $2 stopped with $?"; }
run "$old" OLD & run "$root" NEW & run "$old" OLD & run "$root" NEW &
wait
