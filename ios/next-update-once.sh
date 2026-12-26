#!/bin/bash
# Temporary, never merged: the public Mac app finds, downloads and installs a newer version by itself, on one of GitHub's
# throwaway Macs. There is no signed newer version yet. A stand-in for GitHub offers the public, signed app once more
# under the next version's name. WAY=restart: "Install and restart". WAY=quit: Quit in the menu bar, then open it again.
set -o pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]] || { echo "Only for GitHub's own Macs"; exit 1; }
cd "$(dirname "$0")/.."
export FROM=1.0.8 NEXT=1.0.9 TMP=$(mktemp -d)
app=/Applications/DeskMemory.app
title() { echo; echo "######## $(date +%T) $*"; }
sw_vers | tr '\n' ' '; uname -m; csrutil status; spctl --status
relay=$(sed -n 's|^DEFAULT_RELAY = "https://\(.*\)"|\1|p' deskmemory/config.py)
printf "0.0.0.0 %s\n:: %s\n" "$relay" "$relay" | sudo tee -a /etc/hosts >/dev/null    # nothing from here reaches the real server
python=$(ls -d "${RUNNER_TOOL_CACHE:-/Users/runner/hostedtoolcache}"/Python/3.12*/arm64/bin/python3 | tail -1)

title "The public $FROM, the way a person installs it"
curl -fsSLo "$TMP/from.dmg" "https://github.com/ronzma17/DeskMemory/releases/download/v$FROM/DeskMemory-$FROM-macos-arm64.dmg" || exit 1
curl -fsSL "https://github.com/ronzma17/DeskMemory/releases/download/v$FROM/DeskMemory-$FROM-macos-arm64.dmg.sha256"; shasum -a 256 "$TMP/from.dmg"
rm -rf "$app"; mkdir -p "$TMP/volume"
hdiutil attach -quiet -readonly -nobrowse -mountpoint "$TMP/volume" "$TMP/from.dmg" && ditto "$TMP/volume/DeskMemory.app" "$app"
hdiutil detach -quiet "$TMP/volume"
codesign -dv "$app" 2>&1 | grep -E "TeamIdentifier|Identifier="; spctl --assess --type execute -v "$app" 2>&1

title "A Mac like most people's: no certificates of Homebrew or python.org"
for f in /opt/homebrew/etc/openssl*/cert.pem /opt/homebrew/etc/ca-certificates/cert.pem /usr/local/etc/openssl*/cert.pem /usr/local/etc/ca-certificates/cert.pem /Library/Frameworks/Python.framework/Versions/*/etc/openssl/cert.pem; do
    [[ -e "$f" || -L "$f" ]] && sudo mv "$f" "$f.away" && echo "away: $f"
done

title "A stand-in for GitHub that has $NEXT"
names="api.github.com github.com release-assets.githubusercontent.com"
# One file with all extensions: "-addext" next to openssl's own defaults writes some of them twice, and macOS refuses that.
cat > "$TMP/certs.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
[dn]
CN = Test root of this run
[ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[site]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = $(for n in $names; do printf "DNS:%s," "$n"; done | sed 's/,$//')
EOF
openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 30 -config "$TMP/certs.cnf" -extensions ca -keyout "$TMP/ca.key" -out "$TMP/ca.pem" 2>/dev/null
openssl req -new -newkey rsa:2048 -nodes -config "$TMP/certs.cnf" -subj "/CN=github.com" -keyout "$TMP/site.key" -out "$TMP/site.csr" 2>/dev/null
openssl x509 -req -in "$TMP/site.csr" -CA "$TMP/ca.pem" -CAkey "$TMP/ca.key" -CAcreateserial -days 30 -sha256 -extfile "$TMP/certs.cnf" -extensions site -out "$TMP/site.pem" 2>/dev/null
openssl version; openssl x509 -in "$TMP/ca.pem" -noout -text | grep -A1 "X509v3"; openssl verify -x509_strict -CAfile "$TMP/ca.pem" "$TMP/site.pem"
sudo security authorizationdb write com.apple.trust-settings.admin allow 2>&1 | tail -1
perl -e 'alarm shift; exec @ARGV' 60 sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain "$TMP/ca.pem" && echo "the test root is trusted"
sudo -E "$python" tools/pretend_github.py > "$TMP/server.txt" 2>&1 &
sleep 2
echo "127.0.0.1 $names" | sudo tee -a /etc/hosts >/dev/null
sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder
curl -sS --cacert "$TMP/ca.pem" -o /dev/null -w "the stand-in answers: %{http_code}\n" "https://api.github.com/repos/ronzma17/DeskMemory/releases?per_page=30"

title "$FROM updates itself ($WAY)"
perl -e 'alarm shift; exec @ARGV or die' 600 "$python" tools/next_update.py "$WAY"
code=$?
title "What the app asked the stand-in for"
cat "$TMP/server.txt"
title "Its log"
tail -30 "$HOME/Library/Application Support/DeskMemory/deskmemory.log" 2>/dev/null
ls -t "$HOME/Library/Logs/DiagnosticReports" 2>/dev/null | grep -i deskmemory | head -5
sudo sed -i '' '/release-assets.githubusercontent.com/d' /etc/hosts
title "END, code $code"
exit $code
