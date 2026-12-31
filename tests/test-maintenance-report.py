#!/usr/bin/env python3
"""Offline test for the weekly maintenance check (#990).

Uses fixture source payloads and a fixture repo layout. Checks the four
reporting surfaces (Kubernetes support window, three Renovate dashboard
categories, connectedk8s extension), the known-finding marker, and that a
broken source or a changed format raises instead of reporting nothing.
"""

import datetime
import importlib.util
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools/maintenance_report.py"
WORKFLOW = REPO_ROOT / ".github/workflows/maintenance-report.yml"
spec = importlib.util.spec_from_file_location("maintenance_report", SCRIPT)
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)

TODAY = datetime.date(2026, 12, 31)

EOL = {
    mr.EOL_SOURCES["eks"]: [
        {"cycle": "1.36", "eol": "2027-08-02"},
        {"cycle": "1.34", "eol": "2026-12-02"},
    ],
    mr.EOL_SOURCES["aks"]: [
        {"cycle": "1.36", "eol": "2027-06-30"},
        {"cycle": "1.33", "eol": "2026-07-31"},
    ],
    mr.EOL_SOURCES["gke"]: [
        {"cycle": "1.36", "eol": "2027-08-09"},
    ],
}
EXTENSIONS = {
    "extensions": {
        "connectedk8s": [
            {"filename": "connectedk8s-1.10.11-py2.py3-none-any.whl"},
            {"filename": "connectedk8s-1.11.3-py2.py3-none-any.whl"},
            {"filename": "connectedk8s-1.11.6-py2.py3-none-any.whl"},
        ]
    }
}

DASHBOARD = """This issue lists Renovate updates and detected dependencies. Read the [Dependency Dashboard](https://docs.renovatebot.com/key-concepts/dashboard/) docs to learn more.

## PR Edited (Blocked)

 - [ ] <!-- rebase-branch=renovate/public.ecr.aws-aws-controllers-k8s-iam-chart-1.x -->chore(deps): update iam-chart docker tag to v1.14.0
 - [ ] <!-- rebase-branch=renovate/public.ecr.aws-aws-controllers-k8s-s3-chart-1.x -->chore(deps): update s3-chart docker tag to v1.17.0
 - [ ] <!-- rebase-branch=renovate/reqwest-0.x -->fix(deps): update rust crate reqwest to v0.13.6

---

> [!WARNING]
> Renovate failed to look up the following dependencies: `Failed to look up github-releases package shrinedogg/cluster-api-provider-gcp: no-result`.

## PR Closed (Blocked)

 - [ ] <!-- recreate-branch=renovate/kubernetes-sigs-cluster-api-provider-azure-1.29.x -->[chore(deps): update dependency kubernetes-sigs/cluster-api-provider-azure to v1.29.0](../pull/921)

## Detected Dependencies
"""

CLUSTER_FILES = {
    "mgmt/aws/clusters/eu-north-1/management/cluster.yaml": "kind: AWSManagedControlPlane\nspec:\n  version: \"1.34.6\"\n",
    "mgmt/azure/clusters/swedencentral/management/cluster.yaml": "kind: AzureASOManagedControlPlane\nspec:\n  version: v1.33.4\n",
    "mgmt/gcp/clusters/europe-north1/management/cluster.yaml": "kind: GCPManagedControlPlane\nspec:\n  version: \"1.36.4-gke.1495002\"\n",
}
MISE_AZURE = 'az extension add --name connectedk8s --version 1.11.3 --yes --output none\n'


def make_repo(root: Path, known=None, dashboard=DASHBOARD):
    for rel, text in CLUSTER_FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (root / "mise.azure.toml").write_text(MISE_AZURE)
    (root / ".github").mkdir(parents=True, exist_ok=True)
    if known is not None:
        (root / ".github/maintenance-known.json").write_text(__import__("json").dumps(known))
    body = root / "dashboard.md"
    body.write_text(dashboard)
    return body


def fake_fetch(url):
    if url in EOL:
        return EOL[url]
    if url == mr.EXTENSION_INDEX:
        return EXTENSIONS
    raise AssertionError(f"unexpected fetch {url}")


def expect_source_error(root, body_file, fetch=fake_fetch, label=""):
    try:
        mr.build_report(root, today=TODAY, body_file=body_file, fetch=fetch)
    except mr.SourceError:
        return None
    return f"{label}: expected SourceError"


def main() -> int:
    problems = []

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        body = make_repo(root, known={"eks 1.34": "https://github.com/polarsquad/krops/issues/996",
                                      "aks 1.33": "https://github.com/polarsquad/krops/issues/936"})
        result = mr.build_report(root, today=TODAY, body_file=body, fetch=fake_fetch)
        text = result["report"]
        for needle in ("EKS 1.34", "AKS 1.33", "end of support was 2026-12-02",
                       "renovate/reqwest-0.x", "iam-chart", "s3-chart",
                       "kubernetes-sigs-cluster-api-provider-azure-1.29.x",
                       "shrinedogg/cluster-api-provider-gcp",
                       "connectedk8s: pinned 1.11.3", "latest is 1.11.6"):
            if needle not in text:
                problems.append(f"missing in report: {needle!r}")
        if "GKE 1.36" in text:
            problems.append("GKE 1.36 is outside the 90-day window and must not be reported")
        if "(known: https://github.com/polarsquad/krops/issues/996)" not in text:
            problems.append("known EKS finding is missing its issue link")
        if "(known: https://github.com/polarsquad/krops/issues/936)" not in text:
            problems.append("known AKS finding is missing its issue link")
        if not result["has_new_findings"]:
            problems.append("new findings (blocked updates, extension) must set the finding flag")

    # Only known findings: no new finding, but the report still lists them.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        empty_dashboard = DASHBOARD.split("## PR Edited")[0] + "## Detected Dependencies\n"
        ext_ok = {"extensions": {"connectedk8s": [{"filename": "connectedk8s-1.11.3-py2.py3-none-any.whl"}]}}
        def fetch_only_pinned(url):
            if url == mr.EXTENSION_INDEX:
                return ext_ok
            return fake_fetch(url)
        body = make_repo(root, known={"eks 1.34": "https://github.com/polarsquad/krops/issues/996",
                                      "aks 1.33": "https://github.com/polarsquad/krops/issues/936"},
                         dashboard=empty_dashboard)
        result = mr.build_report(root, today=TODAY, body_file=body, fetch=fetch_only_pinned)
        if result["has_new_findings"]:
            problems.append("known findings alone must not set the finding flag")
        if "EKS 1.34" not in result["report"]:
            problems.append("known findings must still be listed in the report")

    # Source failures and format changes must raise.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        body = make_repo(root)
        for label, fetch in [
            ("bad eol shape", lambda url: {"not": "a list"} if url in EOL else fake_fetch(url)),
            ("missing eol field", lambda url: [{"cycle": "1.34"}] if url in EOL else fake_fetch(url)),
            ("eol http failure", lambda url: (_ for _ in ()).throw(mr.SourceError("http 500")) if url in EOL else fake_fetch(url)),
            ("bad extension index", lambda url: {} if url == mr.EXTENSION_INDEX else fake_fetch(url)),
            ("bad extension entries", lambda url: {"extensions": {"connectedk8s": [{"nope": 1}]}} if url == mr.EXTENSION_INDEX else fake_fetch(url)),
        ]:
            problem = expect_source_error(root, body, fetch, label)
            if problem:
                problems.append(problem)
        bad_dashboard = root / "bad-dashboard.md"
        bad_dashboard.write_text("just some prose, no headings\n")
        problem = expect_source_error(root, bad_dashboard, label="dashboard format change")
        if problem:
            problems.append(problem)
        (root / "mise.azure.toml").write_text("no extension here\n")
        problem = expect_source_error(root, body, label="missing connectedk8s pin")
        if problem:
            problems.append(problem)

    # Workflow wiring: Monday after Renovate, shared reporter, read-only check.
    workflow = yaml.safe_load(WORKFLOW.read_text())
    on = workflow.get("on", workflow.get(True))
    schedule = on.get("schedule") or []
    if schedule != [{"cron": "0 8 * * 1"}]:
        problems.append(f"unexpected schedule: {schedule!r}")
    if "workflow_dispatch" not in on:
        problems.append("workflow must allow workflow_dispatch")
    jobs = workflow.get("jobs", {})
    check = jobs.get("check", {})
    if check.get("permissions") != {"contents": "read", "issues": "read"}:
        problems.append(f"check permissions unexpected: {check.get('permissions')!r}")
    blob = "\n".join(step.get("run", "") for step in check.get("steps", []))
    if "tools/maintenance_report.py" not in blob or "uv run python" not in blob:
        problems.append("check job must run tools/maintenance_report.py under uv")
    report = jobs.get("report-status", {})
    if report.get("permissions") != {"issues": "write", "actions": "read", "checks": "read"}:
        problems.append(f"report-status permissions unexpected: {report.get('permissions')!r}")
    uses = [step.get("uses", "") for step in report.get("steps", [])]
    if "./.github/actions/report-status" not in uses:
        problems.append("report-status must use the shared reporter from #989")

    if problems:
        print("maintenance report check FAILED:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("maintenance report check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
