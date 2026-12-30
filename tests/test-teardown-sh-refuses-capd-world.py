#!/usr/bin/env python3
"""teardown.sh's aws path must refuse a CAPD (local-host) world (#879).

local-host uses the same kind cluster and context names as aws, so an aws
teardown after a local-host bootstrap (for example `KROPS_PROFILE=aws` in
`.env` overriding `teardown local-host`) used to suspend Flux on the local
cluster and delete the CAPD clusters. The aws path now lists the CAPI
Clusters with their `spec.infrastructureRef.kind` before any mutation and
exits 1 unless every one of them is AWS (the #941 allow-list); a CAPD
Cluster (`DevCluster`, or the deprecated `DockerCluster`) is one case of
that rule, and `test-teardown-sh-refuses-non-aws-world.py` covers the
others. A failed query refuses too (fail closed). The refusal
disarms the EXIT trap, so `FORCE_KIND_DELETE=1` cannot delete kind on the
way out. The Rust CLI (`krops-bootstrap teardown`) does the same and is
covered by its in-file unit tests.

Each case runs the real `teardown.sh aws` with a fully replaced
environment: HOME is a temporary directory and PATH holds only a stub
directory with `kubectl`, `kind`, `helm`, `xargs` and `aws`. Every stub
logs its argv; `aws` exits 1, so AWS is unavailable. No real cluster or
cloud tool can run. The pass case appends `/usr/bin:/bin` after the stub
directory so the later steps find coreutils; the stubs still shadow every
cluster tool. The pass case also pins the provider-neutral step 3 wait
note (#879 item 4).
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "teardown.sh"

# The kubectl stub answers from environment variables:
#   STUB_API_FAIL=1   `kubectl api-resources` fails
#   STUB_LIST_FAIL=1  `kubectl get clusters.cluster.x-k8s.io` fails
#   STUB_LISTING      the `ns/name kind` lines for the cluster listing
# Everything else (cluster-info, the Kustomization listing, patch, delete)
# exits 0 with empty output. Only shell builtins are used, so the stub runs
# with PATH holding nothing but the stub directory.
KUBECTL_STUB = """#!/bin/sh
echo "$@" >> "$STUB_LOG_DIR/kubectl.log"
case "$1" in
  api-resources)
    [ "${STUB_API_FAIL:-0}" = 1 ] && exit 1
    echo clusters.cluster.x-k8s.io
    echo machines.cluster.x-k8s.io
    exit 0
    ;;
  get)
    case "$*" in
      *clusters.cluster.x-k8s.io*)
        [ "${STUB_LIST_FAIL:-0}" = 1 ] && exit 1
        printf '%s' "${STUB_LISTING:-}"
        exit 0
        ;;
    esac
    exit 0
    ;;
esac
exit 0
"""

LOGGING_STUB = """#!/bin/sh
echo "$@" >> "$STUB_LOG_DIR/{name}.log"
exit {code}
"""

FAIL = (
    "ERROR: cannot list CAPI clusters to check that the controller host is an aws "
    "world; nothing was changed (re-run once 'kubectl get clusters -A' works, or "
    "use AWS_ONLY=1 for the AWS orphan sweep only)"
)


# The step 3 wait note. It must not claim that CAPA is deleting AWS
# resources: the aws path can run against a non-AWS host (#879). Same bytes
# as CLUSTER_DELETE_WAIT_NOTE in bootstrap-rs/src/teardown.rs.
WAIT_NOTE = (
    ">>> (The infrastructure provider deletes each cluster's resources; "
    "on AWS this typically takes 15–25 minutes)"
)


def refusal(found: str) -> str:
    return (
        "ERROR: refusing the aws teardown: the controller host (the current kubectl "
        "context) runs CAPI clusters without AWS infrastructure, so this is not an "
        f"aws world: {found}; nothing was changed. Run the teardown for the "
        "environment that created them instead ('teardown local-host' for DevCluster "
        "or DockerCluster; a KROPS_PROFILE in .env overrides the positional argument)"
    )


DEV_WORLD = "default/local-management DevCluster\ndefault/local-workload DevCluster\n"
DEV_FOUND = "default/local-management (DevCluster), default/local-workload (DevCluster)"

REFUSE_CASES = [
    ("DevCluster world", {"STUB_LISTING": DEV_WORLD}, refusal(DEV_FOUND)),
    (
        "DockerCluster world",
        {"STUB_LISTING": "default/local-management DockerCluster\n"},
        refusal("default/local-management (DockerCluster)"),
    ),
    (
        "mixed world",
        {
            "STUB_LISTING": "default/eu-north-1-management AWSManagedCluster\n"
            "default/local-workload DevCluster\n"
        },
        refusal("default/local-workload (DevCluster)"),
    ),
    (
        "DevCluster world with FORCE_KIND_DELETE=1",
        {"STUB_LISTING": DEV_WORLD, "FORCE_KIND_DELETE": "1"},
        refusal(DEV_FOUND),
    ),
    ("api-resources failure", {"STUB_API_FAIL": "1"}, FAIL),
    ("cluster listing failure", {"STUB_LIST_FAIL": "1"}, FAIL),
]


def install_stubs(stub_dir: Path) -> None:
    stubs = {
        "kubectl": KUBECTL_STUB,
        "kind": LOGGING_STUB.format(name="kind", code=0),
        "helm": LOGGING_STUB.format(name="helm", code=0),
        "xargs": LOGGING_STUB.format(name="xargs", code=0),
        "aws": LOGGING_STUB.format(name="aws", code=1),
    }
    for name, body in stubs.items():
        path = stub_dir / name
        path.write_text(body)
        path.chmod(0o755)


def read_log(log_dir: Path, name: str) -> str:
    path = log_dir / f"{name}.log"
    return path.read_text() if path.exists() else ""


def mutations(kubectl_log: str) -> list[str]:
    return [line for line in kubectl_log.splitlines() if line.split()[:1] in (["patch"], ["delete"])]


def run_case(
    bash: str,
    home: str,
    stub_dir: Path,
    log_dir: Path,
    path: str,
    extra_env: dict,
    args: tuple = ("aws",),
):
    for log in log_dir.glob("*.log"):
        log.unlink()
    env = {
        "PATH": path,
        "HOME": home,
        "KROPS_PROFILE": "",
        "STUB_LOG_DIR": str(log_dir),
        **extra_env,
    }
    return subprocess.run(
        [bash, str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def main() -> int:
    bash = shutil.which("bash")
    if bash is None:
        print("FAIL: bash not found", file=sys.stderr)
        return 1

    failed = 0
    with (
        tempfile.TemporaryDirectory() as stubs,
        tempfile.TemporaryDirectory() as logs,
        tempfile.TemporaryDirectory() as home,
    ):
        stub_dir = Path(stubs)
        log_dir = Path(logs)
        install_stubs(stub_dir)

        for name, extra_env, expected in REFUSE_CASES:
            result = run_case(bash, home, stub_dir, log_dir, str(stub_dir), extra_env)
            error_lines = [
                line for line in result.stderr.splitlines() if line.startswith("ERROR:")
            ]
            kubectl_log = read_log(log_dir, "kubectl")
            problems = []
            if result.returncode != 1:
                problems.append(f"exit code {result.returncode}, expected 1")
            if error_lines != [expected]:
                problems.append(
                    f"ERROR lines\n  expected: {[expected]!r}\n  actual:   {error_lines!r}"
                )
            if mutations(kubectl_log):
                problems.append(f"kubectl mutated: {mutations(kubectl_log)!r}")
            if "Suspending Flux" in result.stdout:
                problems.append("the run reached the Flux suspension step")
            if "Refusing to delete kind" in result.stderr:
                problems.append("the EXIT trap ran (it must be disarmed by the refusal)")
            if "delete" in read_log(log_dir, "kind"):
                problems.append(f"kind was deleted: {read_log(log_dir, 'kind')!r}")
            if read_log(log_dir, "xargs"):
                problems.append(f"xargs ran: {read_log(log_dir, 'xargs')!r}")
            if problems:
                print(f"FAIL [{name}]: " + "; ".join(problems), file=sys.stderr)
                failed += 1
            else:
                print(f"ok   [{name}]")

        # Pass case: an aws world passes the check and the run continues to
        # the Flux suspension. The exit code is not asserted: the later steps
        # run against stubs and fail or time out at once
        # (CLUSTER_DELETE_TIMEOUT=0).
        name = "AWSManagedCluster world passes the check"
        result = run_case(
            bash,
            home,
            stub_dir,
            log_dir,
            f"{stub_dir}:/usr/bin:/bin",
            {
                "STUB_LISTING": "default/eu-north-1-management AWSManagedCluster\n",
                "CLUSTER_DELETE_TIMEOUT": "0",
            },
        )
        problems = []
        if "Suspending Flux Kustomizations" not in result.stdout:
            problems.append(f"stdout has no Flux suspension line: {result.stdout!r}")
        if WAIT_NOTE not in result.stdout.splitlines():
            problems.append(f"stdout has no provider-neutral wait note: {result.stdout!r}")
        if "CAPA tears down AWS resources" in result.stdout:
            problems.append(f"stdout still claims CAPA tears down AWS resources: {result.stdout!r}")
        if "refusing" in result.stderr or "cannot list CAPI clusters to check" in result.stderr:
            problems.append(f"the check refused: {result.stderr!r}")
        if problems:
            print(f"FAIL [{name}]: " + "; ".join(problems), file=sys.stderr)
            failed += 1
        else:
            print(f"ok   [{name}]")

    if failed:
        print(f"{failed} case(s) failed", file=sys.stderr)
        return 1
    print("teardown.sh's aws path refuses a CAPD (local-host) world")
    return 0


if __name__ == "__main__":
    sys.exit(main())
