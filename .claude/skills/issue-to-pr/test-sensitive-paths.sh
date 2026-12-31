#!/usr/bin/env bash
# Tests for sensitive-paths.sh: each path on its own, as if a diff touched only it.
set -uo pipefail
FILTER="$(cd "$(dirname "$0")" && pwd)/sensitive-paths.sh"
pass=0 fail=0
expect() {   # expect <expected output> <path>
  local out rc
  out="$(bash "$FILTER" <<<"$2")"; rc=$?
  if [ "$rc" = 0 ] && [ "$out" = "$1" ]; then pass=$((pass+1))
  else fail=$((fail+1)); echo "FAIL $2: want '$1', got '$out' (exit $rc)"; fi
}
for p in scripts/toolbox-run.sh .gitignore .dockerignore \
  bootstrap-rs/toolbox-entrypoint.sh bootstrap-rs/src/teardown.rs \
  bootstrap-rs/Cargo.toml bootstrap-rs/Cargo.lock bootstrap.sh \
  bootstrap-common.sh pivot.sh teardown.sh .claude/hooks/guard-bash.sh \
  .sops.yaml mgmt/local-host/x.sops.yaml .env.example SECURITY.md \
  .github/workflows/validate.yml bootstrap-rs/Dockerfile airgap/zarf.yaml \
  renovate.json5 mise.aws.toml mgmt/gcp/x.yaml docs/aws-iam.md docs/secrets.md; do
  expect "$p" "$p"
done
for p in README.md docs/operations.md docs/teardown.sh bootstrap-rs/README.md \
  tests/test-toolbox-run-exec.py mgmt/local-host/x.yaml; do
  expect "" "$p"
done
if bash "$FILTER" </dev/null 2>/dev/null; then
  fail=$((fail+1)); echo "FAIL an empty list must be an error"
else pass=$((pass+1)); fi
echo "$pass passed, $fail failed"
[ "$fail" = 0 ]
