#!/usr/bin/env python3
"""Behaviour test for the shared scheduled-workflow reporter (#989).

Runs .github/actions/report-status/report.js under node with a fake GitHub
client. Covers each row of the #989 table and the success, failure and
recovery paths: a timed-out job is reported as a failure, a superseded run
stays silent, a repeated failure updates one comment, a search finds the
issue past 100 open issues, a finding opens or updates the issue, and a
success with no finding closes it. Also checks that the three scheduled
workflows use the shared action and grant it actions and checks read.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO_ROOT / ".github/workflows"
ACTION = "./.github/actions/report-status"
REPORT_JS = REPO_ROOT / ".github/actions/report-status/report.js"

DRIVER = r'''
const path = require('path');
const repoRoot = process.argv[2];
const scenario = process.argv[3];
const { report } = require(path.join(repoRoot, '.github/actions/report-status/report.js'));

function paged(items) {
  return async (params) => {
    const per = params.per_page || 30;
    const page = params.page || 1;
    return { data: items.slice((page - 1) * per, page * per) };
  };
}

const scenarios = {
  failure_open: {
    issues: [], comments: {}, jobs: [], annotations: {},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'failure'}}), REPORT_FAILURE_BODY: 'Fail text' },
  },
  failure_repeat_updates_comment: {
    issues: [{number: 5, title: 'T'}],
    comments: {5: [{id: 9, body: '<!-- krops-report-status -->\n\nold'}]},
    jobs: [], annotations: {},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'failure'}}), REPORT_FAILURE_BODY: 'Fail text' },
  },
  finding_reports: {
    issues: [{number: 5, title: 'T'}],
    comments: {5: [{id: 9, body: '<!-- krops-report-status -->\n\nold'}]},
    jobs: [], annotations: {},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'success'}}), REPORT_FINDING: 'true', REPORT_BODY: 'Drift text' },
  },
  recovery_closes: {
    issues: [{number: 5, title: 'T'}],
    comments: {5: [{id: 9, body: '<!-- krops-report-status -->\n\nold'}]},
    jobs: [], annotations: {},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'success'}}), REPORT_RESOLVED: 'Recovered' },
  },
  timeout_reported: {
    issues: [], comments: {},
    jobs: [{conclusion: 'cancelled', check_run_url: 'https://api.github.com/repos/o/r/check-runs/42'}],
    annotations: {42: [{message: 'The job has exceeded the maximum execution time of 30m0s.'}]},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'cancelled'}}), REPORT_FAILURE_BODY: 'Timed out' },
  },
  superseded_silent: {
    issues: [], comments: {},
    jobs: [{conclusion: 'cancelled', check_run_url: 'https://api.github.com/repos/o/r/check-runs/42'}],
    annotations: {42: []},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'cancelled'}}), REPORT_FAILURE_BODY: 'Timed out' },
  },
  over_100_issues: {
    issues: Array.from({length: 100}, (_, i) => ({number: i + 1, title: 'other ' + i})).concat([{number: 7, title: 'T'}]),
    comments: {7: []},
    jobs: [], annotations: {},
    env: { REPORT_NEEDS: JSON.stringify({a: {result: 'failure'}}), REPORT_FAILURE_BODY: 'Fail text' },
  },
};

const state = scenarios[scenario];
const calls = [];
const github = {
  paginate: async (fn, params) => {
    const out = [];
    for (let page = 1; ; page++) {
      const res = await fn({...params, page});
      out.push(...res.data);
      if (res.data.length < (params.per_page || 30)) break;
    }
    return out;
  },
  rest: {
    issues: {
      listForRepo: paged(state.issues),
      listComments: async (params) => paged(state.comments[params.issue_number] || [])(params),
      create: async (args) => { calls.push(['create', args]); return {data: {number: 100}}; },
      createComment: async (args) => { calls.push(['createComment', args]); return {data: {id: 500}}; },
      updateComment: async (args) => { calls.push(['updateComment', args]); return {data: {}}; },
      update: async (args) => { calls.push(['update', args]); return {data: {}}; },
    },
    actions: { listJobsForWorkflowRun: paged(state.jobs) },
    checks: {
      listAnnotations: async (params) => paged(state.annotations[params.check_run_id] || [])(params),
    },
  },
};
const context = {repo: {owner: 'o', repo: 'r'}, runId: 123, serverUrl: 'https://github.com'};
const env = {
  REPORT_TITLE: 'T', REPORT_LABELS: 'bug, area:ci', REPORT_FINDING: 'false',
  REPORT_BODY: '', REPORT_FAILURE_BODY: '', REPORT_RESOLVED: '',
  ...state.env,
};
(async () => {
  const result = await report({github, context, env});
  process.stdout.write(JSON.stringify({result, calls}));
})().catch((err) => { console.error(err); process.exit(1); });
'''


def run_scenario(scenario: str) -> tuple[dict, list]:
    with tempfile.TemporaryDirectory() as tmp:
        driver = Path(tmp) / "driver.cjs"
        driver.write_text(DRIVER)
        out = subprocess.run(
            ["node", str(driver), str(REPO_ROOT), scenario],
            capture_output=True, text=True, check=True, timeout=60,
        )
    data = json.loads(out.stdout)
    return data["result"], data["calls"]


def fail(problems: list[str], message: str) -> None:
    problems.append(message)


def main() -> int:
    problems: list[str] = []

    result, calls = run_scenario("failure_open")
    creates = [c for c in calls if c[0] == "create"]
    if result.get("action") != "created" or len(creates) != 1:
        fail(problems, f"failure must open the issue, got {result} {calls}")
    else:
        args = creates[0][1]
        if args["title"] != "T" or args["labels"] != ["bug", "area:ci"] or "Fail text" not in args["body"]:
            fail(problems, f"created issue has wrong title, labels or body: {args}")

    result, calls = run_scenario("failure_repeat_updates_comment")
    if result.get("action") != "updated" or [c[0] for c in calls] != ["updateComment"]:
        fail(problems, f"repeated failure must update one comment, got {result} {[c[0] for c in calls]}")
    elif "Fail text" not in calls[0][1]["body"] or calls[0][1]["comment_id"] != 9:
        fail(problems, f"repeated failure updated the wrong comment: {calls[0][1]}")

    result, calls = run_scenario("finding_reports")
    if result.get("action") != "updated" or [c[0] for c in calls] != ["updateComment"]:
        fail(problems, f"finding must report without closing, got {result} {[c[0] for c in calls]}")
    elif "Drift text" not in calls[0][1]["body"]:
        fail(problems, f"finding body missing: {calls[0][1]}")

    result, calls = run_scenario("recovery_closes")
    names = [c[0] for c in calls]
    if result.get("action") != "closed:updated" or names != ["updateComment", "update"]:
        fail(problems, f"recovery must comment and close, got {result} {names}")
    else:
        if "Recovered" not in calls[0][1]["body"]:
            fail(problems, f"recovery comment body missing: {calls[0][1]}")
        if calls[1][1].get("state") != "closed":
            fail(problems, f"recovery did not close the issue: {calls[1][1]}")

    result, calls = run_scenario("timeout_reported")
    if result.get("action") != "created" or [c[0] for c in calls] != ["create"]:
        fail(problems, f"a timed-out job must be reported as a failure, got {result} {[c[0] for c in calls]}")

    result, calls = run_scenario("superseded_silent")
    if result.get("action") != "silent" or calls:
        fail(problems, f"a superseded run must stay silent, got {result} {calls}")

    result, calls = run_scenario("over_100_issues")
    if result.get("action") != "commented" or [c[0] for c in calls] != ["createComment"]:
        fail(problems, f"search past 100 open issues must find the issue, got {result} {[c[0] for c in calls]}")
    elif calls[0][1]["issue_number"] != 7:
        fail(problems, f"search past 100 open issues picked the wrong issue: {calls[0][1]}")

    shared = {"issues": "write", "actions": "read", "checks": "read"}
    for name in ("air-gapped.yml", "aws-orphan-report.yml", "toolbox-mise-drift.yml"):
        jobs = yaml.safe_load((WORKFLOWS / name).read_text()).get("jobs", {})
        job = jobs.get("report-status", {})
        uses = [s.get("uses", "") for s in job.get("steps", [])]
        if ACTION not in uses:
            fail(problems, f"{name}: report-status must use {ACTION}")
        if job.get("permissions") != shared:
            fail(problems, f"{name}: report-status permissions must be {shared}, got {job.get('permissions')!r}")

    if problems:
        print("shared report-status check FAILED:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("shared report-status check OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
