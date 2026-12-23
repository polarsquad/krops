#!/usr/bin/env bash
# guard-bash.sh – PreToolUse hook for the issue-to-pr subagents.
#
# Applies only inside the subagents listed below; the main session (where the
# human approves pushes) is untouched. It denies what those agents must never
# do, so the rules in their prompts are enforced, not just requested.
#
# This is a seatbelt, not a sandbox: it matches command text, and a determined
# agent could get around it (for example through an interpreter). The human
# gates in the skill remain the main control.
set -uo pipefail

input="$(cat)"
AGENTS='issue-reproducer|issue-planner|issue-implementer|change-reviewer|security-reviewer|lifecycle-verifier'

# Without jq the hook cannot read the call. Fail closed for the workflow's
# subagents (exit 2 blocks the call and shows the message) and stay out of
# every other session's way.
if ! command -v jq >/dev/null 2>&1; then
  if grep -qE "\"agent_type\"[[:space:]]*:[[:space:]]*\"($AGENTS)\"" <<<"$input"; then
    echo "Blocked by .claude/hooks/guard-bash.sh: jq is not installed, so the guard cannot check this call. Install jq." >&2
    exit 2
  fi
  exit 0
fi

agent="$(jq -r '.agent_type // empty' <<<"$input")"
tool="$(jq -r '.tool_name // empty' <<<"$input")"

case "$agent" in
  issue-reproducer|issue-planner|issue-implementer|change-reviewer|security-reviewer|lifecycle-verifier) ;;
  *) exit 0 ;;
esac

deny() {
  jq -n --arg r "Blocked by .claude/hooks/guard-bash.sh for $agent: $1" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $r
    }
  }'
  exit 0
}

# ── File edits ────────────────────────────────────────────────────────────────
case "$tool" in
  Edit|Write|NotebookEdit)
    path="$(jq -r '.tool_input.file_path // .tool_input.notebook_path // empty' <<<"$input")"
    case "$agent" in
      issue-implementer)
        case "$path" in
          */krops-worktrees/*/.claude/*) deny "the implementer may not change agent or hook files" ;;
          */krops-worktrees/_scratch-*|*/krops-worktrees/_repro-*) deny "the implementer works only in its own issue worktree" ;;
          */krops-worktrees/*|*/.claude/issue-runs/*) exit 0 ;;
          *) deny "edits are allowed only inside the issue worktree, not $path" ;;
        esac ;;
      issue-reproducer)
        case "$path" in
          */krops-worktrees/_repro-*/.claude/*) deny "the reproducer may not change agent or hook files" ;;
          */krops-worktrees/_repro-*|*/.claude/issue-runs/*) exit 0 ;;
          *) deny "the reproducer may edit only its _repro- worktree and its report" ;;
        esac ;;
      change-reviewer)
        case "$path" in
          */krops-worktrees/_scratch-*|*/.claude/issue-runs/*) exit 0 ;;
          *) deny "the reviewer may edit only its _scratch- worktree and its report" ;;
        esac ;;
      *)
        case "$path" in
          */.claude/issue-runs/*) exit 0 ;;
          *) deny "this agent is read-only except for its report under .claude/issue-runs/" ;;
        esac ;;
    esac ;;
  Bash) ;;
  *) exit 0 ;;
esac

cmd="$(jq -r '.tool_input.command // empty' <<<"$input")"
m() { grep -qE -- "$1" <<<"$cmd"; }

# A command position: start of the line or after ; & | ( ` $( and optional
# prefixes like sudo, nohup, timeout N, env -u X, env X=Y. Matching only here
# keeps searches such as `rg -n aws bootstrap.toml` from being blocked.
CP='(^|[;&|(`]|\$\()[[:space:]]*((sudo|nohup|time|exec)[[:space:]]+|[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+|timeout[[:space:]]+[^[:space:]]+[[:space:]]+|env([[:space:]]+-u[[:space:]]+[^[:space:]]+|[[:space:]]+[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*)*[[:space:]]+)*'
# Commands hidden in `sh -c '...'` / `bash -c "..."` start after the quote.
SHC='\b(ba|z)?sh[[:space:]]+-[a-z]*c[[:space:]]+.*'

c() { m "${CP}$1" || m "${SHC}['\"][[:space:]]*$1"; }

# ── Never, for any of these agents ────────────────────────────────────────────
c 'git[[:space:]]+push\b'                    && deny "git push happens only at gate 2, in the main session"
c 'git[[:space:]]+(reset[[:space:]]+--hard|clean[[:space:]]+-[a-z]*f|branch[[:space:]]+-D)' \
                                              && deny "destructive git operations are not allowed"
c 'git[[:space:]]+worktree[[:space:]]+remove' && ! m 'worktree[[:space:]]+remove[[:space:]]+(--force[[:space:]]+)?[^[:space:]]*/_scratch-' \
                                              && deny "only _scratch- worktrees may be removed"
c 'gh[[:space:]]+(pr[[:space:]]+(create|merge|ready|close|comment|edit|review)|issue[[:space:]]+(comment|edit|close|create|delete|transfer|lock)|release|repo[[:space:]]+(delete|edit|rename))\b' \
                                              && deny "GitHub writes happen only in the main session after approval"
c 'gh[[:space:]]+api\b' && m '(-X|--method)[[:space:]=]*(POST|PATCH|PUT|DELETE)|(^|[[:space:]])(-f|-F|--field|--raw-field|--input)[[:space:]]' \
                                              && deny "GitHub API writes are not allowed"
m '(curl|wget)\b[^|]*\|[[:space:]]*(sudo[[:space:]]+)?(ba|z)?sh\b' \
                                              && deny "piping downloads into a shell is not allowed"
c '(aws|az|gcloud|eksctl|gsutil|bq|terraform|tofu)\b' \
                                              && deny "cloud CLIs are human-only"
c 'sops\b.*(-d\b|--decrypt|exec-env|exec-file|-i\b|--in-place|edit\b)' \
                                              && deny "decrypting or rewriting SOPS files is not allowed"
m 'age\.agekey|(^|[[:space:]/"'"'"'=])\.env([[:space:]"'"'"';|&)]|$)' \
                                              && deny "reading or writing .env or age.agekey is not allowed (local-lifecycle checks .env itself)"
m '(^|[[:space:];&|(`])kubectl\b.*[[:space:]](delete|apply|patch|edit|replace|create|scale|annotate|label|drain|cordon|uncordon|taint|rollout|exec|cp|port-forward)\b' \
                                              && deny "only read-only kubectl (get, describe, logs, --raw reads) is allowed"
c '(flux|clusterctl|helm|kind|talosctl|zarf)\b.*[[:space:]](delete|uninstall|suspend|resume|reconcile|install|upgrade|create|move|apply|deploy|remove|reset|init)\b' \
                                              && deny "mutating cluster tools are not allowed"
c '(docker|podman)[[:space:]]+(rm|rmi|kill|stop|start|restart|pause|unpause|prune|system|volume|network|machine|compose|run|cp|commit|tag|push|load|import)\b' \
                                              && deny "container mutations are not allowed; teardown removes what bootstrap created"
c '(docker|podman)[[:space:]]+(container|image)[[:space:]]+(rm|prune|kill|stop|start|restart|run|push|tag)\b' \
                                              && deny "container mutations are not allowed; teardown removes what bootstrap created"

# ── Lifecycle: lifecycle-verifier only, local-host only, via the wrapper ─────
if c '(([^[:space:]]*/)?(toolbox-run|bootstrap|pivot|teardown)\.sh\b|([^[:space:]]*/)?krops-bootstrap\b|(ba)?sh[[:space:]]+[^[:space:]]*(toolbox-run|bootstrap|pivot|teardown)\.sh\b|mise[[:space:]]+(-E[[:space:]]+[a-z-]+[[:space:]]+)?run[[:space:]]+(bootstrap|pivot|teardown|aws-e2e|oci-push))'; then
  [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
  deny "run lifecycle commands only as '/Users/.../krops/.claude/bin/local-lifecycle bootstrap local-host' or '... teardown <local-host|--no-profile>'"
fi
if m 'local-lifecycle'; then
  [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
  if grep -oE 'local-lifecycle[^;&|)]*' <<<"$cmd" | grep -qvE '^local-lifecycle[[:space:]]+(bootstrap[[:space:]]+local-host|teardown[[:space:]]+(local-host|--no-profile))[[:space:]]*(["'"'"'][[:space:]]*)?([0-9]?>.*)?$'; then
    deny "allowed forms: local-lifecycle bootstrap local-host, local-lifecycle teardown <local-host|--no-profile>"
  fi
fi
c '(docker|podman)[[:space:]]+(image[[:space:]]+)?build\b' && [ "$agent" != lifecycle-verifier ] \
                                              && deny "only lifecycle-verifier builds the toolbox image"

exit 0
