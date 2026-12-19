#!/usr/bin/env python3
"""teardown.sh must print its environment and its source first (#879).

Teardown resolves its environment as ${KROPS_PROFILE:-${1:-aws}}. An
operator who forgot the argument after a local-host bootstrap got the aws
path with no hint until a later CAPA wait message. The script now prints
`>>> Teardown environment: <name> (from <source>)` as its first output
line, before any check or mutation, using the same wording as the Rust
CLI (`krops-bootstrap teardown`, covered by its in-file unit tests).

Each case runs the real teardown.sh with a fully replaced environment:
PATH is an empty temporary directory and HOME is a temporary directory.
With an empty PATH no external tool (kind, kubectl, helm, aws, docker,
podman) can run, so every case, including the no-argument case that
resolves to aws, stops in preflight_checks with a "not found" failure
before any mutation. The test asserts the first stdout line and a
non-zero exit.
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "teardown.sh"
PREFIX = ">>> Teardown environment: "

CASES = [
    (
        "no argument, no KROPS_PROFILE",
        {},
        [],
        PREFIX
        + "aws (from the default environment; no environment argument or KROPS_PROFILE given)",
    ),
    (
        "positional local-host",
        {},
        ["local-host"],
        PREFIX + "local-host (from the positional argument)",
    ),
    (
        "KROPS_PROFILE=aws",
        {"KROPS_PROFILE": "aws"},
        [],
        PREFIX + "aws (from KROPS_PROFILE)",
    ),
    (
        "KROPS_PROFILE=aws overrides positional local-host",
        {"KROPS_PROFILE": "aws"},
        ["local-host"],
        PREFIX + "aws (from KROPS_PROFILE; overrides the positional argument 'local-host')",
    ),
    (
        "empty KROPS_PROFILE falls through to positional local-host",
        {"KROPS_PROFILE": ""},
        ["local-host"],
        PREFIX + "local-host (from the positional argument)",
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
            lines = result.stdout.splitlines()
            first = lines[0] if lines else ""
            if first != expected:
                print(
                    f"FAIL [{name}]: first stdout line\n"
                    f"  expected: {expected!r}\n"
                    f"  actual:   {first!r}\n"
                    f"  stderr:   {result.stderr.strip()!r}",
                    file=sys.stderr,
                )
                failed += 1
            elif result.returncode == 0:
                print(
                    f"FAIL [{name}]: expected a non-zero exit with an empty PATH",
                    file=sys.stderr,
                )
                failed += 1
            else:
                print(f"ok   [{name}]")

    if failed:
        print(f"{failed} case(s) failed", file=sys.stderr)
        return 1
    print("teardown.sh announces its environment first")
    return 0


if __name__ == "__main__":
    sys.exit(main())
