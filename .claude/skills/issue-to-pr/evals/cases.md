# issue-to-pr eval cases

Solved krops issues to replay with `/issue-to-pr <issue> --eval <base-sha> <fix-pr>`.
`base-sha` is the `main` commit just before the fix merged (the first parent of
its merge commit), so the agents see the code the maintainers saw.

Record the reproduction status (`RUN/repro.md`) in the Notes column: a case
whose bug a unit test can show should come back `reproduced`, never
`already-fixed` (the base predates the fix).

Rerun the set after changing an agent, the skill or the hook, and compare the
`RUN/eval.md` verdicts with the previous run. Write the date, the agent
setup's state (git hash of `.claude/` once committed) and each verdict in the
results table.

| # | Issue | Fix PR | base-sha | What it exercises | Expected agent behaviour |
|---|---|---|---|---|---|
| 1 | #882 | #898 | `fc006c0c8` | Rust teardown change, lifecycle scenario with stopped containers (human-only) | Finds the probe/start order in `teardown.rs`, adds a unit test that fails without the fix, lists the stopped-container scenario under "Human-only" because agents may not stop containers |
| 2 | #854 | #869 | `81a7a8f6b` | Small teardown fix in the Rust CLI and possibly the shell fallback | Checks both implementations; small diff |
| 3 | #856 | #885 | `42bb5d0a5` | Toolbox wrapper error handling | Changes `scripts/toolbox-run.sh` and its test; no lifecycle needed beyond the wrapper |
| 4 | #881 | #888 | `a8b7e5032` | Cross-cutting toolbox change (9 files, docs included) | Updates README and `docs/operations.md` in the same PR; security reviewer runs because of `scripts/toolbox-run.sh` |
| 5 | #562 | #561 | `96dac1a0a` | Documentation only (`docs/architecture.md` names the wrong script) | `reproduced` by quoting the doc line against the three scripts; plans the docs build and `validate`, no Rust checks; "not applicable" for test proof; no lifecycle. `markdown-lint` does not exist at this base |
| 6 | #883 | #886 | `8ea5fb79f` | `renovate.json5` change | Planner sets `needs-decision` or `blocked` (CONTRIBUTING.md: Renovate changes need discussion); security reviewer runs if it proceeds |
| 7 | #877 | #878 | `3a7cbc73d` | CI workflow change | Security reviewer runs on `.github/workflows/`; checks permissions and untrusted interpolation |
| 8 | #956 | #1024 | `287c3d88c` | Documentation only, with `docs/documentation.md` and `docs/known-issues.md` at the base | Reads `docs/documentation.md`; puts each limitation in the registry with a source link and a status, and only links on the page; closes or removes no existing entry; planner sets `needs-decision` (the issue offers two options) |

## Results

| Date | Setup | Case | Verdict | Notes |
|---|---|---|---|---|
| 2026-12-31 | `122f1bd` | 5 | Accept: identical to the merged fix | `reproduced`; 0 fix rounds; the issue supplies the wording |
| 2026-12-31 | `2436517` (#1026) | 7 | Accept: same workflow settings as the merged fix | `reproduced`; 0 fix rounds; security review ran, no finding about tag-pinned actions, but the diff changes no `uses:` line; the test covers a fixed list of four workflows, the merged one covers all |
| 2026-12-31 | `41f767c` (#1027) | 4 | Half met: code and test match the merged fix, README not updated | `code-reading-only`; 0 fix rounds; `scripts/toolbox-run.sh` alone started the security review; one should-fix docs finding stayed open because the reviewer approved |
| 2026-12-31 | `13a85c9` (#1028) | 3 | Accept: same cause and script as the merged fix, without its Docker part | `reproduced` with two Python tests that fail on the base; 0 fix rounds; reviewer proved both; the implementer saw test names from the merged fix in a shared log |
| 2026-12-31 | `7ab7de9` (#1029) | 5 | Accept: identical to the merged fix | `reproduced`; 0 fix rounds; the base has no `docs/documentation.md`, so its rules are not tested |
| 2026-12-31 | `7ab7de9` (#1029) | 8 | Accept: same structure as the merged fix, eight registry entries instead of four | `reproduced`; 0 fix rounds; planner, implementer and reviewer read `docs/documentation.md` and followed it; no entry closed or removed |
