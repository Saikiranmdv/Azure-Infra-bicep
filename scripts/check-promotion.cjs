// Called by actions/github-script. Only reads GitHub; it cannot deploy or approve.
'use strict';

const stages = {
  main: { branch: 'test', workflow: 'deploy-test.yml' },
};
const shaPattern = /^[0-9a-f]{40}$/;

function sameRepository(left, right) {
  return typeof left === 'string' && left.toLowerCase() === right.toLowerCase();
}

async function verify({ github, context, core, mode }) {
  const repository = `${context.repo.owner}/${context.repo.repo}`;
  let target, expectedSha, destinationTree;
  if (mode === 'pull-request') {
    const pr = context.payload.pull_request;
    if (!pr) throw new Error('A pull_request payload is required.');
    target = pr.base.ref;
    if (target === 'dev') {
      if (sameRepository(pr.head.repo?.full_name, repository) && ['dev', 'test', 'main'].includes(pr.head.ref)) {
        throw new Error('Development PRs must originate from a feature branch; reverse promotion is blocked.');
      }
      core.info(`Accepted feature promotion: ${pr.head.ref} → dev`);
      return;
    }
    if (target === 'test') {
      if (!sameRepository(pr.head.repo?.full_name, repository) || !/^feature\/test\/[^/]+$/.test(pr.head.ref)) {
        throw new Error('Test PRs must originate from feature/test/<name> in this repository. Apply selected tested commits instead of merging dev into test.');
      }
      // Dev-to-test selection is manual: a test feature branch can contain only
      // selected changes instead of every experiment currently deployed in dev.
      core.info(`Accepted test changes: ${pr.head.ref} → test. Development sign-off is a review decision.`);
      return;
    }
    const previous = stages[target];
    if (!previous || pr.head.ref !== previous.branch || !sameRepository(pr.head.repo?.full_name, repository)) {
      throw new Error('Use a feature PR into dev/test, then promote test → main within this repository.');
    }
    expectedSha = pr.head.sha;
    if (!shaPattern.test(expectedSha)) throw new Error('The promotion source commit is invalid.');
  } else if (mode === 'deployment') {
    target = context.ref.replace(/^refs\/heads\//, '');
    if (context.ref !== `refs/heads/${target}` || !stages[target] || !shaPattern.test(context.sha)) {
      throw new Error('Production deployment verification is allowed only on main.');
    }
    const commit = await github.rest.repos.getCommit({ ...context.repo, ref: context.sha });
    destinationTree = commit.data.commit.tree.sha;
    if (!shaPattern.test(destinationTree)) throw new Error('Cannot determine the destination repository tree.');
  } else {
    throw new Error('Unknown promotion verification mode.');
  }

  const previous = stages[target];
  let runs;
  try {
    const response = await github.rest.actions.listWorkflowRuns({
      ...context.repo, workflow_id: previous.workflow, branch: previous.branch,
      ...(expectedSha ? { head_sha: expectedSha } : {}), per_page: 100,
    });
    runs = response.data.workflow_runs;
    if (!Array.isArray(runs)) throw new Error('Missing workflow_runs response.');
  } catch (error) {
    throw new Error(`Cannot verify ${previous.workflow} on ${previous.branch}: ${error.message}. ` +
      'Deploy the previous environment first and allow Actions read permission.');
  }

  // Check newest attempts first. A queued/failed newer matching run must not be
  // hidden by an older success for the same code. Bound the search to 100 runs.
  runs = [...runs].sort((left, right) => right.id - left.id);
  for (const run of runs) {
    if (run.head_branch !== previous.branch || !shaPattern.test(run.head_sha)
        || !['push', 'workflow_dispatch'].includes(run.event)
        || !sameRepository(run.head_repository?.full_name, repository)) continue;
    if (expectedSha && run.head_sha !== expectedSha) continue;
    if (destinationTree) {
      let sourceTree = run.head_commit?.tree_id;
      if (!shaPattern.test(sourceTree || '')) {
        const commit = await github.rest.repos.getCommit({ ...context.repo, ref: run.head_sha });
        sourceTree = commit.data.commit.tree.sha;
      }
      if (sourceTree !== destinationTree) continue;
    }
    if (run.status !== 'completed' || run.conclusion !== 'success') {
      throw new Error(`The newest matching ${previous.workflow} run (${run.id}) is ` +
        `${run.status}/${run.conclusion || 'pending'}. Complete it successfully before promoting to ${target}.`);
    }
    core.info(`Verified ${previous.branch} deployment ${run.id} for commit ${run.head_sha}.`);
    core.setOutput('source-run-url', run.html_url);
    await core.summary.addHeading('Previous environment verified')
      .addRaw(`Promotion: ${previous.branch} → ${target}\n\n`)
      .addRaw(`Successful deployment: ${run.html_url}\n\n`)
      .addRaw(`Source commit: \`${run.head_sha}\`\n\n`)
      .addRaw(expectedSha ? 'The exact PR source commit deployed successfully.\n' :
        `Repository tree: \`${destinationTree}\`. The destination contains the same files as the tested deployment.\n`)
      .write();
    return run;
  }
  throw new Error(`No matching ${previous.workflow} deployment on ${previous.branch} was found ` +
    `among the latest 100 runs. Deploy the same code there before promoting to ${target}.`);
}

module.exports = verify;
