#!/usr/bin/env bash
# Tests for scan-public-text.sh. The fake secrets are put together at run time,
# so that no token-like string is committed.
set -uo pipefail
SCAN="$(cd "$(dirname "$0")" && pwd)/scan-public-text.sh"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pass=0 fail=0
rep() { printf "%${2}s" '' | tr ' ' "$1"; }   # rep <char> <count>

# expect <exit code> <kind, or ""> <text>
expect() {
  local out rc
  printf 'first line\n%s\n' "$3" > "$T/in"
  out="$(bash "$SCAN" "$T/in" 2>&1)"; rc=$?
  if [ "$rc" = "$1" ] && { [ "$1" = 0 ] && [ -z "$out" ] || grep -qxF -- "$T/in:2: $2" <<<"$out"; } \
    && { [ "$1" = 0 ] || ! grep -qF -- "$3" <<<"$out"; }; then pass=$((pass+1))
  else fail=$((fail+1)); echo "FAIL want=$1/$2 got=$rc: $out"; fi
}
A=$(rep A 40) a=$(rep a 40)
for p in ghp gho ghu ghs ghr; do expect 1 "GitHub token" "x ${p}_$a"; done
expect 1 "GitHub token" "github""_pat_$(rep 1 22)_$a"
for p in AKIA ASIA; do expect 1 "AWS access key ID" "id=$p$(rep Q 16)"; done
expect 1 "AWS secret key" "AWS_SECRET_ACCESS_KEY=$a"
expect 1 "AWS secret key" "\"SecretAccessKey\": \"$a\""
expect 1 "AWS session token" "AWS_SESSION""_TOKEN=$a"
expect 1 "AWS session token" "\"Session""Token\": \"$a\""
expect 1 "bearer token" "Authorization: Bear""er $a"
expect 1 "password or secret variable" "PASS""WORD=hunter2hunter"
expect 1 "password or secret variable" "AZURE_CLIENT_SEC""RET=$a"
expect 1 "client secret" "client_sec""ret: $a"
expect 1 "bootstrap token" "kubeadm join --tok""en abcdef.$(rep a 16)"
expect 1 "base64-encoded PEM" "tls.key: LS0tLS1""CRUdJTi$a"
expect 1 "age secret key" "AGE-SECRET""-KEY-1$A"
expect 1 "private key" "-----BEGIN ""PRIVATE KEY-----"
expect 1 "private key" "-----BEGIN ""OPENSSH PRIVATE KEY-----"
expect 1 "JWT" "ey""J$a.ey""J$a.$a"
for k in client-certificate-data client-key-data certificate-authority-data; do
  expect 1 "kubeconfig credential" "    $k: $a=="
done
expect 1 "kubeconfig credential" "{\"client-key-data\":\"$a\"}"
expect 1 "token or password field" "    token: $a"
expect 1 "token or password field" "    password: $a"
expect 1 "Slack token" "xox""b-123456789012-$a"
expect 1 "Slack token" "https://hooks.slack"".com/services/T000/B000/$a"
expect 1 "credentials in a URL" "https://user:""hunter2@example.com/x"
expect 1 "home directory path" "cd /Users""/someone/repos"
expect 1 "home directory path" "see /home""/someone/repos"
expect 1 "home directory path" "/private/tmp/-Users""-someone-repos/x"
expect 1 "home directory path" "/host_mnt/Users""/someone/repos"
# Harmless text
expect 0 "" "~/repos/krops and \$HOME/.kube, https://example.com/home/page"
expect 0 "" "client-key-data: <removed>, token: <removed>, password: \${PASSWORD}"
expect 0 "" 'token: ${{ secrets.GITHUB_TOKEN }} and ghp_... and AGE-SECRET-KEY-1...'
expect 0 "" "oci://krops-registry:5000/krops@sha256:$a and https://127.0.0.1:6443"
expect 0 "" "https://x-access-token:\${GITHUB_TOKEN}@github.com/polarsquad/krops"
expect 0 "" "bearer token authentication, PASSWORD=\${PASSWORD} and CLIENT_SECRET=<removed>"
expect 0 "" "mise run validate: 290 passed, 0 failed"

# An error must never look clean, also when another file is.
status() { # <exit code> <label> <args>...
  local want="$1" label="$2" rc; shift 2
  bash "$SCAN" "$@" >/dev/null 2>&1; rc=$?
  if [ "$rc" = "$want" ]; then pass=$((pass+1)); else fail=$((fail+1)); echo "FAIL $label: want=$want got=$rc"; fi
}
echo clean > "$T/ok"; : > "$T/empty"; printf 'ghp_%s\n' "$a" > "$T/bad"
status 0 "clean file" "$T/ok"
status 1 "second file matches" "$T/ok" "$T/bad"
status 1 "first file matches" "$T/bad" "$T/ok"
status 2 "no argument"
status 2 "missing file" "$T/ok" "$T/none"
status 2 "empty file" "$T/empty"
status 2 "directory" "$T"
mkdir "$T/bin"; printf '#!/bin/sh\nexit 2\n' > "$T/bin/grep"; chmod +x "$T/bin/grep"
PATH="$T/bin:$PATH" status 2 "grep fails" "$T/ok"

echo "passed=$pass failed=$fail"
[ "$fail" -eq 0 ]
