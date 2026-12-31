#!/usr/bin/env bash
# guard-bash.sh – PreToolUse hook for the issue-to-pr subagents.
#
# Applies only inside the subagents listed below; the main session (where the
# human approves pushes) is untouched. It denies what those agents must never
# do, so the rules in their prompts are enforced, not just requested.
#
# parse-call.jq splits a Bash call into the simple commands it runs; check()
# below looks at each one. Tools that can change GitHub, a cluster, containers
# or the cloud have an allowlist of read commands. Other programs are allowed.
#
# This is a seatbelt, not a sandbox: a determined agent could get around it
# (for example through an interpreter). The human gates in the skill remain
# the main control.
#
# Must run on bash 3.2 (macOS): no associative arrays, and with `set -u` an
# empty array needs ${a[@]+"${a[@]}"}.
set -uo pipefail

input="$(cat)"
AGENTS='issue-reproducer|issue-planner|issue-implementer|change-reviewer|security-reviewer|lifecycle-verifier'

# Every other session: not our call.
named_agent="\"agent_type\"[[:space:]]*:[[:space:]]*\"($AGENTS)\""
[[ "$input" =~ $named_agent ]] || exit 0

# From here on, fail closed: only exit 2 blocks a call, so a crash must not
# end in any other code.
decided=''
# shellcheck disable=SC2329 # called by the trap
on_exit() {
  local rc=$?
  if [ -z "$decided" ] && [ "$rc" -ne 2 ]; then
    echo "Blocked by .claude/hooks/guard-bash.sh: the guard failed (exit $rc), so it cannot check this call." >&2
    exit 2
  fi
}
trap on_exit EXIT
allow() { decided=1; exit 0; }
cannot_check() {
  echo "Blocked by .claude/hooks/guard-bash.sh: $1, so the guard cannot check this call." >&2
  exit 2
}

command -v jq >/dev/null 2>&1 || cannot_check "jq is not installed (run 'mise install')"
parsed="$(jq -r -f "${BASH_SOURCE[0]%/*}/parse-call.jq" <<<"$input" 2>/dev/null)" \
  || cannot_check "jq failed to parse the tool call"
IFS=$'\x1f' read -r ok agent tool path glob <<<"$parsed"
[ "$ok" = ok ] || cannot_check "jq returned no answer"

deny() {
  local r="Blocked by .claude/hooks/guard-bash.sh for $agent: $1"
  jq -n --arg r "$r" '{
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: $r
    }
  }' 2>/dev/null || { echo "$r" >&2; exit 2; }
  decided=1
  exit 0
}

# The name may have occurred only inside another agent's call.
case "|$AGENTS|" in *"|$agent|"*) ;; *) allow ;; esac

# ── Secrets ──────────────────────────────────────────────────────────────────
# .env, age keys (*.agekey) and the SOPS key directory (~/.config/sops/age),
# also as a glob that would match them. .env.example stays readable.
is_secret_path() {
  local p="$1" b
  case "$p" in
    */sops/age|*/sops/age/*|sops/age|sops/age/*|age/keys.txt|*/age/keys.txt) return 0 ;;
  esac
  b="${p%/}"; b="${b##*/}"
  # shellcheck disable=SC2053 # the word is meant to be a pattern here
  case "$b" in
    .env|*.agekey|.env\{*) return 0 ;;
    .[e\[?]*[*?\[]*) [[ .env == $b ]] && return 0 ;;
    *age*[*?\[]*|*[*?\[]*key*) [[ age.agekey == $b ]] && return 0 ;;
  esac
  return 1
}
# A word may carry a path after = : @ or , (--env-file=.env, HEAD:.env, {a,.env}).
names_secret() {
  local w="$1" part
  is_secret_path "$w" && return 0
  case "$w" in *[=:@,{}]*) ;; *) return 1 ;; esac
  while [ -n "$w" ]; do
    part="${w%%[=:@,\{\}]*}"
    [ -n "$part" ] && is_secret_path "$part" && return 0
    case "$w" in *[=:@,{}]*) w="${w#*[=:@,\{\}]}" ;; *) break ;; esac
  done
  return 1
}
SECRET_MSG="reading or writing .env or age keys is not allowed (local-lifecycle checks .env itself)"

# ── File reads and edits ─────────────────────────────────────────────────────
case "$tool" in
  Read|Grep)
    if names_secret "$path" || { [ -n "$glob" ] && names_secret "$glob"; }; then deny "$SECRET_MSG"; fi
    allow ;;
  Edit|Write|NotebookEdit)
    case "$path" in
      */../*|*/..|../*|..) deny "paths containing '..' are not allowed: $path" ;;
    esac
    is_secret_path "$path" && deny "$SECRET_MSG"
    case "$agent" in
      issue-implementer)
        case "$path" in
          */krops-worktrees/*/.claude/*) deny "the implementer may not change agent or hook files" ;;
          */krops-worktrees/_scratch-*|*/krops-worktrees/_repro-*) deny "the implementer works only in its own issue worktree" ;;
          */krops-worktrees/*|*/.claude/issue-runs/*) allow ;;
          *) deny "edits are allowed only inside the issue worktree, not $path" ;;
        esac ;;
      issue-reproducer)
        case "$path" in
          */krops-worktrees/_repro-*/.claude/*) deny "the reproducer may not change agent or hook files" ;;
          */krops-worktrees/_repro-*|*/.claude/issue-runs/*) allow ;;
          *) deny "the reproducer may edit only its _repro- worktree and its report" ;;
        esac ;;
      change-reviewer)
        case "$path" in
          */krops-worktrees/_scratch-*|*/.claude/issue-runs/*) allow ;;
          *) deny "the reviewer may edit only its _scratch- worktree and its report" ;;
        esac ;;
      *)
        case "$path" in
          */.claude/issue-runs/*) allow ;;
          *) deny "this agent is read-only except for its report under .claude/issue-runs/" ;;
        esac ;;
    esac ;;
  Bash) ;;
  *) allow ;;
esac

# ── Bash ─────────────────────────────────────────────────────────────────────
# in_list <word> <word>...: is the first one of the others?
in_list() { local x="$1" y; shift; for y in "$@"; do [ "$x" = "$y" ] && return 0; done; return 1; }

# positionals <value-flags> <args>...: the arguments that are not flags, in
# pos (and the first two in p1 and p2). <value-flags> is a |-separated list
# of flags whose value is the next word.
positionals() {
  local vals="|$1|" skip=0 x; shift
  pos=()
  for x in "$@"; do
    if [ "$skip" = 1 ]; then skip=0; continue; fi
    case "$x" in
      -?*) case "$vals" in *"|$x|"*) skip=1 ;; esac ;;
      *) pos+=("$x") ;;
    esac
  done
  p1="${pos[0]-}" p2="${pos[1]-}"
}

check_git() {
  # Global flags come before the subcommand.
  while [ $# -gt 0 ]; do
    case "$1" in
      -c|--config-env) case "${2-}" in alias.*) deny "git aliases set on the command line are not allowed" ;; esac
          shift; [ $# -gt 0 ] && shift ;;
      -C|--git-dir|--work-tree|--namespace|--exec-path) shift; [ $# -gt 0 ] && shift ;;
      -*) shift ;;
      *) break ;;
    esac
  done
  [ $# -gt 0 ] || return 0
  local sub="$1" x force=0 dry=0 staged=0 tree=0; shift
  for x in "$@"; do
    case "$x" in
      --) ;;
      --f|--fo*) force=1 ;;
      --dr*) dry=1 ;;
      --st*) staged=1 ;;
      --w*) tree=1 ;;
      --*) ;;
      -*) case "$x" in -*f*) force=1 ;; esac
          case "$x" in -*n*) dry=1 ;; esac
          case "$x" in -*S*) staged=1 ;; esac
          case "$x" in -*W*) tree=1 ;; esac ;;
    esac
  done
  local msg="destructive git operations are not allowed"
  case "$sub" in
    push|send-pack) deny "git push happens only at gate 2, in the main session" ;;
    lfs|subtree)
      [ "${1-}" = push ] && deny "git push happens only at gate 2, in the main session" ;;
    reset) for x in "$@"; do case "$x" in --h*|--m|--me*) deny "$msg (git reset $x)" ;; esac; done ;;
    clean) [ "$dry" = 1 ] || deny "$msg (git clean without --dry-run)" ;;
    branch)
      for x in "$@"; do case "$x" in --*) ;; -*[DMC]*) deny "$msg (git branch $x)" ;; esac; done
      [ "$force" = 1 ] && deny "$msg (git branch --force)" ;;
    checkout|restore|switch)
      if [ "$sub" != restore ]; then
        [ "$force" = 1 ] && deny "$msg (git $sub --force)"
        for x in "$@"; do case "$x" in --di*) deny "$msg (git $sub $x)" ;; esac; done
        for x in "$@"; do
          case "$sub $x" in
            checkout\ -*B*|switch\ -*C*|switch\ --force-create*) deny "$msg (git $sub $x)" ;;
          esac
        done
      elif [ "$staged" = 1 ] && [ "$tree" = 0 ]; then return 0   # index only
      fi
      for x in "$@"; do
        case "$x" in
          .|./|..|../|/|:|:/|:/.|'*'|./\*|':(top)'*|--pathspec-from-file*) deny "discarding the whole worktree is not allowed; name the files to restore" ;;
        esac
      done ;;
    stash) in_list "${1-}" drop clear && deny "$msg (git stash $1)" ;;
    update-ref|filter-branch) deny "$msg (git $sub)" ;;
    reflog) in_list "${1-}" delete expire && deny "$msg (git reflog $1)" ;;
    worktree)
      [ "${1-}" = remove ] || return 0
      shift
      for x in "$@"; do
        case "$x" in
          -*) ;;
          */../*|*/..) deny "only _scratch- worktrees may be removed, not $x" ;;
          _scratch-*/?*|*/_scratch-*/?*) deny "only _scratch- worktrees may be removed, not $x" ;;
          _scratch-*|*/_scratch-*) ;;
          *) deny "only _scratch- worktrees may be removed, not $x" ;;
        esac
      done ;;
  esac
  return 0
}

check_gh() {
  positionals '-R|--repo|--hostname' "$@"
  local x msg="only read-only gh commands are allowed; GitHub writes happen in the main session after approval"
  case "$p1" in
    ''|help|version|status|search|completion) return 0 ;;
    pr|issue|run|release|repo|workflow|label|cache|ruleset|project|gist|org|extension|alias|config|secret|variable|auth|attestation)
      case "$p1 $p2" in
        "auth status") return 0 ;;
        auth\ *) ;;
        "release verify"|"release verify-asset"|"attestation verify"|"attestation trusted-root"|"repo clone") return 0 ;;
        "project item-list"|"project field-list"|"ruleset check"|"config get") return 0 ;;
        *\ view|*\ list|*\ ls|*\ status|*\ diff|*\ checks|*\ watch|*\ download) return 0 ;;
        *\ ) return 0 ;;
      esac ;;
    api)
      # A field or a body makes gh send a POST unless the method is GET.
      local method='' body=0 next=0
      for x in "$@"; do
        if [ "$next" = 1 ]; then method="$x"; next=0; continue; fi
        case "$x" in
          -X|--method) next=1 ;;
          --method=*) method="${x#*=}" ;;
          -X?*) method="${x#-X}"; method="${method#=}" ;;
          --field*|--raw-field*|--input*|-f*|-F*|-i[fF]*) body=1 ;;
        esac
      done
      case "$method" in
        [Gg][Ee][Tt]|[Hh][Ee][Aa][Dd]) return 0 ;;
        '') [ "$body" = 0 ] && return 0 ;;
      esac ;;
  esac
  deny "$msg (gh $p1 $p2)"
}

KUBE_FLAGS='--kubeconfig|--context|--cluster|--user|--namespace|-n|--server|-s|--token|--as|--as-group|--as-uid|--request-timeout|--cache-dir|--certificate-authority|--client-certificate|--client-key|--tls-server-name|--profile|--profile-output|-v|--v|--vmodule|-o|--output|-l|--selector|-L|--label-columns|--field-selector|--sort-by|--template|--chunk-size|--subresource'
check_kubectl() {
  positionals "$KUBE_FLAGS" "$@"
  local x low msg="only read-only kubectl is allowed: get, describe, logs, explain, top, wait, events, version, api-resources, cluster-info, config view, auth can-i, rollout status|history"
  case "$p1" in
    get|describe)
      for x in ${pos[@]+"${pos[@]:1}"}; do
        low="$(tr '[:upper:]' '[:lower:]' <<<"$x")"
        case ",$low" in *,secret|*,secrets|*,secret[,/.]*|*,secrets[,/.]*) deny "reading Kubernetes secrets is not allowed" ;; esac
      done
      for x in "$@"; do
        case "$x" in */secrets|*/secrets[/?]*) deny "reading Kubernetes secrets is not allowed" ;; esac
      done ;;
    ''|help|options|logs|explain|api-resources|api-versions|version|cluster-info|top|wait|events|kustomize|completion) ;;
    config)
      case "$p2" in
        view) for x in "$@"; do case "$x" in --raw|--raw=[tT1]*) deny "kubectl config view --raw prints credentials" ;; esac; done ;;
        ''|get-contexts|current-context|get-clusters|get-users) ;;
        *) deny "$msg" ;;
      esac ;;
    auth) in_list "$p2" can-i whoami || deny "$msg" ;;
    rollout) in_list "$p2" status history || deny "$msg" ;;
    *) deny "$msg" ;;
  esac
  return 0
}

# Read commands of the other cluster tools; anything else is denied.
check_cluster_tool() {
  local name="$1" flags='-n|--namespace|--context|--kube-context|--kubeconfig|-e|--endpoints|--nodes|--talosconfig|--cluster|--name|-l|--log-level|--architecture|-a|--timeout'; shift
  positionals "$flags" "$@"
  case "$name $p1 $p2" in
    *\ \ |*\ version\ *|*\ help\ *|*\ completion\ *) return 0 ;;
    helm\ list\ *|helm\ ls\ *|helm\ status\ *|helm\ history\ *|helm\ search\ *|helm\ show\ *|helm\ template\ *|helm\ lint\ *|helm\ env\ *|helm\ pull\ *|"helm repo list"|"helm dependency list") return 0 ;;
    flux\ get\ *|flux\ logs\ *|flux\ events\ *|flux\ stats\ *|flux\ check\ *|flux\ tree\ *|flux\ trace\ *|flux\ diff\ *|flux\ build\ *|flux\ envsubst\ *) return 0 ;;
    "kind get clusters"|"kind get nodes"|"kind export logs") return 0 ;;
    clusterctl\ describe\ *|clusterctl\ config\ *|clusterctl\ generate\ *) return 0 ;;
    talosctl\ health\ *|talosctl\ logs\ *|talosctl\ dmesg\ *|talosctl\ events\ *|talosctl\ containers\ *|talosctl\ stats\ *|talosctl\ validate\ *) return 0 ;;
    "zarf package inspect"|"zarf package list"|"zarf dev lint"|"zarf dev find-images") return 0 ;;
  esac
  deny "only read-only $name commands are allowed ($name $p1 $p2)"
}

check_container() {
  positionals '--context|-c|-H|--host|--config|-l|--log-level|--connection|--url|--identity|--root|--runroot|--tlscacert|--tlscert|--tlskey' "$@"
  local verb="$p1" x
  case "$p1" in
    container|image|volume|network|pod|system|machine|manifest|context|buildx|builder|compose) verb="$p2" ;;
  esac
  case "$p1 $verb" in
    compose\ *) ;;
    *\ build|*\ bake)
      [ "$agent" = lifecycle-verifier ] && [ "$verb" = build ] || deny "only lifecycle-verifier builds the toolbox image"
      for x in "$@"; do
        case "$x" in
          --push|--push=*|-o*|-q*o*|--output|--output=*|--cache-to|--cache-to=*) deny "a build may not push or export the image ($x); without these options it stays in the local engine" ;;
        esac
      done
      return 0 ;;
    *\ |*\ ps|*\ ls|*\ list|*\ images|*\ inspect|*\ info|*\ version|*\ logs|*\ port|*\ top|*\ stats|*\ diff|*\ history|*\ events|*\ search|*\ df|*\ exists|*\ wait|*\ show|*\ pull|*\ help) return 0 ;;
    exec\ exec|container\ exec) return 0 ;;   # the command inside is checked on its own
  esac
  deny "container mutations are not allowed; teardown removes what bootstrap created"
}

check_mise() {   # global flags are already gone; mise x -- <cmd> is also checked as <cmd>
  local sub="${1-}" x task msg="only these mise tasks are allowed: validate, markdown-lint, markdown-lint-fix, docs-build, docs-test, docs-assemble"
  [ $# -gt 0 ] && shift
  [ "$sub" = tasks ] || [ "$sub" = task ] && {
    in_list "${1-}" run r || { in_list "${1-}" '' ls info deps validate || deny "$msg"; return 0; }
    sub=run; shift
  }
  case "$sub" in
    ''|-*|ls|list|current|which|where|bin-paths|version|doctor|dr|settings|config|cfg|outdated|latest|ls-remote|registry|search|install|i|trust|reshim|fmt|help) return 0 ;;
    x)
      # mise puts the values in .env in the program's environment (#978), so
      # only programs that do not print it, and the repository's Python tests.
      case "${1-} ${2-}" in
        cargo\ *|kubectl\ *|helm\ *|kind\ *) return 0 ;;
        *..*) ;;
        "python3 tests/"*.py|"python3 airgap/tests/"*.py) return 0 ;;
      esac
      deny "mise x loads the values in .env, so it may run only cargo, kubectl, helm, kind and 'python3 [airgap/]tests/<name>.py', as 'mise x -- <program>'" ;;
    env|e|en|shell|sh|activate) deny "mise $sub prints or loads the values in .env" ;;
    run|r) ;;
    *) set -- "$sub" "$@" ;;   # mise <task>
  esac
  positionals '-C|--cd|-E|--env|-j|--jobs|-o|--output|-t|--tool|-S|--shell|--timeout|-P|--profile' "$@"
  task=1
  for x in ${pos[@]+"${pos[@]}"}; do
    [ "$x" = ::: ] && { task=1; continue; }
    [ "$task" = 1 ] || continue
    in_list "$x" validate markdown-lint markdown-lint-fix docs-build docs-test docs-assemble || deny "$msg (not $x)"
    task=0
  done
  return 0
}

# check <"|" or "-"> <command> <args>...: one simple command
check() {
  local pipe="$1" name="$2" x; shift 2
  case "$name" in
    '!unparsed') deny "the guard cannot parse the quoting or nesting of this command; split it into simpler commands" ;;
    '!download') deny "piping downloads into a shell is not allowed" ;;
  esac
  for x in "$@"; do names_secret "$x" && deny "$SECRET_MSG"; done
  case "$name" in
    python*|node|perl|ruby|awk|sed)   # code: look for the names in its text
      for x in "$@"; do
        [[ "$x" =~ \.agekey|sops/age|(^|[[:space:]/\"\'=\(])\.env([[:space:]\"\'\;\|\&\)]|$) ]] && deny "$SECRET_MSG"
      done ;;
  esac
  case "$name" in
    '<>') ;;
    sh) [ "$pipe" = '|' ] && deny "piping into a shell is not allowed; run the commands directly" ;;
    git) check_git "$@" ;;
    gh) check_gh "$@" ;;
    aws|az|gcloud|eksctl|gsutil|bq|terraform|tofu|clusterawsadm|azcopy) deny "cloud CLIs are human-only" ;;
    sops) in_list "${1-}" filestatus --version -v --help -h || deny "only 'sops filestatus' is allowed; decrypting or rewriting SOPS files is human-only" ;;
    age) for x in "$@"; do case "$x" in -d|--decrypt) deny "decrypting is human-only" ;; esac; done ;;
    kubectl) check_kubectl "$@" ;;
    helm|flux|kind|clusterctl|talosctl|zarf) check_cluster_tool "$name" "$@" ;;
    docker|podman) check_container "$@" ;;
    mise) check_mise "$@" ;;
    cargo)
      positionals '--manifest-path|--config|-C|--color|-Z|--target-dir|--lockfile-path' "$@"
      case "$p1" in +*) p1="$p2" ;; esac
      in_list "$p1" run r && deny "cargo run starts krops-bootstrap; only lifecycle-verifier runs lifecycle commands, through local-lifecycle"
      in_list "$p1" publish yank owner login logout && deny "publishing crates is not allowed" ;;
    toolbox-run.sh|bootstrap.sh|pivot.sh|teardown.sh|aws-e2e-virtualized.sh|stage-and-create-cluster.sh|offline-run.sh|build-package.sh|update-package.sh|krops-bootstrap)
      [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
      deny "run lifecycle commands only as '/Users/.../krops/.claude/bin/local-lifecycle bootstrap local-host' or '... teardown <local-host|--no-profile>'" ;;
    local-lifecycle)
      [ "$agent" = lifecycle-verifier ] || deny "only lifecycle-verifier runs lifecycle commands"
      # --no-profile is teardown-only: bootstrap without a profile defaults to aws
      case "$*" in
        "bootstrap local-host"|"teardown local-host"|"teardown --no-profile") ;;
        *) deny "allowed forms: local-lifecycle bootstrap local-host, local-lifecycle teardown <local-host|--no-profile>" ;;
      esac ;;
  esac
  return 0
}

pos=() p1='' p2=''
first=1
while IFS= read -r line; do
  [ "$first" = 1 ] && { first=0; continue; }
  IFS=$'\x1f' read -r -a words <<<"$line"
  [ "${#words[@]}" -ge 2 ] || continue
  check "${words[@]}"
done <<<"$parsed"
allow
