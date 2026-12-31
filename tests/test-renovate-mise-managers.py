#!/usr/bin/env python3
"""The native mise manager covers the mise pins, once each (#977).

Runs the real Renovate config with the native mise manager and the remaining
custom regex managers over the mise files, offline fixture. Every tool that
was tracked before #977 must still be extracted, from exactly one manager and
with the same upstream package. The gcloud pin (native manager skips it) and
the min_version self-pin (native manager does not see it) stay on their custom
managers. Also checks the group rules: kubectl joins kubernetes-version, flux2
joins flux through its github-tags datasource, and node keeps the 24.x cap.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from renovate_harness import apply_package_rules, run_renovate

FILES = [
    "mise.toml",
    "mise.aws.toml",
    "mise.azure.toml",
    "mise.gcp.toml",
    "mise.local-talos.toml",
]

# (depName, packageName, datasource) for each tracked pin that resolves.
EXPECTED = {
    "mise.toml": {
        ("go", "golang/go", "github-tags"),
        ("kubectl", "kubernetes/kubernetes", "github-tags"),
        ("python", "python/cpython", "github-tags"),
        ("kind", "kubernetes-sigs/kind", "github-releases"),
        ("helm", "helm/helm", "github-releases"),
        ("clusterctl", "kubernetes-sigs/cluster-api", "github-releases"),
        ("flux2", "fluxcd/flux2", "github-tags"),
        ("sops", "getsops/sops", "github-releases"),
        ("age", "FiloSottile/age", "github-tags"),
        ("jq", "jqlang/jq", "github-releases"),
        ("uv", "astral-sh/uv", "github-releases"),
        ("node", "node", "node-version"),
        ("npm:markdownlint-cli2", "markdownlint-cli2", "npm"),
        ("github:zarf-dev/zarf", "zarf-dev/zarf", "github-releases"),
        # min_version self-pin: custom manager, jdx/mise.
        ("jdx/mise", "jdx/mise", "github-releases"),
    },
    "mise.aws.toml": {
        ("aws-cli", "aws/aws-cli", "github-tags"),
        ("clusterawsadm", "kubernetes-sigs/cluster-api-provider-aws", "github-releases"),
    },
    "mise.azure.toml": {
        ("pipx:azure-cli", "azure-cli", "pypi"),
    },
    "mise.gcp.toml": {
        # The native manager emits gcloud with no datasource, so the custom
        # manager resolves it through the google-cloud-cli docker image.
        ("gcr.io/google.com/cloudsdktool/google-cloud-cli",
         "gcr.io/google.com/cloudsdktool/google-cloud-cli", "docker"),
    },
    "mise.local-talos.toml": {
        ("talosctl", "siderolabs/talos", "github-tags"),
    },
}


def main() -> int:
    result = run_renovate(FILES, managers="mise,custom.regex")
    problems = []
    if result.returncode != 0:
        problems.append(f"renovate exited {result.returncode}")

    for package_file, expected in EXPECTED.items():
        deps = result.deps_by_file.get(package_file, [])
        resolved = [
            (d.get("depName"), d.get("packageName"), d.get("datasource"))
            for d in deps
            if d.get("datasource")
        ]
        if len(resolved) != len(set(resolved)):
            problems.append(f"{package_file}: a pin is extracted twice: {resolved}")
        missing = expected - set(resolved)
        extra = set(resolved) - expected
        if missing:
            problems.append(f"{package_file}: missing pins {sorted(missing)}")
        if extra:
            problems.append(f"{package_file}: unexpected pins {sorted(extra)}")
        null_datasource = [d.get("depName") for d in deps if not d.get("datasource")]
        allowed_null = {"gcloud"} if package_file == "mise.gcp.toml" else set()
        if set(null_datasource) - allowed_null:
            problems.append(f"{package_file}: unresolved pins {sorted(null_datasource)}")

    rules = apply_package_rules([
        {"depName": "kubectl", "packageName": "kubernetes/kubernetes",
         "datasource": "github-tags", "manager": "mise", "packageFile": "mise.toml"},
        {"depName": "flux2", "packageName": "fluxcd/flux2",
         "datasource": "github-tags", "manager": "mise", "packageFile": "mise.toml"},
        {"depName": "node", "packageName": "node",
         "datasource": "node-version", "manager": "mise", "packageFile": "mise.toml"},
    ])
    if rules[0]["groupName"] != "kubernetes-version":
        problems.append(f"kubectl groupName is {rules[0]['groupName']!r}, want kubernetes-version")
    if rules[1]["groupName"] != "flux":
        problems.append(f"flux2 groupName is {rules[1]['groupName']!r}, want flux")
    if rules[2]["allowedVersions"] != "<25":
        problems.append(f"node allowedVersions is {rules[2]['allowedVersions']!r}, want <25")

    if problems:
        print("mise manager check FAILED:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        result.print_diagnostics()
        return 1
    print("mise manager check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
