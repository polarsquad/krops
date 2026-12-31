#!/usr/bin/env python3
"""Every test file runs in a workflow (#995).

Regression: seven tests ran only in the local `mise run validate`, and one
ran nowhere. A new test file that no workflow names never fails CI on the
regression it was written for.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
TEST_DIRS = (REPO_ROOT / "tests", REPO_ROOT / "airgap" / "tests")


def workflow_text() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8") for path in sorted(WORKFLOWS.glob("*.yml"))
    )


def main() -> int:
    text = workflow_text()
    missing = []
    for directory in TEST_DIRS:
        for path in sorted(directory.glob("test-*.py")):
            if path.name not in text:
                missing.append(str(path.relative_to(REPO_ROOT)))
    if missing:
        print("workflow test coverage check FAILED:", file=sys.stderr)
        for path in missing:
            print(
                f"  - {path} is not named in any workflow under .github/workflows/",
                file=sys.stderr,
            )
        return 1
    print("workflow test coverage OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
