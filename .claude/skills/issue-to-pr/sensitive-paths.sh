#!/usr/bin/env bash
# Reads changed paths on stdin and prints those that need a security review.
# Keep in step with the checklist in .claude/agents/security-reviewer.md and the
# list in docs/agentic-workflow.md. Tests: test-sensitive-paths.sh.
set -uo pipefail
paths="$(cat)"
# A failed git diff must not look like "nothing sensitive".
[ -n "$paths" ] || { echo "no changed paths: the diff is empty or failed" >&2; exit 2; }
patterns=(
  '\.sops\.yaml$' '^\.env' '^\.(git|docker)ignore$' '^SECURITY\.md$'
  '^\.github/workflows/' '^airgap/' '^renovate\.json5$' '^mise[^/]*\.toml$'
  '^mgmt/(aws|azure|gcp)/' 'iam|identity|credential|secret'
  '^bootstrap-rs/(Dockerfile$|toolbox-entrypoint\.sh$|Cargo\.(toml|lock)$|src/)'
  '^(bootstrap|bootstrap-common|pivot|teardown)\.sh$' '^scripts/'
  '^\.claude/'
)
grep -E "$(IFS='|'; echo "${patterns[*]}")" <<<"$paths"
rc=$?
[ "$rc" -le 1 ] || exit "$rc"   # 1 only means that no path matched
