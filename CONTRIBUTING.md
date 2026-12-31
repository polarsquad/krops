# Contributing to krops

krops is a working reference implementation, not a product: it shows how to
run cloud infrastructure through the Kubernetes API with CAPI, Flux, and
provider operators, and nothing else. Contributions that sharpen that
demonstration, make it reproducible on more platforms, or make it safer to
operate are welcome. Contributions that turn it into a framework are not.

This guide covers where the project stands, where help is wanted, and how a
change gets from an idea to `main`. `AGENTS.md` holds the same rules in the
form AI coding agents consume; the two files must agree, so update both when
you change a workflow.

## Where the project stands

Work is organized into numbered milestones that build on each other.

| Milestone | State | What it delivered or still owes |
|---|---|---|
| 1-renovate-foundations | closed | Renovate as the hosted GitHub App, the central version catalog retired, a shared integration-test harness (`tests/renovate_harness.py`) |
| 2-rust-bootstrap | closed | `krops-bootstrap`, the Rust CLI covering bootstrap, pivot, and teardown; `bootstrap.toml` as the repository-owned configuration; the toolbox container image |
| 3-environments | open | `local-talos` is complete (hardware acceptance run done, #105 closed; the PXE/Tinkerbell-Workflow transport run #225 is the only open item). Azure (#71) and GCP (#72) are wired end to end on main; live acceptance runs and automated teardown remain |
| 4-hardening | open | Air-gap supply chain (#80): digest pins everywhere, signed SBOMs, offline verification, transactional updates. The build, signing, and publication model needs a design decision first (#138) |

Two facts follow from that table and shape what a contributor can rely on:

- The shell scripts (`bootstrap.sh`, `pivot.sh`, `teardown.sh`) are still the
  native reference path. They are retired only after the CLI passes a live
  parity run on every environment. `local-host` has passed; the `aws` run
  (#143) has not happened yet because it provisions a billed EKS cluster.
- No semver toolbox release exists yet. Published images live at
  `ghcr.io/polarsquad/krops-toolbox` (`X.Y.Z`, `X.Y`, and `latest`); build
  the image from your checkout only for unreleased changes
  (`docs/operations.md`).

Outside the milestones, the open backlog groups into four themes. These are
the best places to start if you are new to the repository.

| Theme | Issues | Why it matters |
|---|---|---|
| Documentation structure | #151, #149, #150, #152 | README, AGENTS.md, and `docs/` overlap and drift; external links are unchecked; `bootstrap.toml` should be the single configuration reference; "environment" is used for two different things |
| Developer experience | #139, #134, #135, #153 | A stale host toolchain broke a PR once; validation tools should come from mise in CI too; merged branches are not auto-deleted |
| Python quality | #160, #161, #162, #164 | A ruff gate exists (`mise run validate` lints the whole repo for unused imports and `subprocess.run` checks); a pytest runner is not yet applied to `tests/` and `airgap/tests/`; Renovate parser resilience and the Dependency Dashboard are unverified |
| Air-gap coverage gaps | #170, #136, #137 | The digest gate misses new source types; Renovate cannot pin digests in `airgap/scripts/*.sh`. (#165, #173, and #142 from this theme have landed.) |

Labels mark the entry points:

- [`good first issue`](https://github.com/polarsquad/krops/labels/good%20first%20issue):
  scoped, self-contained, no cloud account or hardware needed. Mostly
  documentation and script fixes.
- [`help wanted`](https://github.com/polarsquad/krops/labels/help%20wanted):
  larger items the maintainers are not actively working on, including the
  Azure and GCP providers and the Python test tooling.
- `bug`, `documentation`, `enhancement` classify the change type.

Issues without those labels are either in progress, blocked on a design
decision, or need an operator with AWS or bare-metal access.

## Ways to contribute

- Run the `local-host` lifecycle on your machine and report what breaks. This
  is the most useful contribution with the lowest cost. It needs only Docker
  or Podman.
- Pick an issue from the themes above. Comment on it before starting so work
  is not duplicated; milestone descriptions state ordering constraints where
  they exist.
- Add a provider or environment. `docs/extending.md` documents the pattern
  (CAPA reference wiring, then Azure, Talos, and k0smotron sections).
  `mgmt/local-talos/` is the worked example of a complete new environment
  landing as a series of small PRs (#155, #169, #171).
- Improve the documentation. Every `docs/` page is fair game; the README
  should get shorter, not longer (#151).
- Review open pull requests. Rendered Flux diffs make review approachable
  without cluster access.

Ideas that need discussion before code: a new cloud provider, a change to the
bootstrap sequence, anything that touches `renovate.json5`, and anything
that changes the shape of `bootstrap.toml`. Open an issue first.

## Setting up

The toolbox container is the primary lifecycle interface; native tools are
for development and validation.

```sh
git clone https://github.com/polarsquad/krops.git
cd krops
mise trust
mise install                 # kubectl, kind, flux2, sops, age, jq, helm, clusterctl, ...
docker build -f bootstrap-rs/Dockerfile -t krops-toolbox:dev .
export TOOLBOX_IMAGE=krops-toolbox:dev
mise run validate            # must pass on a clean checkout before you change anything
```

Requirements:

- Mise at or above `min_version` in `mise.toml`; older versions refuse to
  run in the checkout. Renovate moves that pin to recent mise releases, so
  run `mise self-update` after a mise bump merges. Renovate holds mise bumps
  48 hours after release, so `mise self-update` can always install the
  required version ([#889](https://github.com/polarsquad/krops/issues/889)).
- Docker, or Podman 5.5+ (on macOS, a rootful `podman machine`; see
  [Known issues](docs/known-issues.md#podman-on-macos-needs-a-rootful-podman-machine)).
  kind creates clusters through the mounted engine socket.
- Rust via rustup only when building `bootstrap-rs/` outside the image; the
  pin is `bootstrap-rs/rust-toolchain.toml`.
- Node 24 or newer only for the Renovate tests and dry-run
  (`mise x node@24 -- ...`).
- Python 3 for the test scripts under `tests/` and `airgap/tests/`.

Environment layers: `mise.aws.toml`, `mise.azure.toml`, `mise.gcp.toml`,
`mise.local-host.toml`, and `mise.local-talos.toml` add per-environment
tools and helper tasks; they run in the toolbox image (`--entrypoint mise`,
see `docs/operations.md`), and the host `mise install` is only needed for
`mise run validate` and the docs tasks. Contributors without an AWS account
or bare metal should work in `local-host`; it walks the full bootstrap,
pivot, workload, and teardown chain with no cloud cost.

## Rules that apply to every change

These come from `AGENTS.md` and are not negotiable.

1. Edit YAML in Git; never mutate a cluster by hand. Use `kubectl` to
   inspect, then make the persistent change in the repository and let Flux
   converge.
2. Flux tracks `main`. Nothing reconciles until merged. Do not describe a fix
   as live before then.
3. Secrets go through SOPS and age. Encrypted files are named `*.sops.yaml`
   and only `data`/`stringData` fields are encrypted. `age.agekey` and `.env`
   are gitignored and must stay that way. Never commit plaintext credentials.
   For age-identity compromise, revoke all still-valid current/historical
   exposed credentials, replace recipients and data keys, and coordinate
   bootstrap-owned live secret replacement as described in
   [Age-key compromise recovery](docs/secrets.md#age-key-compromise-recovery).
4. Run `mise run validate` before pushing.

Additional conventions:

- Each component pairs a plain kustomize root (`kustomization.yaml`) with a
  Flux `Kustomization` (`flux-ks.yaml`). Register new components in the
  parent `kustomization.yaml` and order them with `dependsOn` and
  `wait: true`.
- Per-cluster values come from `postBuild.substituteFrom: cluster-vars`, not
  from hardcoded strings.
- Dependency versions live in the files that consume them and are updated by
  Renovate. Do not reintroduce a central version list. If you add a new
  pinned dependency, add Renovate coverage for it in the same PR and prove it
  with the dry-run described in `AGENTS.md` ("Editing renovate.json5").
- External images in air-gap sources must be pinned as
  `repository:tag@sha256:<digest>`. The digest gate runs in `mise run
  validate` and in CI.
- When a change affects repository structure, workflows, or how to navigate
  the repository, update `AGENTS.md` and the relevant `docs/` page in the
  same PR. The same applies when the repository moves forward in a way the
  docs describe: a provider or operator pin bump, a lifecycle change, a new
  environment or component, or a discovered or resolved limitation updates
  the affected `docs/` pages in the same PR, and a discovered or resolved
  limitation, provider constraint, or platform constraint is recorded in the
  known issues registry (`docs/known-issues.md`) with linked sources. Remove
  a registry entry only when the fix is merged or confirmed gone in a live
  run, and note what closed it.

## Making a change

### Branch and commits

- Branch from `main`. The usual branch shape is `<type>/<issue>-<slug>`,
  for example `feat/104-toolbox-image` or `fix/100-teardown-local-host-preflight`.
  Drop the issue number when there is none. `renovate/*` is reserved for
  Renovate.
- Commit messages follow Conventional Commits: `feat`, `fix`, `docs`,
  `chore`, `refactor`, `test`, `ci`, with an optional scope such as
  `feat(local-talos):` or `docs(agents):`. Reference the issue in the body
  (`Refs #74`, `Closes #172`).
- Write the body for a reader who was not in the room: what was wrong, what
  changed, how it was verified. Merged PRs #171 and #176 are good examples.
- Aim for one commit per PR. If the change does not fit in one commit
  message, it is probably more than one PR (see [Scope](#scope)).
- Once review has started, push follow-up changes as new commits
  (`git commit --fixup` is fine) so reviewers can see what changed since
  their last pass. Do not force-push a branch that someone else has
  commented on unless a maintainer asks for it.
- Every PR is squash-merged: `main` gets exactly one commit per PR. The
  commit title is the PR title and the commit body is the PR description,
  so write both to the same Conventional Commits standard as a commit.
  Individual commit messages on the branch, including "wip" and fixups,
  do not reach `main`.
- Commit count is not checked in CI. The convention is a nudge toward
  small PRs, not a gate.

### Scope

- One logical change per PR. Large features land as a numbered series
  (`(#105, 1/3)`, `2/3`, `3/3`) where each PR is reviewable and mergeable
  on its own.
- Reviewers may ask for a PR to be split when it is too big to review
  comfortably. The number of commits does not matter here; the size and
  spread of the diff does.
- File each distinct problem you find as its own issue, cross-referenced to
  the issue or PR where you found it. Do not fold unrelated fixes into a
  feature PR.

### Validate locally

Run the checks that match what you touched. CI runs all of them.

| You changed | Run |
|---|---|
| Anything | `mise run validate` (shell syntax, air-gap digest gate, `bootstrap.toml` cross-check, every kustomize overlay) |
| `README.md` or `docs/` | `mise run docs-build` (assembles `build/docs/` and runs the strict MkDocs build that CI gates on) |
| Any Markdown file | `mise run markdown-lint` (`mise run markdown-lint-fix` for mechanical fixes); the shared rules live in `.markdownlint-cli2.jsonc` |
| `tools/assemble_docs.py` | `mise run docs-test`, then `mise run docs-build` |
| `mgmt/` or `workload/` YAML | `yamllint` with the CI settings (line length and document start disabled, `*.sops.yaml` ignored) |
| `bootstrap-rs/` | `cargo fmt --check`, `cargo clippy --locked --all-targets -- -D warnings`, `cargo build --locked`, `cargo test --locked` |
| `renovate.json5` or a pinned version | The pinned dry-run from `AGENTS.md`, then `mise x node@24 -- python3 tests/test-renovate-coverage.py` and `python3 airgap/tests/test-renovate-digest-pinning.py` |
| `bootstrap.toml` or anything it references | `python3 tests/test-bootstrap-config.py` |
| `airgap/` | `python3 airgap/tests/test-airgap-image-digests.py --all` for a full audit |
| Lifecycle scripts or the CLI | A full `local-host` bootstrap and teardown through the toolbox |
| `.claude/` (the agentic workflow) | `bash .claude/hooks/test-guard-bash.sh`, `bash .claude/bin/test-local-lifecycle.sh`; rerun the eval cases as described in `docs/agentic-workflow.md` |

### Optional: the agentic workflow

Maintainers using Claude Code can run `/issue-to-pr <N>` to have AI
subagents reproduce, plan, implement, review and verify an issue. A human
approves the plan and the push, and the result is an ordinary draft PR that
follows every rule on this page. See
[the agentic workflow](docs/agentic-workflow.md).

### Open the pull request

- Fill in the PR description with the problem, the change, and the
  verification you ran, including command output where it proves a claim.
- Link the issue. Use `Closes #N` only when the PR completes the whole issue.
- Expect these automated checks:
  - `validate`: air-gap digest pins, kustomize builds, Renovate coverage,
    `bootstrap.toml` cross-check, YAML lint, and a Python lint gate.
  - `bootstrap-rs`: fmt, clippy, build, test for the Rust CLI.
  - `docs`: assembles the MkDocs site and fails on broken links or missing
    nav pages.
  - `links`: external links in Markdown files are checked with lychee; runs
    on PRs that touch `**.md`.
  - `markdown-lint`: markdownlint-cli2 over the tracked Markdown files with
    the shared rules in `.markdownlint-cli2.jsonc`.
  - `konflate`: the PR rendered as a Flux diff (blast radius, image changes,
    render failures), posted as a PR comment and required for merge. This
    job is skipped for pull requests from forks because it would run
    untrusted sources through konflate. A maintainer may recreate your
    branch inside the repository to obtain the render before merging.
  - `airgap-image-existence`: for PRs touching `airgap/`, confirms the
    digest-pinned images still resolve.
- Review is done against the rendered diff and the evidence in the
  description, not against intent. If a reviewer asks for evidence, add it
  to the PR rather than replying with a description.
- `main` accepts no direct pushes, deletions, or force-pushes, and squash
  is the only merge method. Maintainers merge once checks are green and the
  review is resolved, and check that the PR title and description read well
  as the final commit message before merging. For Renovate PRs, clear the
  prefilled commit body, because the description contains full upstream
  release notes.
- The `merge-to-main` ruleset requires five checks before a merge: `Build
  kustomize overlays`, `Lint Python (ruff)`, `Lint YAML`, `Rendered Flux
  diff` and `Zarf mise asset pin`. `Air-gap image digest pins` stays
  advisory for now, because it needs live registries and an upstream outage
  would block every merge (#994). The require-branches-up-to-date rule
  stays off, because Renovate only rebases on conflict. The required check
  names must match the job names exactly.

## Testing against real infrastructure

- `local-host` is free and covers the full lifecycle. Use it by default.
- `aws` provisions billed resources: EKS control planes, node groups, RDS
  instances, VPCs, and load balancers. Teardown deletes real AWS resources
  in two regions and removes the `clusterawsadm` CloudFormation stack. Run it
  only in an account you control, with the quotas in `docs/operations.md`
  established, and confirm the sweep completed.
- `local-talos` needs a reachable Tinkerbell stack and a machine you are
  willing to PXE-boot. Teardown releases the Hardware resource and never
  wipes the disk.
- The nightly `air-gapped` workflow runs on `main` (GitHub schedules fire on
  the default branch only) or by manual dispatch. Air-gap changes are
  verified locally with `airgap/scripts/offline-run.sh`; see
  `docs/airgap.md` for the checklist.

## Reporting problems

- Bugs and proposals: open a GitHub issue. State the environment
  (`aws`, `azure`, `gcp`, `local-host`, `local-talos`), the commit on
  `main`, the command, and the observed output.
- Security-sensitive findings (a leaked credential, a bypass of the SOPS or
  signing chain): do not open a public issue. Report it privately through
  the repository security advisory form (`SECURITY.md`).

## License

krops is licensed under the Apache License 2.0 (`LICENSE`). By submitting a
contribution you agree that it is licensed under the same terms. The project
does not currently require a Developer Certificate of Origin sign-off.

OCI publication from linked worktrees uses host Git metadata forwarded by
`scripts/toolbox-run.sh`. For raw toolbox helper runs, follow the metadata
exports in [operations](docs/operations.md#helper-tasks-in-the-toolbox).
Keep `KROPS_OCI_GIT_SHA`, `KROPS_OCI_GIT_REF`, and `KROPS_OCI_SOURCE_URL` out
of `.env`. Run `python3 tests/test-oci-push-worktree.py` when changing the
wrapper or `oci-push`; validate and CI also run this gate.
