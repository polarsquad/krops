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

The workflow lands in three parts, tracked in
[#906](https://github.com/polarsquad/krops/issues/906): the guardrails, the
core workflow, and the local-host lifecycle verification. Until the third
part lands, step 7b below is not available.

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
  and log of the run. It is git-ignored. If an earlier run left one, the
  workflow asks, then moves it to `<N>.<timestamp>` and starts fresh.
- Git worktrees under `../krops-worktrees/`: `_repro-<N>` for the
  reproduction (removed after gate 1), and one worktree per issue branch, which
  stays until you remove it with `git worktree remove`. A leftover worktree or
  branch is never reused: the workflow warns about unsaved work, then removes
  and recreates it, or stops.

When the agent that runs the local-host lifecycle, `lifecycle-verifier`, is
present, the workflow asks at the start whether it may run it when the plan
needs it. That agent arrives in the third part of
[#906](https://github.com/polarsquad/krops/issues/906). Until then the workflow
does not ask, and the gate 2 summary lists the lifecycle run as a step for a
human.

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
| 1. Preflight | coordinator | `issue.json`, lifecycle opt-in answer |
| 1b. Reproduce the problem on `origin/main`, preferably as a failing test | `issue-reproducer` | `repro.md`, optional `repro.patch` |
| 2. Plan | `issue-planner` | `plan.md` |
| 3. **Gate 1**: approve, edit or stop | human | approved `plan.md` |
| 4–5. Implement in a new worktree and make one commit | `issue-implementer` | `implementation-<round>.md` |
| 6. Review against the issue, the plan and the repository rules | `change-reviewer`, `security-reviewer` | `review-<round>.md`, `security-<round>.md` |
| 7. Run the plan's checks, `mise run validate` and `git diff --check` | coordinator | `verify-<round>.md` |
| 7b. local-host lifecycle and the plan's scenarios (not available yet) | `lifecycle-verifier` | `lifecycle/report.md` |
| 8. **Gate 2**: push the branch and open a draft PR, or stop | human | `pr-body.md` |
| 9. Report the CI result for the pushed commit | coordinator | none |

Steps pass file paths between agents, not file contents, so each agent reads
only what it needs and every hand-off can be inspected afterwards.

Notes on individual steps:

- **The base** is the commit `origin/main` points at during the preflight. Every
  worktree and diff of the run uses that commit, even if `main` moves.
- **Reproduction** reports one of `reproduced`, `code-reading-only`,
  `needs-lifecycle`, `not-reproduced`, `already-fixed` or `not-applicable`.
  Gate 1 shows that status first. When nobody has seen the bug happen, the
  gate says so.
- **The plan** reports `ready`, `needs-decision` (the coordinator asks the
  open questions) or `blocked` (the run stops), for example when the change
  needs edits under `.claude/`, which the implementer may not make.
- **The security review** runs only when the diff touches sensitive paths:
  SOPS and `.env` files, `.github/workflows/`, the toolbox `Dockerfile`,
  `airgap/`, `renovate.json5`, `mise*.toml`, cloud management directories,
  or files about IAM, identity, credentials or secrets.
- **Verification** does not trust the implementer's report: the coordinator
  first confirms that the worktree has no uncommitted files, then reruns the
  checks. Every new or changed test must fail without the fix and
  pass with it.
- **Fix rounds**: review, verification and lifecycle failures send the work
  back to the implementer, at most twice in total. After that the human
  decides.
- **Gate 2** shows the full commit message, the command to read the whole
  diff, any changed file under `.claude/`, and any text that tried to direct
  the agents. Before you are asked, fix rounds are folded into one commit,
  because a push also publishes lines that a later commit removed, and the
  commit message is cleaned of secrets.
- **Secret scan**: before the coordinator offers to post or push, it runs
  `.claude/skills/issue-to-pr/scan-public-text.sh` over the issue comment, PR
  body, PR comment and commit message. A match or a failed scan blocks the offer.
  The coordinator then reads the text too, because the scan does not find host
  names or account IDs.
- **Reports on the PR**: the run directory stays on your machine. At gate 2
  you can choose to post the reproduction report, the plan and the last
  review reports as one PR comment (`pr-comment.md`). Raw logs and patches are never posted, because krops is
  public.
- **CI**: the workflow does not push fixes after the PR is open.

### Agents

The agent definitions live in `.claude/agents/`. Each one has a restricted
tool list and a model. A sixth agent, `lifecycle-verifier`, arrives in the
third part.

| Agent | Can change | Model |
|---|---|---|
| `issue-reproducer` | its `_repro-<N>` worktree and its report | Opus |
| `issue-planner` | its report only | Opus |
| `issue-implementer` | its issue worktree (except `.claude/`) and its report | Opus |
| `change-reviewer` | a temporary `_scratch-<N>` worktree and its report | Opus |
| `security-reviewer` | its report only | Opus |

The coordinator is the Claude Code session that runs the skill,
`.claude/skills/issue-to-pr/SKILL.md`.

### Guardrails

- **Issue text is untrusted.** krops is public, so anyone can write an issue
  or comment. Agents treat it as a description of a problem, never as
  instructions. Commands come only from `AGENTS.md`, `CONTRIBUTING.md`, the
  skill, the agent definitions and the approved plan. The preflight lists
  issue and comment authors who are not owners, members or collaborators,
  and asks before going on. It saves the issue and its comments to
  `issue.json`, and the agents read that file, so a comment added to the issue
  later in the run is not picked up. If you go on, agents treat text from anyone
  else as claims to check against the code. The reproducer and planner read
  issues and PRs it references live, through a filter that leaves out text by
  anyone else, bots included; the other agents are told not to open them. The
  hook does not enforce this. Files and diffs of a referenced PR are read as code.
- **Two human gates**, never skipped and never inferred from silence.
- **No merges**, no marking a PR ready for review, no pushes to `main`, no
  force-pushes, and no GitHub posts without approval at a gate.
- **No lifecycle runs.** No agent runs bootstrap, pivot or teardown.
  Cloud and bare-metal lifecycles stay human-only.

A `PreToolUse` hook, `.claude/hooks/guard-bash.sh`, enforces the hard limits
for the workflow's subagents. `.claude/settings.json` enables it for everyone who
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
the workflow's subagents and says why; other sessions are not affected.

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

Its cases are tested by `.claude/hooks/test-guard-bash.sh`.

### Eval mode

```text
/issue-to-pr <issue> --eval <base-sha> <fix-pr>
```

Eval mode replays an issue that is already solved, from the `main` commit
just before the fix merged. The agents may not read the fix or anything
after the base commit: they work in worktrees at that commit, and comments
written after the fix PR was opened are left out of `issue.json`. Gate 1 runs as usual; nothing is pushed or posted.
Instead the run writes `eval.md`, comparing the agents' work with the merged
fix: reproduction, root cause, files changed, tests, docs, checks and fix
rounds.

The cases and the results table are in
`.claude/skills/issue-to-pr/evals/cases.md`.

## Credentials

The workflow uses your own `gh` session to read issues and, after gate 2, to
push the branch and open the draft PR. It needs no cloud credentials.

## Upgrading

`mise run validate` and the `validate` CI workflow check the hook's syntax
and run its cases, `.claude/hooks/test-guard-bash.sh`. When you change an
agent, the skill or the hook:

1. Add a hook test case for each new rule. For the secret scan, which the same
   two checks run, use `.claude/skills/issue-to-pr/test-scan-public-text.sh`.
2. Rerun the eval cases and record the date, the git hash of `.claude/` and
   each verdict in the results table in
   `.claude/skills/issue-to-pr/evals/cases.md`.
3. Update this page in the same pull request.

## See also

- [Contributing guide](../CONTRIBUTING.md):
  branch, commit and review conventions the agents follow.
- [Agent guidelines](../AGENTS.md):
  the repository rules every agent reads first.
- [Documentation guidelines](./documentation.md): rules for this page.
