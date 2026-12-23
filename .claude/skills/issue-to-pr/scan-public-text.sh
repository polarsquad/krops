#!/usr/bin/env bash
# scan-public-text.sh <file>... – look for secrets and home paths in text that
# the issue-to-pr skill is about to make public.
#
# Prints "<file>:<line>: <kind>" per match, never the matched value.
# Exit 0: no match. 1: at least one match. 2: a file could not be scanned; the
# text must not count as clean.
#
# It does not find host names, account IDs or unusual secrets: read the text too.
# Must run on bash 3.2 and with BSD and GNU grep.
set -uo pipefail
export LC_ALL=C

fail() { echo "scan-public-text.sh: $1; nothing counts as clean" >&2; exit 2; }
[ $# -gt 0 ] || fail "no file given"

found=0
scan() { # <kind> <extended regex> [extra grep flags]
  local lines rc
  lines="$(grep -anE ${3-} -e "$2" -- "$file" | cut -d: -f1; exit "${PIPESTATUS[0]}")"; rc=$?
  [ "$rc" -le 1 ] || fail "grep failed on $file ($1)"
  [ "$rc" -eq 0 ] || return 0
  found=1
  printf '%s\n' "$lines" | while read -r n; do printf '%s:%s: %s\n' "$file" "$n" "$1"; done
}

for file in "$@"; do
  { [ -f "$file" ] && [ -r "$file" ] && [ -s "$file" ]; } || fail "missing, unreadable or empty: $file"
  scan "GitHub token" '(gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}'
  scan "AWS access key ID" '(AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}'
  scan "AWS secret key" 'secret_?access_?key["'\'']?[[:space:]]*[:=][[:space:]]*["'\'']?[a-z0-9/+]{40}' -i
  scan "AWS session token" 'session_?token["'\'']?[[:space:]]*[:=][[:space:]]*["'\'']?[a-z0-9/+=]{16,}' -i
  scan "bearer token" 'bearer[[:space:]]+[a-z0-9+/=_.~-]{20,}' -i
  scan "password or secret variable" '(PASSWORD|PASSWD|SECRET)=["'\'']?[A-Za-z0-9+/=_.~!@#%^&*-]{8,}'
  scan "client secret" 'client_?secret["'\'']?[[:space:]]*:[[:space:]]*["'\'']?[a-z0-9+/=_.~-]{16,}' -i
  scan "bootstrap token" 'token["'\'']?[[:space:]:=]+["'\'']?[a-z0-9]{6}\.[a-z0-9]{16}([^a-z0-9]|$)'
  scan "base64-encoded PEM" 'LS0tLS1CRUdJTi'
  scan "age secret key" 'AGE-SECRET-KEY-(PQ-)?1[A-Z0-9]{20,}' -i
  scan "private key" '-----BEGIN [A-Z0-9 ]*PRIVATE KEY'
  scan "JWT" 'eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}'
  scan "kubeconfig credential" '(client-certificate-data|client-key-data|certificate-authority-data)["'\'']?[[:space:]]*:[[:space:]]*["'\'']?[A-Za-z0-9+/=]{16,}'
  scan "token or password field" '(^|[^A-Za-z0-9_-])(token|password)["'\'']?[[:space:]]*:[[:space:]]*["'\'']?[A-Za-z0-9+/=_.~-]{16,}'
  scan "Slack token" '(xox[a-z]-|xapp-)[A-Za-z0-9-]{10,}|hooks\.slack\.com/(services|workflows|triggers)/[A-Za-z0-9]'
  scan "credentials in a URL" '[A-Za-z][A-Za-z0-9+.-]*://[^]/[:space:]@:"`<>]*:[^/[:space:]@$<{*][^/[:space:]@]*@'
  scan "home directory path" '/Users/[A-Za-z0-9_]|-Users-[A-Za-z0-9_]+-|(^|[^A-Za-z0-9._-])/home/[A-Za-z0-9_]'
done
exit "$found"
