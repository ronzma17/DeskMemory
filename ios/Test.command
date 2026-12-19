#!/bin/bash
# Rebuild and test on a disposable simulator, then reveal the report on this Mac.
set -eu
cd "$(dirname "$0")"
trap 'if [[ -d build/reports ]]; then open build/reports; fi' EXIT
bash test-simulator.sh
