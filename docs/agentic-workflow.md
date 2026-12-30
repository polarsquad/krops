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
  and log of the run. It is git-ignored. If an earlier run left one, the
  workflow asks, then moves it to `<N>.<timestamp>` and starts fresh.
- Git worktrees under `../krops-worktrees/`: `_repro-<N>` for the
  reproduction (removed after gate 1), and one worktree per issue branch, which
  stays until you remove it (see [Cleaning up](#cleaning-up)). A leftover
  worktree or branch is never reused: the workflow warns about unsaved work and a
  local-host environment that is left, then removes and recreates it, or stops.

At the start it asks whether it may run the local-host lifecycle (bootstrap,
plan-defined scenarios, teardown) when the plan needs it. That run uses
Docker or Podman, takes roughly 20–60 minutes, and needs a machine without a
local-host environment, running or stopped. Without the opt-in, the gate 2
summary lists the lifecycle run as a step for a human.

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
| 7b. local-host lifecycle and the plan's scenarios | `lifecycle-verifier` | `lifecycle/report.md` |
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
- **The lifecycle run** reports `passed`, `failed`, `blocked` or `incomplete`.
  A run in which one of the plan's scenarios did not run is never `passed`.
  Scenarios may use only `local-host` bootstrap and teardown and read-only
  commands; the plan lists any other, such as one that stops a container, as a
  step for a human.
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
- **Lifecycle limits.** Only `lifecycle-verifier` runs bootstrap or
  teardown, only for `local-host`, and only after the opt-in. It goes
  through `.claude/bin/local-lifecycle`, which allows only `bootstrap` and
  `teardown` on `local-host`, plus `teardown --no-profile` for scenarios
  that test profile resolution (not in eval mode: on those older bases
  teardown defaults to `aws`). Bootstrap without a profile is refused,
  because it defaults to `aws`. The wrapper refuses to run from the main
  checkout or when a `.env` file exists, and keeps credentials away from the
  toolbox (see [Credentials](#credentials)). Cloud and bare-metal lifecycles
  stay human-only.
- **An existing local-host environment is left alone.** Container and cluster
  names are fixed per machine, so the wrapper refuses to bootstrap while a
  local-host environment exists, running or stopped, and refuses to tear down
  one that its own worktree did not create. It also refuses when the container
  engine does not list its containers. It keeps its record in the worktree's
  private git directory, so tear an environment down before you remove its
  worktree. The wrapper also refuses both while any krops toolbox container
  runs, because that may be another bootstrap that has created nothing yet.
  Do not start a local-host bootstrap yourself while the workflow runs one. If
  yours starts at any point during that run and ends first, or runs outside the
  toolbox, the wrapper may not see it, take your environment for its own and
  delete it. The wrapper looks only at the engine it uses, Docker or Podman.

A `PreToolUse` hook, `.claude/hooks/guard-bash.sh`, enforces the hard limits
for the six subagents. `.claude/settings.json` enables it for everyone who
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
  and `podman` commands that are not on a list of read commands.
  `lifecycle-verifier` may also build the toolbox image, but not push or
  export it (`--push`, `--output`, `--cache-to`);
- `mise x`, except for `cargo`, `kubectl`, `helm`, `kind` and the repository's
  Python tests, because mise gives the program the values in `.env`;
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
either; only a path or glob that names them is. The same goes for a recursive
search in Bash: `grep -r KEY .` in a directory with a `.env` file prints
matching lines from it, while `rg` skips hidden and git-ignored files unless told
otherwise. The hook also cannot stop a program from printing its own
environment. That holds the `.env` values when mise loaded them, for example in
`cargo test` under `mise x`, in a tool started through a mise shim, or when
Claude Code was started from a shell with mise activated in a checkout that has
a `.env` file. The hook also blocks some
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

### Cleaning up

`git worktree remove` removes the worktree of an issue. If a lifecycle run left
a local-host environment behind, tear it down first, from that worktree, with
`scripts/toolbox-run.sh teardown local-host`: the kubeconfig that the teardown
needs, and the wrapper's record of the environment, go away with the worktree.

On Linux with a rootful
engine, a lifecycle run can leave files owned by root in the worktree, for
example under `.kube/`, and the removal then fails halfway. The lifecycle report
lists this under "Cleanup". Take ownership first:

```sh
sudo chown -R "$(id -u):$(id -g)" ../krops-worktrees/<branch>
git worktree remove ../krops-worktrees/<branch>
```

The lifecycle run also leaves the toolbox image it built,
`krops-toolbox:issue-<N>` or `krops-toolbox:repro-<N>`. Remove it with
`docker rmi` or `podman rmi`.

## Credentials

The workflow uses your own `gh` session to read issues and, after gate 2, to
push the branch and open the draft PR. It needs no cloud credentials.

Before it starts the toolbox, the lifecycle wrapper removes the AWS, Azure and
GCP credential variables, `GITHUB_TOKEN`, `GITHUB_USER` and `GIT_REPO_URL` from
the environment: only the environments that Flux syncs from GitHub use the last
three. It also gives `scripts/toolbox-run.sh` an empty home directory, so the
toolbox does not get your Azure login cache, `~/.krops-azure`. Docker and Podman
keep using their own configuration.

## Upgrading

`mise run validate` and the `validate` CI workflow check the syntax of the
hook and the lifecycle wrapper and run their tests,
`.claude/hooks/test-guard-bash.sh` and `.claude/bin/test-local-lifecycle.sh`.
When you change an agent, the skill, the hook or the lifecycle wrapper:

1. Add a test case for each new hook or wrapper rule. For the secret scan, which
   the same two checks run, use
   `.claude/skills/issue-to-pr/test-scan-public-text.sh`.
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
