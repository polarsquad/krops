#!/usr/bin/env python3
"""teardown.sh's aws path must refuse a world that is not aws (#941).

local-talos, Azure and GCP use the same kind cluster and kubeconfig names as
aws. The CAPD check from #879 only refused DevCluster/DockerCluster, so the
aws path suspended Flux and deleted these worlds' Clusters. The check is now
an allow-list: the run refuses before any mutation unless every CAPI
Cluster's `spec.infrastructureRef.kind` is `AWSManagedCluster` or
`AWSCluster`. A mixed host and a Cluster with no infrastructure kind yet
refuse too. `FORCE_KIND_DELETE=1` does not bypass the refusal, and a
`KROPS_PROFILE=aws` override of the positional argument hits the same check.

Reuses the stubs, `run_case` and the expected refusal text from
test-teardown-sh-refuses-capd-world.py: PATH holds only the stub directory
for the refusal cases, so no real cluster or cloud tool can run.
"""
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    "capd", HERE / "test-teardown-sh-refuses-capd-world.py"
)
capd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(capd)

TALOS = "default/local-talos-management TinkerbellCluster\n"
TALOS_FOUND = "default/local-talos-management (TinkerbellCluster)"

# (name, extra env, positional args, expected ERROR line, expected stdout text)
REFUSE_CASES = [
    ("local-talos", {"STUB_LISTING": TALOS}, ("aws",), capd.refusal(TALOS_FOUND), None),
    (
        "azure",
        {"STUB_LISTING": "default/swedencentral-management AzureASOManagedCluster\n"},
        ("aws",),
        capd.refusal("default/swedencentral-management (AzureASOManagedCluster)"),
        None,
    ),
    (
        "gcp",
        {"STUB_LISTING": "default/europe-north1-management GCPManagedCluster\n"},
        ("aws",),
        capd.refusal("default/europe-north1-management (GCPManagedCluster)"),
        None,
    ),
    (
        "mixed aws+gcp",
        {
            "STUB_LISTING": "default/eu-north-1-management AWSManagedCluster\n"
            "default/europe-north1-management GCPManagedCluster\n"
        },
        ("aws",),
        capd.refusal("default/europe-north1-management (GCPManagedCluster)"),
        None,
    ),
    (
        "unreconciled (empty kind)",
        {"STUB_LISTING": "default/pending \n"},
        ("aws",),
        capd.refusal("default/pending (no infrastructure kind)"),
        None,
    ),
    (
        "local-talos with FORCE_KIND_DELETE=1",
        {"STUB_LISTING": TALOS, "FORCE_KIND_DELETE": "1"},
        ("aws",),
        capd.refusal(TALOS_FOUND),
        None,
    ),
    (
        "KROPS_PROFILE=aws overriding 'local-host'",
        {"STUB_LISTING": TALOS, "KROPS_PROFILE": "aws"},
        ("local-host",),
        capd.refusal(TALOS_FOUND),
        "from KROPS_PROFILE; overrides the positional argument 'local-host'",
    ),
]

AWS_WORLD = (
    "default/eu-north-1-management AWSManagedCluster\n"
    "default/eu-north-1-staging AWSManagedCluster\n"
    "default/eu-west-1-staging AWSManagedCluster\n"
    "default/self-managed AWSCluster\n"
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
        stub_dir, log_dir = Path(stubs), Path(logs)
        capd.install_stubs(stub_dir)
        for name, extra_env, args, expected, stdout_text in REFUSE_CASES:
            result = capd.run_case(
                bash,
                home,
                stub_dir,
                log_dir,
                str(stub_dir),
                {**extra_env, "CLUSTER_DELETE_TIMEOUT": "0"},
                args,
            )
            error_lines = [
                line for line in result.stderr.splitlines() if line.startswith("ERROR:")
            ]
            muts = capd.mutations(capd.read_log(log_dir, "kubectl"))
            problems = []
            if result.returncode != 1:
                problems.append(f"exit code {result.returncode}, expected 1")
            if error_lines != [expected]:
                problems.append(
                    f"ERROR lines\n  expected: {[expected]!r}\n  actual:   {error_lines!r}"
                )
            if "Suspending Flux" in result.stdout:
                problems.append("the run reached the Flux suspension step")
            if muts:
                problems.append(f"kubectl mutated: {muts!r}")
            if "Refusing to delete kind" in result.stderr:
                problems.append("the EXIT trap ran (it must be disarmed by the refusal)")
            if "delete" in capd.read_log(log_dir, "kind"):
                problems.append(f"kind was deleted: {capd.read_log(log_dir, 'kind')!r}")
            if capd.read_log(log_dir, "xargs"):
                problems.append(f"xargs ran: {capd.read_log(log_dir, 'xargs')!r}")
            if stdout_text is not None and stdout_text not in result.stdout:
                problems.append(f"stdout lacks {stdout_text!r}: {result.stdout!r}")
            if problems:
                print(f"FAIL [{name}]: " + "; ".join(problems), file=sys.stderr)
                failed += 1
            else:
                print(f"ok   [{name}]")

        # Pass cases: an aws world (AWSManagedCluster and AWSCluster) and an
        # empty listing (no Clusters; the here-string yields one empty line)
        # pass the check and the run continues to the Flux suspension. The
        # exit code is not asserted, as in the CAPD test's pass case.
        for name, listing in [
            ("AWSManagedCluster + AWSCluster world passes the check", AWS_WORLD),
            ("empty cluster listing passes the check", ""),
        ]:
            result = capd.run_case(
                bash,
                home,
                stub_dir,
                log_dir,
                f"{stub_dir}:/usr/bin:/bin",
                {"STUB_LISTING": listing, "CLUSTER_DELETE_TIMEOUT": "0"},
            )
            problems = []
            if "Suspending Flux Kustomizations" not in result.stdout:
                problems.append(f"stdout has no Flux suspension line: {result.stdout!r}")
            if (
                "refusing" in result.stderr
                or "cannot list CAPI clusters to check" in result.stderr
            ):
                problems.append(f"the check refused: {result.stderr!r}")
            if problems:
                print(f"FAIL [{name}]: " + "; ".join(problems), file=sys.stderr)
                failed += 1
            else:
                print(f"ok   [{name}]")
    if failed:
        print(f"{failed} case(s) failed", file=sys.stderr)
        return 1
    print("teardown.sh's aws path refuses a world that is not aws")
    return 0


if __name__ == "__main__":
    sys.exit(main())
