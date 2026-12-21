#!/usr/bin/env python3
"""teardown.sh must refuse to run without an explicit environment (#879).

Teardown used to fall back to aws when it got no positional argument and an
unset or empty KROPS_PROFILE. An operator who forgot the argument after a
local-host bootstrap got the aws path against the local world. The script
now has no default: with no environment (an empty argument counts as none)
it exits 1 before any output line, check or mutation, and lists the valid
environments. An unknown name is validated before the
`>>> Teardown environment:` line, so it prints only the unsupported-profile
error. The Rust CLI (`krops-bootstrap teardown`) does the same and is
covered by its in-file unit tests.

Each case runs the real teardown.sh with a fully replaced environment:
PATH is an empty temporary directory and HOME is a temporary directory.
With an empty PATH no external tool (kind, kubectl, helm, aws, docker,
podman) can run, even if the script regressed and fell through to a
teardown path. The test asserts exit code 1, an empty stdout (nothing ran
and no environment line was printed) and the exact stderr line.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "teardown.sh"
REFUSAL = (
    "ERROR: teardown requires an explicit environment; none was given as the "
    "argument or in KROPS_PROFILE (expected 'local-host' or 'aws')"
)
UNSUPPORTED_BOGUS = "ERROR: unsupported profile 'bogus' (expected 'local-host' or 'aws')"

CASES = [
    ("no argument, no KROPS_PROFILE", {}, [], REFUSAL),
    ("empty KROPS_PROFILE, no argument", {"KROPS_PROFILE": ""}, [], REFUSAL),
    ("empty positional argument", {}, [""], REFUSAL),
    ("empty KROPS_PROFILE and empty positional", {"KROPS_PROFILE": ""}, [""], REFUSAL),
    ("unknown positional bogus", {}, ["bogus"], UNSUPPORTED_BOGUS),
    (
        "unknown KROPS_PROFILE=bogus overrides positional local-host",
        {"KROPS_PROFILE": "bogus"},
        ["local-host"],
        UNSUPPORTED_BOGUS,
    ),
]


def main() -> int:
    bash = shutil.which("bash")
    if bash is None:
        print("FAIL: bash not found", file=sys.stderr)
        return 1

    failed = 0
    with tempfile.TemporaryDirectory() as empty_path, tempfile.TemporaryDirectory() as home:
        for name, extra_env, args, expected in CASES:
            env = {"PATH": empty_path, "HOME": home, **extra_env}
            result = subprocess.run(
                [bash, str(SCRIPT), *args],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            stderr = result.stderr.strip()
            problems = []
            if result.returncode != 1:
                problems.append(f"exit code {result.returncode}, expected 1")
            if result.stdout != "":
                problems.append(f"stdout not empty: {result.stdout!r}")
            if stderr != expected:
                problems.append(f"stderr\n  expected: {expected!r}\n  actual:   {stderr!r}")
            if problems:
                print(f"FAIL [{name}]: " + "; ".join(problems), file=sys.stderr)
                failed += 1
            else:
                print(f"ok   [{name}]")

    if failed:
        print(f"{failed} case(s) failed", file=sys.stderr)
        return 1
    print("teardown.sh refuses to run without an explicit environment")
    return 0


if __name__ == "__main__":
    sys.exit(main())
