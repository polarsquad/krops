#!/usr/bin/env python3
"""Offline unit test of the cluster-api group's boundaries using Renovate's engine.

Widening the group to include the digest-pinned CAPI images (#354) risked
either under-matching (images stay split from their release-asset PRs, the
bug this widening fixed) or over-matching (an unrelated docker image, or
CAPZ's one-minor-at-a-time override, gets pulled in by accident).
"""

import re
import unittest
from pathlib import Path

from renovate_harness import apply_package_rules


class ClusterApiGroupingTest(unittest.TestCase):
    def test_cluster_api_family_and_its_images_group_together(self):
        cases = [
            # CAPI release/asset lookups (grouped before and after #354)
            ("kubernetes-sigs/cluster-api", "github-release-attachments", True),
            ("kubernetes-sigs/cluster-api", "github-releases", True),
            ("kubernetes-sigs/cluster-api-addon-provider-helm", "github-releases", True),
            ("shrinedogg/cluster-api-provider-gcp", "github-releases", True),
            # digest-pinned images the #315/#354 CAPI providers deploy (grouped by #354)
            ("registry.k8s.io/cluster-api/cluster-api-controller", "docker", True),
            ("registry.k8s.io/cluster-api/kubeadm-bootstrap-controller", "docker", True),
            ("registry.k8s.io/cluster-api/kubeadm-control-plane-controller", "docker", True),
            ("gcr.io/k8s-staging-cluster-api/capd-manager", "docker", True),
            ("ghcr.io/polarsquad/krops-mirror-capd-manager", "docker", True),
            ("registry.k8s.io/cluster-api-helm/cluster-api-helm-controller", "docker", True),
            # must NOT join: CAPZ's one-minor-at-a-time override takes precedence
            ("kubernetes-sigs/cluster-api-provider-azure", "github-releases", False),
            # must NOT join: unrelated images/deps, including a registry.k8s.io
            # image outside the cluster-api/cluster-api-helm namespaces
            ("quay.io/jetstack/cert-manager-controller", "docker", False),
            ("registry.k8s.io/kube-apiserver", "docker", False),
            # must NOT join: sibling provider image namespaces sharing the prefix
            ("registry.k8s.io/cluster-api-azure/cluster-api-azure-controller", "docker", False),
            ("gcr.io/k8s-staging-cluster-api-aws/cluster-api-aws-controller", "docker", False),
            ("ghcr.io/fluxcd/source-controller", "docker", False),
        ]
        dependencies = [
            {
                "depName": name, "packageName": name, "datasource": datasource,
                "packageFile": "airgap/zarf.yaml",
            }
            for name, datasource, _ in cases
        ]
        results = apply_package_rules(dependencies)
        self.assertEqual(len(results), len(cases))
        for case, result in zip(cases, results):
            with self.subTest(dependency=case[:2]):
                self.assertEqual(result["groupName"] == "cluster-api", case[2])

    def test_capd_mirror_pin_tracks_the_provider_version(self):
        repo_root = Path(__file__).resolve().parents[1]
        provider = (
            repo_root / "mgmt/local-host/capi-providers/capd-system/provider.yaml"
        )
        text = provider.read_text(encoding="utf-8")
        versions = re.findall(r'^\s{2}version: "v([^"]+)"', text, re.MULTILINE)
        self.assertEqual(len(versions), 1, "expected exactly one spec.version pin")
        pins = re.findall(
            r'imageUrl: ([^\s"@]+):([^\s"@]+)@sha256:([a-f0-9]{64})',
            text,
        )
        self.assertEqual(len(pins), 1, "expected exactly one imageUrl mirror pin")
        repo, tag, _digest = pins[0]
        self.assertFalse(
            repo.startswith("gcr.io/"),
            f"capd-manager pin points at gcr.io ({repo}); "
            "egress-restricted runners cannot reach it (#842)",
        )
        self.assertEqual(
            tag,
            "v" + versions[0],
            "mirror tag must track spec.version (#842)",
        )


if __name__ == "__main__":
    unittest.main()
