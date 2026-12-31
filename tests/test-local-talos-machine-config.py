#!/usr/bin/env python3
"""Gate: the local-talos control plane machine config must pass Talos validation (#997).

A new Talos contract can move a setting into another config document, which
turns a working strategic patch into a conflict. This renders the control plane
config offline from the committed TalosControlPlane (contract, Kubernetes
version, strategic patches) with the talosctl pinned in mise.local-talos.toml,
validates it, and checks that the single node stays schedulable (#105).

It checks the config talosctl renders, not the one CABPT renders on the
cluster, and it ignores configPatches (not used today).
"""

import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CLUSTER = REPO_ROOT / "mgmt/local-talos/clusters/management/cluster.yaml"
MISE_TOML = REPO_ROOT / "mise.local-talos.toml"
CONTROL_PLANE_TAINT = "node-role.kubernetes.io/control-plane"


def run_talosctl(version: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["mise", "x", f"talosctl@{version}", "--", "talosctl", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def talosctl(version: str, *args: str) -> None:
    result = run_talosctl(version, *args)
    if result.returncode != 0:
        sys.exit(
            f"local-talos machine config FAILED: talosctl {' '.join(args[:2])} "
            f"exited {result.returncode}\n{result.stdout}{result.stderr}"
        )


def is_schedulable(documents: list[dict]) -> bool:
    for document in documents:
        if document.get("kind") == "KubeNodeConfig":
            return CONTROL_PLANE_TAINT not in (document.get("taints") or {})
    # Contracts before v1.14 have no KubeNodeConfig document.
    return any(
        (document.get("cluster") or {}).get("allowSchedulingOnControlPlanes") is True
        for document in documents
    )


def main() -> int:
    version = tomllib.loads(MISE_TOML.read_text())["tools"]["talosctl"]
    probe = run_talosctl(version, "version", "--client")
    if probe.returncode != 0:
        if os.environ.get("CI"):
            print(f"local-talos machine config FAILED: talosctl {version} must be available in CI\n{probe.stderr}")
            return 1
        print(f"talosctl {version} not available: skipping the local-talos machine config test\n{probe.stderr}")
        return 0

    spec = next(
        document["spec"]
        for document in yaml.safe_load_all(CLUSTER.read_text())
        if document and document["kind"] == "TalosControlPlane"
    )
    controlplane = spec["controlPlaneConfig"]["controlplane"]

    with tempfile.TemporaryDirectory() as tmp:
        patch_args = []
        for index, patch in enumerate(controlplane.get("strategicPatches", [])):
            patch_file = Path(tmp) / f"patch-{index}.yaml"
            patch_file.write_text(patch)
            patch_args += ["--config-patch-control-plane", f"@{patch_file}"]

        rendered = Path(tmp) / "controlplane.yaml"
        talosctl(
            version, "gen", "config", "local-talos-management", "https://192.0.2.1:6443",
            "--talos-version", controlplane["talosVersion"],
            "--kubernetes-version", spec["version"].removeprefix("v"),
            "--output-types", "controlplane",
            "--output", str(rendered),
            *patch_args,
        )
        talosctl(version, "validate", "--mode", "metal", "--config", str(rendered))
        documents = [d for d in yaml.safe_load_all(rendered.read_text()) if d]

    if not is_schedulable(documents):
        print("local-talos machine config FAILED: the single node is not schedulable")
        return 1

    print(f"local-talos machine config OK (contract {controlplane['talosVersion']}, talosctl {version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
