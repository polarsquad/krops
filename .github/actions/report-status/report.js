'use strict';

// Shared scheduled-workflow reporter (#989).
//
// One tracking issue per title. A failure or a finding opens the issue, or
// updates one marker comment when it already exists, so a daily failure does
// not add a comment every day. All jobs successful and no finding closes the
// issue. A cancelled job counts as a failure only when its check-run carries
// the maximum-execution-time annotation; a superseded run stays silent.

const MARKER = '<!-- krops-report-status -->';

async function findOpenIssue(github, owner, repo, title) {
  const issues = await github.paginate(github.rest.issues.listForRepo, {
    owner,
    repo,
    state: 'open',
    per_page: 100,
  });
  return issues.find((issue) => !issue.pull_request && issue.title === title);
}

async function findTrackingComment(github, owner, repo, issueNumber) {
  const comments = await github.paginate(github.rest.issues.listComments, {
    owner,
    repo,
    issue_number: issueNumber,
    per_page: 100,
  });
  return comments.find((comment) => (comment.body || '').includes(MARKER));
}

async function hasTimedOutJob(github, owner, repo, runId) {
  const jobs = await github.paginate(github.rest.actions.listJobsForWorkflowRun, {
    owner,
    repo,
    run_id: runId,
    per_page: 100,
  });
  for (const job of jobs) {
    if (job.conclusion !== 'cancelled') {
      continue;
    }
    const id = Number(String(job.check_run_url || '').split('/').pop());
    if (!Number.isFinite(id) || id <= 0) {
      continue;
    }
    const annotations = await github.paginate(github.rest.checks.listAnnotations, {
      owner,
      repo,
      check_run_id: id,
      per_page: 100,
    });
    const timedOut = annotations.some((annotation) =>
      /has exceeded the maximum execution time/i.test(annotation.message || '')
    );
    if (timedOut) {
      return true;
    }
  }
  return false;
}

async function postTrackingText(github, owner, repo, issue, text) {
  const body = `${MARKER}\n\n${text}`;
  const comment = await findTrackingComment(github, owner, repo, issue.number);
  if (comment) {
    await github.rest.issues.updateComment({
      owner,
      repo,
      comment_id: comment.id,
      body,
    });
    return 'updated';
  }
  await github.rest.issues.createComment({
    owner,
    repo,
    issue_number: issue.number,
    body,
  });
  return 'commented';
}

async function report({ github, context, env }) {
  const title = env.REPORT_TITLE;
  const labels = (env.REPORT_LABELS || '')
    .split(',')
    .map((label) => label.trim())
    .filter(Boolean);
  const finding = env.REPORT_FINDING === 'true';
  const { owner, repo } = context.repo;
  const runUrl = `${context.serverUrl}/${owner}/${repo}/actions/runs/${context.runId}`;
  const resolved = env.REPORT_RESOLVED || `Resolved in [workflow run](${runUrl}).`;

  const needs = JSON.parse(env.REPORT_NEEDS || '{}');
  const results = Object.values(needs).map((entry) => entry.result);
  const allSuccessful = results.length > 0 && results.every((result) => result === 'success');

  let failed = results.includes('failure');
  if (!failed && results.includes('cancelled')) {
    failed = await hasTimedOutJob(github, owner, repo, context.runId);
  }
  const reportNow = failed || (allSuccessful && finding);
  if (!reportNow && !allSuccessful) {
    return { action: 'silent' };
  }

  const text = failed
    ? (env.REPORT_FAILURE_BODY || `The check failed in [workflow run](${runUrl}).`)
    : (env.REPORT_BODY || `The check found something to report in [workflow run](${runUrl}).`);

  const issue = await findOpenIssue(github, owner, repo, title);
  if (reportNow) {
    if (!issue) {
      const { data: created } = await github.rest.issues.create({
        owner,
        repo,
        title,
        labels,
        body: `${MARKER}\n\n${text}`,
      });
      return { action: 'created', issue: created && created.number };
    }
    const action = await postTrackingText(github, owner, repo, issue, text);
    return { action, issue: issue.number };
  }

  if (!issue) {
    return { action: 'silent' };
  }
  const action = await postTrackingText(github, owner, repo, issue, resolved);
  await github.rest.issues.update({
    owner,
    repo,
    issue_number: issue.number,
    state: 'closed',
    state_reason: 'completed',
  });
  return { action: `closed:${action}`, issue: issue.number };
}

module.exports = { report, MARKER };
