#!/usr/bin/env python3
"""toolbox-run.sh on macOS mounts the rootful Podman socket
(/run/podman/podman.sock), a path Podman resolves inside the VM. A rootless
connection cannot access it and the run fails late with an opaque "statfs ...: permission
denied". The wrapper must detect a rootless connection on macOS and fail
before pulling or running, naming the fix. Rootful macOS connections and
rootless Linux (where the reported socket is mounted as-is) must proceed."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER = REPO_ROOT / "scripts/toolbox-run.sh"

PODMAN_STUB = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["ENGINE_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "info":
    fmt = sys.argv[-1]
    if "Rootless" in fmt:
        print(os.environ["FAKE_ROOTLESS"])
    elif "RemoteSocket" in fmt:
        print("unix:///run/user/501/podman/podman.sock")
sys.exit(0)
"""

UNAME_STUB = """#!/bin/sh
echo "$FAKE_UNAME"
"""


def run_once(uname, rootless):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        fake_repo = tmp / "repo"
        (fake_repo / "scripts").mkdir(parents=True)
        wrapper = fake_repo / "scripts/toolbox-run.sh"
        shutil.copy(WRAPPER, wrapper)
        os.chmod(wrapper, 0o755)
        bin_dir = tmp / "bin"; bin_dir.mkdir()
        for name, body in (("podman", PODMAN_STUB), ("uname", UNAME_STUB)):
            (bin_dir / name).write_text(body)
            os.chmod(bin_dir / name, 0o755)
        log = tmp / "engine.log"
        env = {k: v for k, v in os.environ.items()
               if k not in ("TOOLBOX_IMAGE", "CONTAINER_ENGINE", "KROPS_PROFILE",
                            "CONTAINER_CONNECTION", "ENGINE_LOG")}
        env.update(
            HOME=str(tmp / "home"),
            PATH=f"{bin_dir}:{env['PATH']}",
            CONTAINER_ENGINE="podman",
            TOOLBOX_IMAGE="krops-toolbox:dev",
            ENGINE_LOG=str(log),
            FAKE_UNAME=uname,
            FAKE_ROOTLESS=rootless,
        )
        result = subprocess.run(
            ["bash", str(wrapper), "bootstrap", "local-host"],
            env=env, cwd=fake_repo, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, check=False,
        )
        invocations = (
            [json.loads(line) for line in log.read_text().splitlines()]
            if log.exists() else []
        )
        return invocations, result.returncode, result.stderr


def runs(invocations):
    return [argv for argv in invocations if argv and argv[0] == "run"]


def test_macos_rootless_fails_early_with_fix() -> None:
    invocations, rc, stderr = run_once("Darwin", "true")
    if rc != 1:
        raise AssertionError(f"rootless podman on macOS must exit 1: rc={rc}")
    if runs(invocations):
        raise AssertionError(f"must not reach podman run: {invocations}")
    for needle in ("rootless", "podman machine set --rootful", "CONTAINER_CONNECTION"):
        if needle not in stderr:
            raise AssertionError(f"error must mention {needle!r}: {stderr!r}")


def test_macos_rootful_proceeds() -> None:
    invocations, rc, stderr = run_once("Darwin", "false")
    if rc != 0 or not runs(invocations):
        raise AssertionError(f"rootful macOS must run: rc={rc} stderr={stderr!r}")
    argv = runs(invocations)[0]
    if "/run/podman/podman.sock:/var/run/docker.sock" not in argv:
        raise AssertionError(f"rootful socket must be mounted: {argv}")


def test_linux_rootless_proceeds() -> None:
    invocations, rc, stderr = run_once("Linux", "true")
    if rc != 0 or not runs(invocations):
        raise AssertionError(f"rootless Linux must run: rc={rc} stderr={stderr!r}")


def main() -> int:
    tests = [
        test_macos_rootless_fails_early_with_fix,
        test_macos_rootful_proceeds,
        test_linux_rootless_proceeds,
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
    print("toolbox-run.sh podman rootless check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
