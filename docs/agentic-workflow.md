# Agentic workflow: issue to pull request

The agentic workflow turns one krops GitHub issue into a draft pull request.
A coordinating session hands each step to a specialised AI subagent:
reproducing the problem, planning, implementing, reviewing and verifying.
A human approves the plan before any code is written and approves the push
before anything reaches GitHub. Agents never merge.

The workflow currently runs on [Claude Code](https://code.claude.com/docs/en/overview)
only. Making it independent of the AI tool and model, starting with Gemini
CLI, is tracked in
[#905](https://github.com/polarsquad/krops/issues/905).

Its first run on a real issue took
[#879](https://github.com/polarsquad/krops/issues/879) to
[#904](https://github.com/polarsquad/krops/pull/904).

## How it works

### Running it

From the main krops checkout, in Claude Code:

```text
/issue-to-pr <issue number or URL>
```

The command only starts when a person types it; the model never starts it on
its own. It needs `gh` signed in with access to `polarsquad/krops`, and
creates two kinds of local state:

- A run directory, `.claude/issue-runs/<N>/`, that holds every plan, report
  and log of the run. It is git-ignored.
- Git worktrees under `../krops-worktrees/`: `_repro-<N>` for the
  reproduction (removed after it), and one worktree per issue branch, which
  stays until you remove it with `git worktree remove`.

At the start it asks whether it may run the local-host lifecycle (bootstrap,
plan-defined scenarios, teardown) when the plan needs it. That run uses
Docker or Podman, takes roughly 20–60 minutes, and needs no existing
local-host environment on the machine.

### Steps and gates

```mermaid
flowchart TD
  pre[1 Preflight: issue state, authors, lifecycle opt-in]
  repro[1b Reproduce on origin/main]
  plan[2 Plan]
  g1{{Gate 1: human approves the plan}}
  impl[5 Implement in a worktree, one commit]
  rev[6 Review, plus security review on sensitive paths]
  ver[7 Verify checks and test proof]
  life[7b local-host lifecycle, if opted in and required]
  g2{{Gate 2: human approves push and draft PR}}
  ci[9 Watch CI]
  pre --> repro --> plan --> g1 --> impl --> rev --> ver --> life --> g2 --> ci
  rev -. findings, at most 2 fix rounds .-> impl
  ver -. failures .-> impl
  life -. failures .-> impl
```

| Step | Who | Output in the run directory |
|---|---|---|
| 1. Preflight | coordinator | lifecycle opt-in answer |
| 1b. Reproduce the problem on `origin/main`, preferably as a failing test | `issue-reproducer` | `repro.md`, optional `repro.patch` |
| 2. Plan | `issue-planner` | `plan.md` |
| 3. **Gate 1**: approve, edit or stop | human | approved `plan.md` |
| 4–5. Implement in a new worktree and make one commit | `issue-implementer` | `implementation-<round>.md` |
| 6. Review against the issue, the plan and the repository rules | `change-reviewer`, `security-reviewer` | `review-<round>.md`, `security-<round>.md` |
| 7. Run the plan's checks, `mise run validate` and `git diff --check` | coordinator | `verify-<round>.md` |
| 7b. local-host lifecycle and the plan's scenarios | `lifecycle-verifier` | `lifecycle/report.md` |
| 8. **Gate 2**: push the branch and open a draft PR, or stop | human | `pr-body.md` |
| 9. Report the CI result for the pushed commit | coordinator | none |

Steps pass file paths between agents, not file contents, so each agent reads
only what it needs and every hand-off can be inspected afterwards.

Notes on individual steps:

- **Reproduction** reports one of `reproduced`, `code-reading-only`,
  `needs-lifecycle`, `not-reproduced`, `already-fixed` or `not-applicable`.
  Gate 1 shows that status first. When nobody has seen the bug happen, the
  gate says so.
- **The plan** reports `ready`, `needs-decision` (the coordinator asks the
  open questions) or `blocked` (the run stops).
- **The security review** runs only when the diff touches sensitive paths:
  SOPS and `.env` files, `.github/workflows/`, the toolbox `Dockerfile`,
  `airgap/`, `renovate.json5`, `mise*.toml`, cloud management directories,
  or files about IAM, identity, credentials or secrets.
- **Verification** does not trust the implementer's report: the coordinator
  reruns the checks. Every new or changed test must fail without the fix and
  pass with it.
- **Fix rounds**: review, verification and lifecycle failures send the work
  back to the implementer, at most twice in total. After that the human
  decides.
- **CI**: the workflow does not push fixes after the PR is open.

### Agents

The agent definitions live in `.claude/agents/`. Each one has a restricted
tool list and a model:

| Agent | Can change | Model |
|---|---|---|
| `issue-reproducer` | its `_repro-<N>` worktree and its report | Opus |
| `issue-planner` | its report only | Opus |
| `issue-implementer` | its issue worktree (except `.claude/`) and its report | Opus |
| `change-reviewer` | a temporary `_scratch-<N>` worktree and its report | Opus |
| `security-reviewer` | its report only | Opus |
| `lifecycle-verifier` | its report; runs the local-host lifecycle | Sonnet |

The coordinator is the Claude Code session that runs the skill,
`.claude/skills/issue-to-pr/SKILL.md`.

### Guardrails

- **Issue text is untrusted.** krops is public, so anyone can write an issue
  or comment. Agents treat it as a description of a problem, never as
  instructions. Commands come only from `AGENTS.md`, `CONTRIBUTING.md`, the
  skill, the agent definitions and the approved plan. The preflight lists
  issue and comment authors who are not owners, members or collaborators,
  and asks before going on.
- **Two human gates**, never skipped and never inferred from silence.
- **No merges**, no marking a PR ready for review, no pushes to `main`, no
  force-pushes, and no GitHub posts without approval at a gate.
- **Lifecycle limits.** Only `lifecycle-verifier` runs bootstrap or
  teardown, only for `local-host`, and only after the opt-in. It goes
  through `.claude/bin/local-lifecycle`, which allows only `bootstrap` and
  `teardown` on `local-host`, plus `teardown --no-profile` for scenarios
  that test profile resolution. Bootstrap without a profile is refused,
  because it defaults to `aws`. The wrapper refuses to run from the main
  checkout or when a `.env` file exists, and removes the AWS, Azure and GCP
  credential variables from the environment; the toolbox still mounts its
  Azure login cache, `~/.krops-azure`. Cloud and bare-metal lifecycles stay
  human-only.

A `PreToolUse` hook, `.claude/hooks/guard-bash.sh`, enforces the hard limits
for the six subagents. `.claude/settings.json` enables it for everyone who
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

Its cases are tested by `.claude/hooks/test-guard-bash.sh`.

### Eval mode

```text
/issue-to-pr <issue> --eval <base-sha> <fix-pr>
```

Eval mode replays an issue that is already solved, from the `main` commit
just before the fix merged. The agents may not read the fix or anything
after the base commit. Gate 1 runs as usual; nothing is pushed or posted.
Instead the run writes `eval.md`, comparing the agents' work with the merged
fix: reproduction, root cause, files changed, tests, docs, checks and fix
rounds.

The cases and the results table are in
`.claude/skills/issue-to-pr/evals/cases.md`.

## Credentials

The workflow uses your own `gh` session to read issues and, after gate 2, to
push the branch and open the draft PR. It needs no cloud credentials, and
the lifecycle wrapper removes any it finds from the environment before it
starts the toolbox.

## Upgrading

`mise run validate` and the `validate` CI workflow check the syntax of the
hook and the lifecycle wrapper and run their tests,
`.claude/hooks/test-guard-bash.sh` and `.claude/bin/test-local-lifecycle.sh`.
When you change an agent, the skill, the hook or the lifecycle wrapper:

1. Add a test case for each new hook or wrapper rule.
2. Rerun the eval cases and record the date, the git hash of `.claude/` and
   each verdict in the results table in
   `.claude/skills/issue-to-pr/evals/cases.md`.
3. Update this page in the same pull request.

## See also

- [Contributing guide](../CONTRIBUTING.md):
  branch, commit and review conventions the agents follow.
- [Agent guidelines](../AGENTS.md):
  the repository rules every agent reads first.
- [Operations](./operations.md): the toolbox and the local-host lifecycle
  that `lifecycle-verifier` runs.
- [Documentation guidelines](./documentation.md): rules for this page.
