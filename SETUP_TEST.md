# Set up independent test features and production promotion

New target: resource group `rg-security-automation-test-bicep`, Automation Account
`aa-security-automation-test`, region `eastus`, governance tag `Environment=test`.
Keep existing dev/prod infrastructure and identities. The test branch deploys the same
modules and runbooks with `infra/bicep/parameters/main.test.bicepparam`.

## 1. Publish the branches

The implementation is on `feature/add-test-stage` from the latest dev. A local `test`
branch was prepared from that dev baseline. Check for an existing remote test branch
before publishing; do not force-push one.

```bash
git push --set-upstream origin test
git push --set-upstream origin feature/add-test-stage
```

Open **feature/add-test-stage → dev**. The test baseline gains the new files on the first
subsequent dev → test promotion. Creating that baseline branch does not deploy resources.
Keep the long-lived test branch after promotion. Complete setup before the first test run.

## 2. Register the test identity manually

In Microsoft Entra ID → App registrations → New registration, create
`gh-Saikiranmdv-Azure-Infra-bicep-test`, single tenant, with no redirect URI/client secret.
Record its Application (client) ID for `TEST_CLIENT_ID`.

Add a GitHub Actions federated credential:

| Field | Value |
| --- | --- |
| Issuer | `https://token.actions.githubusercontent.com` |
| Audience | `api://AzureADTokenExchange` |
| Name | `github-test` |
| Subject | `repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432:environment:test` |

The subject must match this repository's immutable IDs and environment name exactly.
Use a separate test writer; do not reuse the production identity.

## 3. Add preview trust for branch test

On the existing preview application, add credential `github-test-branch` with the same
issuer/audience and subject:

```text
repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432:ref:refs/heads/test
```

Preserve main/dev/pull_request credentials. Test push preflight runs outside the environment
and needs this branch trust. PR previews use the existing pull_request subject.

## 4. Create the GitHub environment

Repository Settings → Environments → New environment → **test**:

1. Under Selected branches and tags, allow branches `test` and `feature/test/*`.
   The wildcard matches one name segment: use `feature/test/add-resource`, not deeper paths.
2. Add environment variable `AZURE_CLIENT_ID` containing the test application's client ID.
3. Test and test-feature pushes deploy after their checks. Optional test reviewers
   can be added; production must retain its required reviewers and main-only restriction.

Keep repository variables `AZURE_PREVIEW_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
and optional `AZURE_DEPLOYMENT_LOCATION`. No new secret is required. The supplied setup
uses one subscription; a subscription split needs additional preview/RBAC configuration.
Production verification uses the declared `contents: read` and `actions: read` permissions.
Feature pushes authenticate through environment `test` using the existing test writer FIC.
They need no separate preview branch credential: local checks run first, then the writer
job performs full Azure validation and what-if before infrastructure deployment.

## 5. Run administrator bootstrap

From the feature branch containing these changes, use your administrator account with
service-principal read, RG creation, custom-role update and role-assignment permissions.
The workflow identities do not receive these administrator permissions.

```bash
az login
az account set --subscription 'YOUR-SUBSCRIPTION-ID'
export SUBSCRIPTION_ID="$(az account show --query id --output tsv)"
export TENANT_ID="$(az account show --query tenantId --output tsv)"
export PREVIEW_CLIENT_ID='EXISTING-PREVIEW-CLIENT-ID'
export DEVELOPMENT_CLIENT_ID='EXISTING-DEVELOPMENT-CLIENT-ID'
export TEST_CLIENT_ID='NEW-TEST-CLIENT-ID'
export PRODUCTION_CLIENT_ID='EXISTING-PRODUCTION-CLIENT-ID'

bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
az provider register --namespace Microsoft.Automation --wait
bash scripts/bootstrap-environment-rbac.sh
```

The helper validates the roles, checks separate identities/groups, creates missing groups
(including test), and ensures three role definitions and seven assignments: one preview
assignment, plus subscription-deployment and own-RG assignments for each writer. It creates
no app, federation or secret. Reruns update roles without duplicating assignments.
Wait for `Environment RGs and RBAC are ready`, then allow propagation before cloud checks.
Legacy broader assignments are preserved and must be reviewed separately.

## 6. Protect branches and roll out

Require PRs, trusted review and successful **Verify branch promotion path**/validation checks
on dev, test and main. Restrict workflow/script/RBAC/template changes to trusted authors.
Keep fork write tokens disabled and production environment approvals configured.

1. Merge feature/add-test-stage → dev after checks pass. Wait for successful dev deployment
   and runbook publication.
2. For this initial rollout, open dev → test to synchronize the shared pipeline/configuration.
   This explicit configuration sync is allowed; test is no longer forced to match all dev changes.
3. Merge into test. Its pipeline runs preflight and deploys test infrastructure, then
   publishes/verifies the runbooks.
4. Validate your actual automation behavior in test. No security runbook is automatically
   executed by this pipeline. For the harmless manual sample, pass `Environment=test`.
5. Open test → main only after test succeeds. The PR gate requires successful deployment
   of that exact test commit. Dev → main is blocked.
6. After merging, the production run checks test evidence again, performs preflight and
   waits for Review deployments → production → Approve and deploy (or Reject).

## 7. Work on later features

Develop from dev and validate it there first:

```bash
git fetch origin
git switch --no-track -c feature/dev/add-resource origin/dev
# Implement and commit the feature.
git push --set-upstream origin feature/dev/add-resource
# Open a PR into dev; merge and validate the development deployment.
```

When that feature works, start a separate branch from test:

```bash
git fetch origin
git switch --no-track -c feature/test/add-resource origin/test
# Apply the same selected feature; prefer cherry-picking the tested implementation commit.
# Example: git cherry-pick <tested-feature-commit>
# Review/adapt test parameters; do not copy dev resource names into them.
git push --set-upstream origin feature/test/add-resource
```

Each push to `feature/test/add-resource` runs local checks and full Azure preflight,
then deploys/publishes into the shared test group. Further commits/pushes repeat it.
Dev sign-off and selecting the correct implementation are manual review decisions;
there is no automatic dev deployment-history requirement for this branch.

When it works in test, open **feature/test/add-resource → test** and merge. Wait for
the final test branch deployment to succeed, then open **test → main**. A feature-branch
deployment alone does not approve production. The production approval gate remains required.

All test features share one group and concurrency lock. Another feature can update shared
resources; this is not per-feature isolation. If the final test run is queued, failed or
cancelled, fix/finish it first and rerun failed production PR checks after it succeeds.

Production merge resolutions/destination-only changes must be tested before promotion.
The production gate compares full repository trees (including workflows/configuration/docs),
so differing merge SHAs with identical files pass, but untested content does not. It
searches the latest 100 runs; redeploy older content on test if necessary.

GitHub approvals depend on repository plan/visibility. Production fails closed when its
required-reviewer rule cannot be verified. The new deploy-test workflow becomes available
for manual dispatch once present on the default branch; initial rollout uses push triggers.
