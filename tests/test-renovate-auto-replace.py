#!/usr/bin/env python3
"""Offline check that every regex manager's update rewrites only the version/digest.

Renovate hands `autoReplaceStringTemplate` the dependency's standard fields
only; custom capture groups (indent, header, urlPrefix, ...) render empty.
Extraction-only tests cannot see that, so this runs Renovate's real
`doAutoReplace` (including its re-extraction check) on every dependency the
regex managers extract from tracked files.

The second half covers the pin-append path: every ref that carries no digest
yet must gain `@<newDigest>` in the right place. Every ref in these files is
already pinned, so the first half never writes through that path.
"""

import subprocess
import sys

from renovate_harness import REPO_ROOT, simulate_auto_replace, simulate_pin_digest


def main() -> int:
    files = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, text=True, capture_output=True, check=True
    ).stdout.split()
    records = simulate_auto_replace(files)
    failures = [r for r in records if not r["ok"]]
    if not records:
        print("no regex-manager dependencies extracted", file=sys.stderr)
        return 1
    if failures:
        print("Renovate autoReplace check failed", file=sys.stderr)
        for r in failures:
            print(f"  - {r['packageFile']}: {r['manager']}: {r['error']}", file=sys.stderr)
            print(f"      {r['replaceString']!r}", file=sys.stderr)
        return 1
    print(f"autoReplace: {len(records)} regex-manager updates rewrite only their version/digest")

    pin_records = simulate_pin_digest(files)
    if not pin_records:
        print("no digest-writing regex-manager dependencies extracted", file=sys.stderr)
        return 1
    pin_failures = [r for r in pin_records if not r["ok"]]
    if pin_failures:
        print("Renovate pinDigest append check failed", file=sys.stderr)
        for r in pin_failures:
            print(f"  - {r['packageFile']}: {r['manager']}: {r['error']}", file=sys.stderr)
            print(f"      {r['replaceString']!r}", file=sys.stderr)
        return 1
    print(f"pinDigest: {len(pin_records)} unpinned refs gain @<newDigest> in place")

    # A template that stops referencing newDigest drops its manager out of the
    # pin-append scope entirely, so require the three air-gap surfaces that own
    # a digest-writing template to be covered here.
    covered = {r["packageFile"] for r in pin_records}
    missing = [f for f in ("airgap/images.txt", "airgap/zarf.yaml") if f not in covered]
    if not any(f.startswith("airgap/scripts/") and f.endswith(".sh") for f in covered):
        missing.append("airgap/scripts/*.sh")
    if missing:
        print(f"pin-append path not covered for: {', '.join(missing)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
