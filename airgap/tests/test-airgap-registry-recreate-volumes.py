#!/usr/bin/env python3
"""Offline staging must remove the old registry's anonymous volume (#876).

stage-and-create-cluster.sh removes a stopped `krops-registry` before it
starts a new one. The registry image declares `VOLUME /var/lib/registry`, so
the removal must pass `-v` or each recreation leaks a volume.

The real script runs with PATH holding only stubs for docker, kind and
kubectl plus links to the coreutils it needs, so no real engine or cluster is
reachable. The docker stub fails `run`, which ends the script right after the
removal.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "airgap/scripts/stage-and-create-cluster.sh"

DOCKER_STUB = """#!/bin/sh
echo "$@" >> "$STUB_LOG"
[ "$1" = run ] && exit 1
exit 0
"""
# The cluster already exists, so the script does not create one.
KIND_STUB = "#!/bin/sh\necho mgmt\n"
KUBECTL_STUB = "#!/bin/sh\nexit 0\n"


def main() -> int:
    bash = shutil.which("bash")
    if bash is None:
        print("FAIL: bash not found", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        stub_dir = root / "bin"
        stub_dir.mkdir()
        for name, body in {
            "docker": DOCKER_STUB,
            "kind": KIND_STUB,
            "kubectl": KUBECTL_STUB,
        }.items():
            path = stub_dir / name
            path.write_text(body)
            path.chmod(0o755)
        for tool in ("dirname", "basename", "grep"):
            os.symlink(shutil.which(tool), stub_dir / tool)
        log = root / "docker.log"
        sock_path = root / "docker.sock"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(sock_path))
            result = subprocess.run(
                [bash, str(SCRIPT)],
                cwd=REPO_ROOT,
                env={
                    "PATH": str(stub_dir),
                    "HOME": tmp,
                    "DOCKER_SOCKET_PATH": str(sock_path),
                    "STUB_LOG": str(log),
                },
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        calls = log.read_text().splitlines() if log.exists() else []

    if not any(call.startswith("run ") for call in calls):
        print(
            f"FAIL: the script never reached registry creation: {calls!r}\n{result.stderr}",
            file=sys.stderr,
        )
        return 1
    removals = [call for call in calls if call.startswith("rm ")]
    if removals != ["rm -f -v krops-registry"]:
        print(
            "FAIL: the registry removal must pass -v\n"
            f"  expected: ['rm -f -v krops-registry']\n  actual:   {removals!r}",
            file=sys.stderr,
        )
        return 1
    print("offline staging removes the old registry with its anonymous volume")
    return 0


if __name__ == "__main__":
    sys.exit(main())
