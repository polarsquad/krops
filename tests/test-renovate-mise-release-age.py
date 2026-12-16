#!/usr/bin/env python3
"""Every jdx/mise pin waits out mise self-update's release-age gate (#889).

mise.toml's min_version is a hard floor, and `mise self-update` installs only
releases at least 24 hours old. A mise pin merged sooner locks every
contributor out of the checkout until the release ages, so Renovate must hold
jdx/mise updates for longer than that gate on every surface that pins mise.
The effective value comes from the full rule set, so a later rule that
overrides minimumReleaseAge for jdx/mise also fails this test.
"""

import unittest

from renovate_harness import apply_package_rules

EXPECTED_RELEASE_AGE = "48 hours"

# (manager, depType, packageFile) for each surface that pins the mise CLI.
MISE_PIN_SURFACES = [
    ("custom.regex", None, "mise.toml"),
    ("custom.regex", None, "bootstrap-rs/Dockerfile"),
    ("github-actions", "uses-with", ".github/workflows/validate.yml"),
]


class MiseReleaseAgeTest(unittest.TestCase):
    def test_every_mise_pin_waits_out_the_self_update_gate(self):
        dependencies = []
        for manager, dep_type, package_file in MISE_PIN_SURFACES:
            dependency = {
                "depName": "jdx/mise", "packageName": "jdx/mise",
                "datasource": "github-releases", "manager": manager,
                "packageFile": package_file,
            }
            if dep_type:
                dependency["depType"] = dep_type
            dependencies.append(dependency)
        results = apply_package_rules(dependencies)
        self.assertEqual(len(results), len(MISE_PIN_SURFACES))
        for surface, result in zip(MISE_PIN_SURFACES, results):
            with self.subTest(surface=surface):
                self.assertEqual(result["minimumReleaseAge"], EXPECTED_RELEASE_AGE)

    def test_rule_is_scoped_to_mise(self):
        # Another github-releases tool pinned in the same file keeps the
        # default, so the rule cannot silently widen to every mise.toml pin.
        result = apply_package_rules([
            {"depName": "kubernetes-sigs/kind", "packageName": "kubernetes-sigs/kind",
             "datasource": "github-releases", "manager": "custom.regex",
             "packageFile": "mise.toml"},
        ])[0]
        self.assertIsNone(result["minimumReleaseAge"])


if __name__ == "__main__":
    unittest.main()
