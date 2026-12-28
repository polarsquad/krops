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

# If the hook cannot read the call (jq missing, or jq failing, for example an
# untrusted mise shim), fail closed for the workflow's subagents (exit 2 blocks
# the call and shows the message) and stay out of every other session's way.
is_workflow_call() { grep -qE "\"agent_type\"[[:space:]]*:[[:space:]]*\"($AGENTS)\"" <<<"$input"; }
cannot_check() {
  if is_workflow_call; then
    echo "Blocked by .claude/hooks/guard-bash.sh: $1, so the guard cannot check this call." >&2
    exit 2
  fi
  exit 0
}
command -v jq >/dev/null 2>&1 || cannot_check "jq is not installed (run 'mise install')"
# Read a field of the call; any jq failure blocks a workflow call.
field() {
  local out
  out="$(jq -r "$1" <<<"$input" 2>/dev/null)" || cannot_check "jq failed to parse the tool call"
  printf '%s' "$out"
}

agent="$(field '.agent_type // empty')" || exit $?
tool="$(field '.tool_name // empty')" || exit $?

case "$agent" in
  issue-reproducer|issue-planner|issue-implementer|change-reviewer|security-reviewer|lifecycle-verifier) ;;
  # jq returned no workflow agent, but the raw call names one: do not trust it.
  *) is_workflow_call && cannot_check "jq returned an unexpected agent_type"
     exit 0 ;;
esac

deny() {
  local r="Blocked by .claude/hooks/guard-bash.sh for $agent: $1"
  jq -n --arg r "$r" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $r
    }
  }' 2>/dev/null || { echo "$r" >&2; exit 2; }
  exit 0
}

# Secret files: .env and age keys (the repo's age.agekey, any *.agekey, and
# the SOPS default ~/.config/sops/age/keys.txt). .env.example stays readable.
SECRET_PATH='(^|/)(\.env|[^/]*\.agekey|sops/age/keys\.txt)$'

# ── File reads ────────────────────────────────────────────────────────────────
case "$tool" in
  Read|Grep)
    path="$(field '.tool_input.file_path // .tool_input.path // empty')" || exit $?
    glob="$(field '.tool_input.glob // empty')" || exit $?
    if grep -qE "$SECRET_PATH" <<<"$path" || grep -qE '(^|[/{,])(\.env[*?]*|[^/]*\.agekey|keys\.txt)([},]|$)' <<<"$glob"; then
      deny "reading .env or age keys is not allowed (local-lifecycle checks .env itself)"
    fi
    exit 0 ;;
esac

# ── File edits ────────────────────────────────────────────────────────────────
case "$tool" in
  Edit|Write|NotebookEdit)
    path="$(field '.tool_input.file_path // .tool_input.notebook_path // empty')" || exit $?
    case "$path" in
      */../*|*/..|../*|..) deny "paths containing '..' are not allowed: $path" ;;
    esac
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

cmd="$(field '.tool_input.command // empty')" || exit $?
cmd="${cmd//\\$'\n'/ }" # join backslash-continued lines
m() { grep -qE -- "$1" <<<"$cmd"; }

# A command position: start of the line or after ; & | ( ` $( and optional
# prefixes like sudo, nohup, timeout N, env -u X, env X=Y, mise x ... --,
# xargs, shell keywords (if, then, do, ...), then an optional directory path
# (/opt/homebrew/bin/aws). Matching only here keeps searches such as
# `rg -n aws bootstrap.toml` from being blocked.
CP='(^|[;&|(`]|\$\()[[:space:]]*((sudo|nohup|time|exec|command|nice|if|then|else|elif|do|while|until|!|\{)[[:space:]]+|[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+|timeout[[:space:]]+[^[:space:]]+[[:space:]]+|env([[:space:]]+-u[[:space:]]+[^[:space:]]+|[[:space:]]+[A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*)*[[:space:]]+|mise[[:space:]]+(x|exec)([[:space:]]+[^;&|[:space:]]+)*[[:space:]]+--[[:space:]]+|xargs([[:space:]]+-[^[:space:]]+([[:space:]]+[0-9{][^[:space:]]*)?)*[[:space:]]+)*([^[:space:];&|()`]*/)?'
# Commands hidden in `sh -c '...'` / `bash -c "..."` start after the quote.
SHC='\b(ba|z)?sh[[:space:]]+-[a-z]*c[[:space:]]+.*'

c() { m "${CP}$1" || m "${SHC}['\"][[:space:]]*$1"; }

# git and gh accept global flags before the subcommand: git -C <dir> push,
# gh -R <repo> pr create, gh pr -R <repo> comment.
V="(\"[^\"]*\"|'[^']*'|[^[:space:]]+)" # a flag value, quoted or not
GIT="git([[:space:]]+((-[Cc]|--git-dir|--work-tree|--namespace|--config-env)[[:space:]]+${V}|-[^[:space:]]+))*[[:space:]]+"
R='([[:space:]]+(-R|--repo)([[:space:]]+|=)[^[:space:]]+)*'
GH="gh${R}[[:space:]]+"

# kubectl: allow only read verbs. Checks every kubectl call at a command
# position, inside sh -c '...' and after docker/podman exec <container>.
kubectl_mutates() {
  local seg verb sub skip tok
  local -a toks
  while IFS= read -r seg; do
    seg="${seg#*kubectl}"
    read -ra toks <<<"$seg"
    verb='' sub='' skip=0
    for tok in "${toks[@]}"; do
      if [ "$skip" = 1 ]; then skip=0; continue; fi
      case "$tok" in
        --*=*|-?=*) continue ;;
        --kubeconfig|--context|--cluster|--user|--namespace|-n|--server|-s|--token|--as|--as-group|--request-timeout|--cache-dir|-v)
          [ -z "$verb" ] && skip=1; continue ;;
        -*) continue ;;
      esac
      if [ -z "$verb" ]; then verb="$tok"; else sub="$tok"; break; fi
    done
    case "$verb" in
      ''|get|describe|logs|explain|api-resources|api-versions|version|cluster-info|top|wait|events|config) ;;
      auth) case "$sub" in can-i|whoami) ;; *) return 0 ;; esac ;;
      rollout) case "$sub" in status|history) ;; *) return 0 ;; esac ;;
      *) return 0 ;;
    esac
  done < <(grep -oE "(${CP}|${SHC}['\"][[:space:]]*|(docker|podman)[[:space:]]+exec[[:space:]][^;&|]*[[:space:]])kubectl([[:space:]]+[^;&|)\`]*)?" <<<"$cmd")
  return 1
}

# sops: only `sops filestatus` (and --version) is allowed.
sops_other_than_filestatus() {
  grep -oE "(${CP}|${SHC}['\"][[:space:]]*)sops([[:space:]]+[^;&|)\`'\"]*)?" <<<"$cmd" \
    | grep -qvE 'sops[[:space:]]+(filestatus([[:space:]]|$)|--version)'
}

# ── Never, for any of these agents ────────────────────────────────────────────
c "${GIT}push\\b"                             && deny "git push happens only at gate 2, in the main session"
c "${GIT}(reset[[:space:]]+--hard|clean[[:space:]]+-[a-z]*f|branch[[:space:]]+-D)" \
                                              && deny "destructive git operations are not allowed"
c "${GIT}worktree[[:space:]]+remove" && ! m 'worktree[[:space:]]+remove[[:space:]]+((--force|-f)[[:space:]]+)?[^[:space:]]*/_scratch-' \
                                              && deny "only _scratch- worktrees may be removed"
c "${GH}(pr${R}[[:space:]]+(create|merge|ready|close|comment|edit|review)|issue${R}[[:space:]]+(comment|edit|close|create|delete|transfer|lock)|release|repo${R}[[:space:]]+(delete|edit|rename))\\b" \
                                              && deny "GitHub writes happen only in the main session after approval"
c "${GH}api\\b" && m '(-X|--method)[[:space:]=]*(POST|PATCH|PUT|DELETE)|(^|[[:space:]])((-f|-F)[[:space:]]|(--field|--raw-field|--input)[[:space:]=])' \
                                              && deny "GitHub API writes are not allowed"
m '(curl|wget)\b[^|]*\|[[:space:]]*(sudo[[:space:]]+)?(ba|z)?sh\b' \
                                              && deny "piping downloads into a shell is not allowed"
c '(aws|az|gcloud|eksctl|gsutil|bq|terraform|tofu)\b' \
                                              && deny "cloud CLIs are human-only"
sops_other_than_filestatus                    && deny "only 'sops filestatus' is allowed; decrypting or rewriting SOPS files is human-only"
c 'mise[[:space:]][^;&|]*\bsops-'             && deny "the sops-* mise tasks are human-only"
m '\.agekey\b|sops/age/keys\.txt|(^|[[:space:]/"'"'"'=])\.env([[:space:]"'"'"';|&)]|$)' \
                                              && deny "reading or writing .env or age keys is not allowed (local-lifecycle checks .env itself)"
kubectl_mutates                               && deny "only read-only kubectl is allowed: get, describe, logs, explain, top, wait, events, version, api-resources, cluster-info, config, auth can-i, rollout status|history"
c '(flux|clusterctl|helm|kind|talosctl|zarf)\b.*[[:space:]](delete|uninstall|suspend|resume|reconcile|install|upgrade|create|move|apply|deploy|remove|reset|init)\b' \
                                              && deny "mutating cluster tools are not allowed"
c '(docker|podman)[[:space:]]+(rm|rmi|kill|stop|start|restart|pause|unpause|prune|system|volume|network|machine|compose|run|cp|commit|tag|push|load|import)\b' \
                                              && deny "container mutations are not allowed; teardown removes what bootstrap created"
c '(docker|podman)[[:space:]]+(container|image)[[:space:]]+(rm|prune|kill|stop|start|restart|run|push|tag)\b' \
                                              && deny "container mutations are not allowed; teardown removes what bootstrap created"

# ── Lifecycle: lifecycle-verifier only, local-host only, via the wrapper ─────
if c '(([^[:space:]]*/)?(toolbox-run|bootstrap|pivot|teardown)\.sh\b|([^[:space:]]*/)?krops-bootstrap\b|(ba)?sh[[:space:]]+[^[:space:]]*(toolbox-run|bootstrap|pivot|teardown)\.sh\b|mise[[:space:]]+(-E[[:space:]]+[a-z-]+[[:space:]]+)?run[[:space:]]+(bootstrap|pivot|teardown|aws-e2e|oci-push))'; then
  [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
  deny "run lifecycle commands only as '/Users/.../krops/.claude/bin/local-lifecycle <bootstrap|teardown> <local-host|--no-profile>'"
fi
if m 'local-lifecycle'; then
  [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
  if grep -oE 'local-lifecycle[^;&|)]*' <<<"$cmd" | grep -qvE '^local-lifecycle[[:space:]]+(bootstrap|teardown)[[:space:]]+(local-host|--no-profile)[[:space:]]*(["'"'"'][[:space:]]*)?([0-9]?>.*)?$'; then
    deny "allowed forms: local-lifecycle <bootstrap|teardown> <local-host|--no-profile>"
  fi
fi
c '(docker|podman)[[:space:]]+(image[[:space:]]+)?build\b' && [ "$agent" != lifecycle-verifier ] \
                                              && deny "only lifecycle-verifier builds the toolbox image"

exit 0
