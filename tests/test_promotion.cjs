'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const verify = require('../scripts/check-promotion.cjs');

const sha = '1'.repeat(40), other = '2'.repeat(40), tree = '3'.repeat(40), differentTree = '4'.repeat(40);
const repository = 'owner/infra';

function fixture({ target = 'main', head = 'test', mode = 'pull-request', runs, sourceRepo = repository } = {}) {
  const calls = [];
  const context = { repo: { owner: 'owner', repo: 'infra' }, sha: other,
    ref: `refs/heads/${target}`, payload: { pull_request: {
      base: { ref: target }, head: { ref: head, sha, repo: { full_name: sourceRepo } },
    } } };
  const run = { id: 100, head_sha: sha, head_branch: head, event: 'push',
    status: 'completed', conclusion: 'success', head_repository: { full_name: repository },
    head_commit: { tree_id: tree }, html_url: 'https://github.com/owner/infra/actions/runs/100' };
  const github = { rest: {
    actions: { listWorkflowRuns: async (args) => {
      calls.push(args);
      return { data: { workflow_runs: runs || [run] } };
    } },
    repos: { getCommit: async () => ({ data: { commit: { tree: { sha: tree } } } }) },
  } };
  const summary = { addHeading() { return this; }, addRaw() { return this; }, async write() {} };
  const core = { info() {}, setOutput() {}, summary };
  return { args: { github, context, core, mode }, calls, run };
}

test('feature → dev requires no earlier environment', async () => {
  const f = fixture({ target: 'dev', head: 'feature/change' });
  await verify(f.args);
  assert.equal(f.calls.length, 0);
});

test('feature → test is independent of the dev deployment history', async () => {
  const f = fixture({ target: 'test', head: 'feature/test/change' });
  f.args.github.rest.actions.listWorkflowRuns = async () => { throw new Error('Dev evidence must not be requested'); };
  await verify(f.args);
  assert.equal(f.calls.length, 0);
});

test('dev → test remains available for an explicit initial configuration sync', async () => {
  const f = fixture({ target: 'test', head: 'dev' });
  await verify(f.args);
  assert.equal(f.calls.length, 0);
});

test('test → main checks the test workflow', async () => {
  const f = fixture({ target: 'main', head: 'test' });
  await verify(f.args);
  assert.equal(f.calls[0].workflow_id, 'deploy-test.yml');
  assert.equal(f.calls[0].branch, 'test');
});

for (const [target, head] of [['main', 'dev'], ['test', 'main'], ['main', 'feature/test/change'], ['dev', 'test']]) {
  test(`blocked promotion path: ${head} → ${target}`, async () => {
    await assert.rejects(verify(fixture({ target, head }).args));
  });
}

test('fork branch named test cannot promote to production', async () => {
  await assert.rejects(verify(fixture({ sourceRepo: 'someone/infra' }).args), /test → main/);
});

test('test PRs must come from this repository', async () => {
  await assert.rejects(verify(fixture({ target: 'test', head: 'feature/test/change', sourceRepo: 'someone/infra' }).args), /Test PRs/);
});

test('a successful older commit does not approve a changed PR', async () => {
  const f = fixture();
  f.run.head_sha = other;
  await assert.rejects(verify(f.args), /No matching/);
});

for (const [status, conclusion] of [['completed', 'failure'], ['in_progress', null], ['queued', null], ['completed', 'cancelled']]) {
  test(`newest matching ${status}/${conclusion} blocks an older success`, async () => {
    const f = fixture();
    const newest = { ...f.run, id: 101, status, conclusion };
    f.args.github.rest.actions.listWorkflowRuns = async () => ({ data: { workflow_runs: [f.run, newest] } });
    await assert.rejects(verify(f.args), /newest matching/);
  });
}

test('foreign-repository workflow evidence is rejected', async () => {
  const f = fixture();
  f.run.head_repository.full_name = 'someone/infra';
  await assert.rejects(verify(f.args), /No matching/);
});

test('pull-request validation is not evidence of a deployment', async () => {
  const f = fixture();
  f.run.event = 'pull_request';
  await assert.rejects(verify(f.args), /No matching/);
});

test('missing workflow or denied API access fails closed', async () => {
  const f = fixture();
  f.args.github.rest.actions.listWorkflowRuns = async () => { throw new Error('Not Found'); };
  await assert.rejects(verify(f.args), /Cannot verify/);
});

test('production deployment accepts identical files with a different merge SHA', async () => {
  const f = fixture({ mode: 'deployment' });
  assert.notEqual(f.args.context.sha, f.run.head_sha);
  assert.equal((await verify(f.args)).id, 100);
  assert.equal(f.calls[0].head_sha, undefined);
});

test('production deployment cannot accept a tree changed during merge resolution', async () => {
  const f = fixture({ mode: 'deployment' });
  f.run.head_commit.tree_id = differentTree;
  await assert.rejects(verify(f.args), /No matching/);
});

test('production deployment requires test, even for manual dispatch', async () => {
  const f = fixture({ target: 'main', head: 'test', mode: 'deployment' });
  f.run.event = 'workflow_dispatch';
  await verify(f.args);
  assert.equal(f.calls[0].workflow_id, 'deploy-test.yml');
});

test('production cannot use a dev deployment as evidence', async () => {
  const f = fixture({ target: 'main', head: 'dev', mode: 'deployment' });
  await assert.rejects(verify(f.args), /No matching/);
});

test('manual dispatch on a feature branch is rejected', async () => {
  const f = fixture({ target: 'feature/change', mode: 'deployment' });
  await assert.rejects(verify(f.args), /only on main/);
});

test('missing tree metadata is resolved from the source commit', async () => {
  const f = fixture({ mode: 'deployment' });
  delete f.run.head_commit;
  await verify(f.args);
});

test('a fetched source tree must also match the destination', async () => {
  const f = fixture({ mode: 'deployment' });
  delete f.run.head_commit;
  f.args.github.rest.repos.getCommit = async ({ ref }) => ({ data: { commit: { tree: { sha: ref === other ? tree : differentTree } } } });
  await assert.rejects(verify(f.args), /No matching/);
});


test('a feature-branch deployment alone cannot approve production', async () => {
  const f = fixture();
  f.run.head_branch = 'feature/test/change';
  await assert.rejects(verify(f.args), /No matching/);
});
