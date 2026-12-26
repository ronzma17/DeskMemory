#!/bin/bash
# Temporary, never merged: older public Mac apps update themselves on one of GitHub's throwaway Macs.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
title() { echo; echo "######## $(date +%T) $*"; }
tmp=$(mktemp -d)
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
sw_vers | tr '\n' ' '; uname -m
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)
app=/Applications/DeskMemory.app
certs=()
for f in /opt/homebrew/etc/openssl*/cert.pem /opt/homebrew/etc/ca-certificates/cert.pem /usr/local/etc/openssl*/cert.pem /usr/local/etc/ca-certificates/cert.pem /Library/Frameworks/Python.framework/Versions/*/etc/openssl/cert.pem; do
    [[ -e "$f" || -L "$f" ]] && certs+=("$f")
done
away() { for f in "${certs[@]}"; do sudo mv "$f" "$f.away"; done; }
back() { for f in "${certs[@]}"; do sudo mv "$f.away" "$f"; done; }
put() {     # the public app of that version, the way a person installs it
    [[ -f "$tmp/$1.dmg" ]] || curl -fsSLo "$tmp/$1.dmg" "https://github.com/ronzma17/DeskMemory/releases/download/v$1/DeskMemory-$1-macos-arm64.dmg"
    rm -rf "$app"; mkdir -p "$tmp/volume"
    hdiutil attach -quiet -readonly -nobrowse -mountpoint "$tmp/volume" "$tmp/$1.dmg" && ditto "$tmp/volume/DeskMemory.app" "$app"
    hdiutil detach -quiet "$tmp/volume"
}
run() { perl -e 'alarm shift; exec @ARGV or die' 400 "$python" tools/mac_update.py "$app" "$1"; }
for version in $VERSIONS; do
    title "$version, on a Mac like most people's: no certificates where the app looks for them"
    put "$version"; away
    curl -sS -o /dev/null -w "the Mac itself reaches GitHub: %{http_code}\n" https://api.github.com/zen
    run check
    back
    [[ "$version" == 1.0.3 ]] && continue
    title "$version, on a Mac that has them (Homebrew)"
    run update
done
title "DONE"
