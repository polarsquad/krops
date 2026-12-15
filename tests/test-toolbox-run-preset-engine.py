#!/usr/bin/env python3
"""A preset CONTAINER_ENGINE skips engine detection. When that engine is
unreachable or missing from PATH, toolbox-run.sh must fail with exit 1 and
an error naming the engine, including the engine's own error, instead of
exiting silently from the socket lookup under set -e (#856). A reachable
preset engine must still reach `run`."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER = REPO_ROOT / "scripts/toolbox-run.sh"
BASH = shutil.which("bash")

# Fake engine: `info` fails with FAKE_INFO_ERR on stderr when it is set;
# every call is logged so the test can see whether `run` was reached.
ENGINE_STUB = """#!/bin/sh
echo "$1" >> "$ENGINE_LOG"
if [ "$1" = info ] && [ -n "$FAKE_INFO_ERR" ]; then
  echo "$FAKE_INFO_ERR" >&2
  exit 125
fi
exit 0
"""

# Tools the wrapper needs before the engine check, so PATH can exclude any
# real docker or podman on the host.
HOST_TOOLS = ("dirname", "mkdir", "uname", "sed", "grep", "cat", "git")


def run_once(engine, install_engine=True, info_err=""):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fake_repo = tmp / "repo"
        (fake_repo / "scripts").mkdir(parents=True)
        wrapper = fake_repo / "scripts/toolbox-run.sh"
        shutil.copy(WRAPPER, wrapper)
        os.chmod(wrapper, 0o755)
        bin_dir = tmp / "bin"; bin_dir.mkdir()
        for tool in HOST_TOOLS:
            found = shutil.which(tool)
            if found:
                (bin_dir / tool).symlink_to(found)
        if install_engine:
            (bin_dir / engine).write_text(ENGINE_STUB)
            os.chmod(bin_dir / engine, 0o755)
        log = tmp / "engine.log"
        env = {k: v for k, v in os.environ.items()
               if k not in ("TOOLBOX_IMAGE", "KROPS_PROFILE",
                            "CONTAINER_CONNECTION", "FAKE_INFO_ERR")}
        env.update(
            HOME=str(tmp / "home"),
            PATH=str(bin_dir),
            CONTAINER_ENGINE=engine,
            TOOLBOX_IMAGE="krops-toolbox:dev",
            ENGINE_LOG=str(log),
            FAKE_INFO_ERR=info_err,
        )
        result = subprocess.run(
            [BASH, str(wrapper), "bootstrap", "local-host"],
            env=env, cwd=fake_repo, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, check=False,
        )
        calls = log.read_text().splitlines() if log.exists() else []
        return calls, result.returncode, result.stderr


def check_fails(engine, calls, rc, stderr, needles):
    if rc != 1:
        raise AssertionError(f"{engine}: must exit 1: rc={rc} stderr={stderr!r}")
    if "run" in calls:
        raise AssertionError(f"{engine}: must not reach run: {calls}")
    for needle in (f"CONTAINER_ENGINE={engine}", *needles):
        if needle not in stderr:
            raise AssertionError(f"{engine}: error must mention {needle!r}: {stderr!r}")


def test_unreachable_engine_reports_its_error() -> None:
    for engine in ("podman", "docker"):
        err = f"Cannot connect to {engine}: connection refused"
        calls, rc, stderr = run_once(engine, info_err=err)
        check_fails(engine, calls, rc, stderr, (err,))


def test_missing_engine_reports_path() -> None:
    for engine in ("podman", "docker"):
        calls, rc, stderr = run_once(engine, install_engine=False)
        check_fails(engine, calls, rc, stderr, ("not in PATH",))


def test_reachable_engine_proceeds() -> None:
    for engine in ("podman", "docker"):
        calls, rc, stderr = run_once(engine)
        if rc != 0 or "run" not in calls:
            raise AssertionError(f"{engine}: must reach run: rc={rc} calls={calls} stderr={stderr!r}")


def test_unsupported_engine_rejected() -> None:
    calls, rc, stderr = run_once("nerdctl")
    if rc != 1 or "Unsupported CONTAINER_ENGINE 'nerdctl'" not in stderr:
        raise AssertionError(f"unsupported engine must be rejected: rc={rc} stderr={stderr!r}")
    if calls:
        raise AssertionError(f"unsupported engine must not be called: {calls}")


def main() -> int:
    tests = [
        test_unreachable_engine_reports_its_error,
        test_missing_engine_reports_path,
        test_reachable_engine_proceeds,
        test_unsupported_engine_rejected,
    ]
    failed = 0
    for test in tests:
        try:
            test()
            print(f"ok - {test.__name__}")
        except AssertionError as exc:
            print(f"FAILED: {test.__name__}: {exc}", file=sys.stderr)
            failed += 1
    if failed:
        return 1
    print("toolbox-run.sh preset engine check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
