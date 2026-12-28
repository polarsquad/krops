# Agentic workflow: issue to pull request

The agentic workflow turns one krops GitHub issue into a draft pull request.
A coordinating [Claude Code](https://code.claude.com/docs/en/overview)
session hands each step to a specialised AI subagent: reproducing the
problem, planning, implementing, reviewing and verifying. A human approves
the plan before any code is written and approves the push before anything
reaches GitHub. Agents never merge.

The workflow lands in three parts, tracked in
[#906](https://github.com/polarsquad/krops/issues/906): the guardrails
(this page so far), the core workflow, and the local-host lifecycle
verification. Making it independent of the AI tool and model is tracked in
[#905](https://github.com/polarsquad/krops/issues/905).

## How it works

### Guard hook

A `PreToolUse` hook, `.claude/hooks/guard-bash.sh`, enforces the hard limits
for the workflow's six subagents: `issue-reproducer`, `issue-planner`,
`issue-implementer`, `change-reviewer`, `security-reviewer` and
`lifecycle-verifier`. `.claude/settings.json` enables it for everyone who
opens Claude Code in this repository. It does not affect the main session,
where the human approves pushes, or any other agent.

For those subagents it blocks, among others:

- `git push`, destructive git operations and GitHub writes (`gh pr create`,
  `gh issue comment`, `gh api` with a write method); only `gh` read commands
  are allowed. Discarding the whole worktree (`git checkout -- .`) is
  blocked, restoring a named file is not;
- cloud CLIs, and `mise` tasks other than `validate`, `markdown-lint` and the
  `docs-*` build and test tasks;
- every `sops` command except `sops filestatus`, and the `sops-*` mise tasks;
- `.env` and age keys (`*.agekey`, `~/.config/sops/age/`) in Bash commands and
  in the file tools, and Kubernetes secrets (`kubectl get secret`);
- `kubectl`, `flux`, `helm`, `kind`, `clusterctl`, `talosctl`, `zarf`, `docker`
  and `podman` commands that are not on a list of read commands;
- lifecycle commands from any agent other than `lifecycle-verifier`, and
  from that agent anything other than the `local-host` lifecycle wrapper;
- edits with the `Edit`, `Write` and `NotebookEdit` tools outside each
  agent's allowed paths, or to a path that contains `..`.

The hook needs `jq` to read the tool call; `mise install` provides the
pinned version. If `jq` is missing or fails, the hook blocks every call of
the six subagents and says why; other sessions are not affected.

`.claude/hooks/parse-call.jq` splits a Bash call into the commands it runs,
also inside `$(...)`, `sh -c`, `xargs`, `mise x --` and similar, and the hook
checks each one. It is a seatbelt, not a sandbox: programs it has no rule for
are allowed, and a determined agent could get around it, for example through
an interpreter, so the human gates remain the main control. In particular, the path rules cover only the
edit tools. Through Bash, an agent can still write wherever your user can,
for example with `sed -i` or a redirect, including into the main checkout or
the hook itself. Review the whole diff at the push gate, `.claude/` included.
A `Grep` over a directory that contains `.env` or `age.agekey` is not blocked
either; only a path or glob that names them is. The hook also blocks some
harmless commands, such as `ls .env` or a search for the text `sops/age`, and
any command whose quoting it cannot parse.

Run output (plans, reports, logs and patches) goes to `.claude/issue-runs/`,
which is git-ignored.

## Upgrading

`mise run validate` and the `validate` CI workflow check the hook's syntax
and run its cases, `.claude/hooks/test-guard-bash.sh`. When you change the
hook, add a case for each new rule and update this page in the same pull
request.

## See also

- [Contributing guide](../CONTRIBUTING.md): branch, commit and review
  conventions.
- [Agent guidelines](../AGENTS.md): the repository rules every agent reads
  first.
- [Documentation guidelines](./documentation.md): rules for this page.
