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
  `gh issue comment`, `gh api` with a write method);
- cloud CLIs, SOPS decryption, `.env` and `age.agekey`;
- mutating `kubectl`, `flux`, `helm`, `kind`, `clusterctl`, `talosctl` and
  `zarf` commands, and container mutations;
- lifecycle commands from any agent other than `lifecycle-verifier`, and
  from that agent anything other than the `local-host` lifecycle wrapper;
- file edits outside each agent's allowed paths.

The hook needs `jq` to read the tool call; `mise install` provides the
pinned version. Without `jq` it blocks every call of the six subagents and
says why; other sessions are not affected.

The hook matches command text. It is a seatbelt, not a sandbox: a determined
agent could get around it, for example through an interpreter, so the human
gates remain the main control. Matching text also blocks some harmless
commands, such as a heredoc or a search pattern that contains a cloud CLI's
name like `aws`.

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
