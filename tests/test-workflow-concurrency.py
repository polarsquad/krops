#!/usr/bin/env python3
"""Regression test for push-to-main concurrency in the CI workflows (#877).

Workflows that run on both pull requests and pushes to main must cancel a
stale run only on pull requests. On main, every merged commit needs its own
run: a shared concurrency group cancels the earlier commit's run when PRs
merge in quick succession, which shows up as a red X on main. GitHub keeps
only one pending run per group, so `cancel-in-progress: false` alone is not
enough; the group must be unique per commit on push.
"""

import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO_ROOT / ".github/workflows"

PR_ONLY_CANCEL = "${{ github.event_name == 'pull_request' }}"
PER_COMMIT_ON_PUSH = "${{ github.event_name == 'pull_request' && github.ref || github.sha }}"


def triggers(workflow: dict) -> dict:
    # PyYAML parses an unquoted `on:` as the boolean True.
    block = workflow.get("on", workflow.get(True))
    return block if isinstance(block, dict) else {}


def check(path: Path) -> list[str]:
    workflow = yaml.safe_load(path.read_text())
    on = triggers(workflow)
    if "push" not in on or "pull_request" not in on:
        return []

    concurrency = workflow.get("concurrency")
    if concurrency is None:
        return []
    if not isinstance(concurrency, dict):
        return [f"{path.name}: concurrency must be a mapping, got {concurrency!r}"]

    failures = []
    cancel = concurrency.get("cancel-in-progress", False)
    if cancel not in (False, PR_ONLY_CANCEL):
        failures.append(
            f"{path.name}: cancel-in-progress must be false or {PR_ONLY_CANCEL!r} "
            f"so main runs are never cancelled, got {cancel!r}"
        )
    group = str(concurrency.get("group", ""))
    if PER_COMMIT_ON_PUSH not in group:
        failures.append(
            f"{path.name}: concurrency group must contain {PER_COMMIT_ON_PUSH!r} "
            f"so each main commit gets its own group, got {group!r}"
        )
    return failures


def main() -> int:
    failures = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        failures.extend(check(path))

    if failures:
        print("workflow concurrency check FAILED:", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1

    print("workflow concurrency check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
