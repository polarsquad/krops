#!/usr/bin/env python3
"""Weekly maintenance check (#990).

Reports three things without any cloud login:
- EKS, AKS and GKE Kubernetes versions pinned under mgmt/*/clusters whose
  end-of-support date from endoflife.date lies within 90 days or is past;
- blocked, closed-blocked and failed updates listed on the Renovate
  dependency dashboard (#187);
- a newer connectedk8s Azure CLI extension than the pin in mise.azure.toml.

A finding listed in .github/maintenance-known.json is reported with its
issue link and does not count as a new finding. Any source that cannot be
read or no longer has the expected shape raises SourceError, so the run
fails instead of reporting nothing.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_ISSUE = 187
DASHBOARD_URL = "https://api.github.com/repos/{repo}/issues/{issue}"
EOL_SOURCES = {
    "eks": "https://endoflife.date/api/amazon-eks.json",
    "aks": "https://endoflife.date/api/azure-kubernetes-service.json",
    "gke": "https://endoflife.date/api/google-kubernetes-engine.json",
}
CLUSTER_KINDS = {
    "eks": ("aws", "AWSManagedControlPlane"),
    "aks": ("azure", "AzureASOManagedControlPlane"),
    "gke": ("gcp", "GCPManagedControlPlane"),
}
EXTENSION_INDEX = "https://aka.ms/azure-cli-extension-index-v1"
WINDOW_DAYS = 90
KNOWN_FILE = ".github/maintenance-known.json"
USER_AGENT = "krops-maintenance-report"


class SourceError(RuntimeError):
    """A source is unreachable or its format changed."""


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return json.loads(response.read().decode())
    except Exception as exc:  # noqa: BLE001 - any read or parse failure is a source failure
        raise SourceError(f"could not read {url}: {exc}") from exc


def fetch_dashboard_body(repo_root, body_file=None, repo=None, token=None):
    if body_file is not None:
        try:
            return Path(body_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise SourceError(f"could not read dashboard body file: {exc}") from exc
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or "polarsquad/krops"
    token = token or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SourceError("GITHUB_TOKEN is not set, so the dependency dashboard cannot be read")
    url = DASHBOARD_URL.format(repo=repo, issue=DASHBOARD_ISSUE)
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            data = json.loads(response.read().decode())
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"could not read {url}: {exc}") from exc
    body = data.get("body") if isinstance(data, dict) else None
    if not isinstance(body, str):
        raise SourceError(f"dependency dashboard #{DASHBOARD_ISSUE} has no body text")
    return body


def parse_cluster_pins(repo_root):
    pins = []
    for provider, (cloud, kind) in CLUSTER_KINDS.items():
        pattern = f"mgmt/{cloud}/clusters/**/cluster.yaml"
        for path in sorted(repo_root.glob(pattern)):
            try:
                documents = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
            except Exception as exc:  # noqa: BLE001
                raise SourceError(f"{path} does not parse as YAML: {exc}") from exc
            for document in documents:
                if isinstance(document, dict) and document.get("kind") == kind:
                    version = (document.get("spec") or {}).get("version")
                    if not isinstance(version, str) or not version.strip():
                        raise SourceError(f"{path}: {kind} has no spec.version")
                    pins.append({
                        "provider": provider,
                        "file": str(path.relative_to(repo_root)),
                        "version": version.strip(),
                    })
    if not pins:
        raise SourceError("no cluster version pins found under mgmt/*/clusters")
    return pins


def pinned_cycle(version):
    match = re.match(r"^v?(\d+)\.(\d+)", version)
    if not match:
        raise SourceError(f"cannot read a Kubernetes cycle from {version!r}")
    return f"{match.group(1)}.{match.group(2)}"


def load_eol_cycles(fetch=fetch_json):
    cycles = {}
    for provider, url in EOL_SOURCES.items():
        data = fetch(url)
        if not isinstance(data, list) or not data:
            raise SourceError(f"endoflife.date {provider}: expected a non-empty list")
        season = {}
        for entry in data:
            if not isinstance(entry, dict) or "cycle" not in entry or "eol" not in entry:
                raise SourceError(f"endoflife.date {provider}: entry has no cycle or eol")
            if not isinstance(entry["cycle"], str):
                raise SourceError(f"endoflife.date {provider}: cycle is not a string")
            season[entry["cycle"]] = entry["eol"]
        cycles[provider] = season
    return cycles


def support_findings(pins, cycles, today):
    grouped = {}
    for pin in pins:
        cycle = pinned_cycle(pin["version"])
        key = (pin["provider"], cycle)
        entry = grouped.setdefault(key, {"versions": set(), "files": []})
        entry["versions"].add(pin["version"])
        entry["files"].append(pin["file"])

    findings = []
    for (provider, cycle), entry in sorted(grouped.items()):
        season = cycles.get(provider) or {}
        if cycle not in season:
            raise SourceError(f"endoflife.date {provider}: cycle {cycle} is missing")
        raw_eol = season[cycle]
        if not isinstance(raw_eol, str):
            raise SourceError(f"endoflife.date {provider}: eol for {cycle} is not a date string")
        try:
            eol = datetime.date.fromisoformat(raw_eol)
        except ValueError as exc:
            raise SourceError(f"endoflife.date {provider}: bad eol date {raw_eol!r}") from exc
        days_left = (eol - today).days
        if days_left > WINDOW_DAYS:
            continue
        when = f"was {eol.isoformat()} ({-days_left} days ago)" if days_left < 0 else f"is {eol.isoformat()} ({days_left} days ahead)"
        findings.append({
            "key": f"{provider} {cycle}",
            "text": (
                f"{provider.upper()} {cycle}: end of support {when}. "
                f"Pinned at {', '.join(sorted(entry['versions']))} in "
                f"{len(entry['files'])} file(s) under mgmt/."
            ),
        })
    return findings


def dashboard_updates(body):
    if "Dependency Dashboard" not in body or "## Detected Dependencies" not in body:
        raise SourceError("dependency dashboard #187 does not look like a Renovate dashboard")
    blocked = [
        {"key": f"blocked:{branch}", "text": f"{branch}: {title.strip()}"}
        for branch, title in re.findall(r"^ - \[ \] <!-- rebase-branch=([^ ]+) -->(.+)$", body, re.M)
    ]
    closed_blocked = [
        {"key": f"closed:{branch}", "text": f"{branch}: {title.strip()}"}
        for branch, title in re.findall(r"^ - \[ \] <!-- recreate-branch=([^ ]+) -->(.+)$", body, re.M)
    ]
    failed = []
    seen = set()
    for line in body.splitlines():
        if "Renovate failed to look up" not in line:
            continue
        text = line.lstrip("> ").strip()
        for package in re.findall(r"package ([^:`]+):", text):
            key = f"failed:{package}"
            if key not in seen:
                seen.add(key)
                failed.append({"key": key, "text": f"{package}: failed lookup"})
    return blocked, closed_blocked, failed


def extension_finding(repo_root, fetch=fetch_json):
    config = (repo_root / "mise.azure.toml").read_text(encoding="utf-8")
    match = re.search(r"az extension add --name connectedk8s --version ([0-9][^\s]*)", config)
    if not match:
        raise SourceError("mise.azure.toml has no connectedk8s --version pin")
    pinned = match.group(1)
    data = fetch(EXTENSION_INDEX)
    if not isinstance(data, dict) or not isinstance(data.get("extensions"), dict):
        raise SourceError("Azure CLI extension index has no extensions map")
    entries = data["extensions"].get("connectedk8s")
    if not isinstance(entries, list) or not entries:
        raise SourceError("Azure CLI extension index has no connectedk8s entries")
    versions = []
    for entry in entries:
        filename = entry.get("filename") if isinstance(entry, dict) else None
        found = re.match(r"^connectedk8s-(\d+\.\d+\.\d+)-", filename or "")
        if not found:
            raise SourceError(f"connectedk8s extension entry has no version: {entry!r}")
        versions.append(found.group(1))
    def version_key(value):
        return tuple(int(part) for part in value.split("."))
    latest = max(versions, key=version_key)
    if version_key(latest) <= version_key(pinned):
        return None
    return {
        "key": "connectedk8s",
        "text": f"connectedk8s: pinned {pinned} in mise.azure.toml, latest is {latest}.",
    }


def load_known(repo_root):
    path = repo_root / KNOWN_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise SourceError(f"could not parse {KNOWN_FILE}: {exc}") from exc
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise SourceError(f"{KNOWN_FILE} must be an object of key to issue link")
    return data


def build_report(repo_root, today=None, body_file=None, fetch=fetch_json, repo=None, token=None):
    repo_root = Path(repo_root)
    today = today or datetime.date.today()
    known = load_known(repo_root)

    pins = parse_cluster_pins(repo_root)
    cycles = load_eol_cycles(fetch)
    support = support_findings(pins, cycles, today)

    body = fetch_dashboard_body(repo_root, body_file=body_file, repo=repo, token=token)
    blocked, closed_blocked, failed = dashboard_updates(body)

    extension = extension_finding(repo_root, fetch)

    all_findings = support + blocked + closed_blocked + failed + ([extension] if extension else [])
    for finding in all_findings:
        finding["known"] = known.get(finding["key"])
    new_findings = [finding for finding in all_findings if not finding["known"]]

    lines = [f"# krops weekly maintenance check ({today.isoformat()})", ""]

    lines += ["## Kubernetes support end dates (90-day window)", ""]
    if support:
        for finding in support:
            suffix = f" (known: {finding['known']})" if finding["known"] else ""
            lines.append(f"- {finding['text']}{suffix}")
    else:
        lines.append("- Nothing within 90 days.")
    lines.append("")

    lines += ["## Renovate dependency dashboard (#187)", ""]
    lines.append(f"- Blocked updates (PR edited): {len(blocked)}")
    for finding in blocked:
        suffix = f" (known: {finding['known']})" if finding["known"] else ""
        lines.append(f"  - {finding['text']}{suffix}")
    lines.append(f"- Blocked updates (closed PR): {len(closed_blocked)}")
    for finding in closed_blocked:
        suffix = f" (known: {finding['known']})" if finding["known"] else ""
        lines.append(f"  - {finding['text']}{suffix}")
    lines.append(f"- Failed lookups: {len(failed)}")
    for finding in failed:
        suffix = f" (known: {finding['known']})" if finding["known"] else ""
        lines.append(f"  - {finding['text']}{suffix}")
    lines.append("")

    lines += ["## Azure CLI extension", ""]
    if extension:
        suffix = f" (known: {extension['known']})" if extension["known"] else ""
        lines.append(f"- {extension['text']}{suffix}")
    else:
        lines.append("- connectedk8s is at the latest version.")
    lines.append("")

    if new_findings:
        lines += [f"New findings: {len(new_findings)}. Find the details above.", ""]
    else:
        lines += ["No new findings.", ""]

    return {
        "report": "\n".join(lines),
        "has_new_findings": bool(new_findings),
        "findings": all_findings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Weekly krops maintenance check (#990)")
    parser.add_argument("--repo-root", default=str(REPO_ROOT))
    parser.add_argument("--dashboard-body-file", default=None)
    parser.add_argument("--github-output", default=None)
    args = parser.parse_args(argv)
    try:
        result = build_report(Path(args.repo_root), body_file=args.dashboard_body_file)
    except SourceError as exc:
        print(f"maintenance check FAILED: {exc}", file=sys.stderr)
        return 1
    print(result["report"])
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"finding={'true' if result['has_new_findings'] else 'false'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
