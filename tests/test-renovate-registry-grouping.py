#!/usr/bin/env python3
"""Offline check that every registry image pin is static, identical, and grouped."""

import re
import unittest

from renovate_harness import REPO_ROOT, SEPARATE_KEYS, apply_package_rules

# `kind-registry:5000` and `krops-registry:5000` are hosts, not image pins. The
# lookbehind rejects a hyphenated host but not a pin after `${VAR:-`.
PIN = re.compile(
    r"(?<![\w./])(?<!\w-)(?:(?:index\.)?docker\.io/)?(?:library/)?registry:(?P<pin>[\w][\w.-]*(?:@sha256:[a-f0-9]{64})?)"
)
STATIC = re.compile(r"\d+\.\d+\.\d+@sha256:[a-f0-9]{64}")


class RegistryGroupingTest(unittest.TestCase):
    def test_only_the_registry_image_joins_the_group(self):
        cases = [
            ("registry", "docker", "github-actions", ".github/workflows/air-gapped.yml", True),
            ("registry", "docker", "custom.regex", "airgap/scripts/stage-and-create-cluster.sh", True),
            ("docker.io/library/registry", "docker", "custom.regex", "airgap/images.txt", True),
            ("library/registry", "docker", "custom.regex", "airgap/images.txt", True),
            ("docker.io/registry", "docker", "custom.regex", "airgap/images.txt", True),
            ("index.docker.io/registry", "docker", "custom.regex", "airgap/images.txt", True),
            ("index.docker.io/library/registry", "docker", "custom.regex", "airgap/images.txt", True),
            ("ghcr.io/library/registry", "docker", "custom.regex", "airgap/images.txt", False),
            ("registry.k8s.io/pause", "docker", "custom.regex", "airgap/images.txt", False),
            ("kindest/haproxy", "docker", "custom.regex", "airgap/images.txt", False),
            ("ghcr.io/home-operations/konflate", "docker", "github-actions", ".github/workflows/konflate.yml", False),
        ]
        results = apply_package_rules([
            {"depName": name, "packageName": name, "datasource": datasource,
             "manager": manager, "depType": "service", "packageFile": package_file}
            for name, datasource, manager, package_file, _ in cases
        ])
        self.assertEqual(len(results), len(cases))
        for case, result in zip(cases, results):
            with self.subTest(dependency=case[:4]):
                self.assertEqual(result["groupName"] == "registry", case[4])
                if case[4]:
                    for key in SEPARATE_KEYS:
                        self.assertFalse(result[key], key)

    def test_pin_matches_only_registry_image_pins(self):
        digest = "a" * 64
        pin = f"3.1.4@sha256:{digest}"
        matched = [
            f"image: registry:{pin}",
            f"image: library/registry:{pin}",
            f"image: docker.io/registry:{pin}",
            f"image: docker.io/library/registry:{pin}",
            f"image: index.docker.io/registry:{pin}",
            f"image: index.docker.io/library/registry:{pin}",
            f"REGISTRY_IMAGE=\"${{REGISTRY_IMAGE:-registry:{pin}}}\"",
        ]
        for line in matched:
            with self.subTest(line=line):
                self.assertEqual([m["pin"] for m in PIN.finditer(line)], [pin])
        for line in [
            "krops-registry:5000",
            "kind-registry:5000/foo",
            "ghcr.io/library/registry:3.1.4",
            "registry.k8s.io/pause:3.10",
        ]:
            with self.subTest(line=line):
                self.assertEqual(list(PIN.finditer(line)), [])

    def test_tracked_pins_are_static_and_identical(self):
        files = [
            *sorted((REPO_ROOT / ".github/workflows").glob("*.yml")),
            *sorted((REPO_ROOT / "airgap/scripts").glob("*.sh")),
            REPO_ROOT / "airgap/images.txt",
        ]
        pins = {
            f"{path.relative_to(REPO_ROOT)}:{number}": match["pin"]
            for path in files
            for number, line in enumerate(path.read_text().splitlines(), 1)
            if not line.lstrip().startswith("#")
            for match in PIN.finditer(line)
        }
        self.assertTrue(
            pins,
            "no registry image pins found in " + ", ".join(str(path.relative_to(REPO_ROOT)) for path in files),
        )
        for where, pin in pins.items():
            with self.subTest(pin=where):
                self.assertRegex(pin, rf"^{STATIC.pattern}$")
        self.assertEqual(len(set(pins.values())), 1, pins)


if __name__ == "__main__":
    unittest.main()
