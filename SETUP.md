# Repository setup: development, test and production

Use this guide to configure the complete repository, whether starting fresh or
maintaining an existing installation. Reuse existing identities, federation and
environments when they already match these settings. Run administrator bootstrap
again when the reviewed custom roles or environment scopes change.

## 1. Prerequisites

- An Azure subscription and Microsoft Entra tenant.
- Automation Account quota available in each chosen region. Check capacity for all
  environments; validation/what-if can succeed while creation later hits a quota.
- An administrator who can register applications/create service principals and
  federated credentials, read service principals, create resource groups, update
  custom roles and assign roles at the subscription/resource-group scopes.
  Entra directory permissions and Azure RBAC permissions are separate requirements.
- Repository administrator access to configure Actions variables, environments,
  required reviewers and branch protection/rulesets.
- GitHub-hosted runners enabled, with the pinned actions in `.github/workflows/`
  allowed by the repository/organization Actions policy.
- A GitHub plan and repository visibility that support production environment
  required reviewers. Check availability before enabling production deployment;
  this pipeline blocks deployment when that rule is absent or cannot be read.
- Locally: Git, Bash, Azure CLI **2.76 or later**, `jq`, Python 3 and Node.js with
  `node --test` support. PowerShell 7.4 is needed for the local PowerShell checks.
  `scripts/setup-bicep.sh` installs the compiler pinned in `.bicep-version`.
  GitHub-hosted runners perform the same validation in CI.

Use an administrator login for setup. Workflow identities receive only the
custom permissions assigned by bootstrap, including no role-assignment write access.

## 2. Review branches and infrastructure parameters

The long-lived branches are `dev`, `test` and `main`. Initialize `dev` and `test` from
the reviewed production baseline on `main`. Development features start from `dev`;
test features start independently from `test` and receive only the selected tested
commits. Do not merge the entire dev branch into test.

For a new `test` branch, after confirming it does not already exist locally/remotely:

```bash
git fetch origin
git switch --no-track -c test origin/main
git push --set-upstream origin test
```

Keep `test` after promotion. For an existing branch created from another baseline,
review its commits, open PRs and deployment history before correcting it. Preserve
the old tip and coordinate any history replacement; these setup steps do not reset
or force-push an existing branch.

Review these files before administrator bootstrap:

| Target | Parameter file | GitHub environment | Resource group | Automation Account |
| --- | --- | --- | --- | --- |
| Development | `infra/bicep/parameters/main.dev.bicepparam` | `development` | `rg-security-automation-dev-bicep` | `aa-security-automation-dev` |
| Test | `infra/bicep/parameters/main.test.bicepparam` | `test` | `rg-security-automation-test-bicep` | `aa-security-automation-test` |
| Production | `infra/bicep/parameters/main.prod.bicepparam` | `production` | `rg-security-automation-prod-bicep` | `aa-security-automation-prod` |

The supplied groups use `eastus` and tags `Environment=dev/test/prod`, `ManagedBy=bicep`
and `Purpose=SecurityAutomation`. The dev account defaults to its group location;
test sets `automationAccountLocation = 'eastus2'` and production sets it to `westus`
to avoid the observed East US account-quota issue. Both RGs remain in East US;
their account, runtimes and runbook metadata use their selected account region.
West US had no existing Automation Accounts in this subscription when selected.
Bootstrap's RG locations do not change. Confirm capacity before deployment because
validation/what-if do not reserve regional quota. Keep each environment's resource names and group
separate. Bootstrap reads the first configured group from each compiled parameter
file; extending an environment to multiple groups requires corresponding RBAC changes.
This setup uses one subscription; separate subscriptions require changes to variables,
preview permissions and bootstrap. Promotion applies configuration; it does not copy
resource data or secrets between environments.

## 3. Register the four OIDC identities

In **Microsoft Entra ID → App registrations → New registration**, create one
single-tenant application per row. Use no redirect URI or client secret.

| Purpose | Suggested application name | Bootstrap variable |
| --- | --- | --- |
| Read-only preview | `gh-<owner>-<repository>-preview` | `PREVIEW_CLIENT_ID` |
| Development deployment | `gh-<owner>-<repository>-development` | `DEVELOPMENT_CLIENT_ID` |
| Test deployment | `gh-<owner>-<repository>-test` | `TEST_CLIENT_ID` |
| Production deployment | `gh-<owner>-<repository>-production` | `PRODUCTION_CLIENT_ID` |

Record each **Application (client) ID**, plus the **Directory (tenant) ID** and
subscription ID. These are identifiers, not passwords. Bootstrap requires four
distinct service principals. For each application, verify its service principal
exists using `az ad sp show --id '<CLIENT-ID>'`; if absent, create it using
`az ad sp create --id '<CLIENT-ID>'` under the administrator account.

On each application, open **Certificates & secrets → Federated credentials → Add
credential → GitHub Actions deploying Azure resources**. Use:

- Issuer: `https://token.actions.githubusercontent.com`
- Audience: `api://AzureADTokenExchange`
- Organization: the repository owner (organization or personal account).
- Repository: the repository name, plus the numeric owner/repository IDs when requested.

The calculated subject must exactly match the subject emitted by this repository's
GitHub OIDC configuration. This repository uses the following immutable prefix:

```text
repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432
```

For another repository, obtain its own subject prefix; do not reuse these IDs or
assume its subject format is identical. GitHub also supports legacy and customized
subject formats. See the [GitHub OIDC reference](https://docs.github.com/en/actions/reference/security/oidc).

Append the suffixes below to that prefix. Credential names are descriptive labels;
issuer, audience and subject determine the trust.

| Application | Credential name | Entity type/value | Subject suffix |
| --- | --- | --- | --- |
| Preview | `github-dev-branch` | Branch: `dev` | `:ref:refs/heads/dev` |
| Preview | `github-test-branch` | Branch: `test` | `:ref:refs/heads/test` |
| Preview | `github-main` | Branch: `main` | `:ref:refs/heads/main` |
| Preview | `github-pull-request` | Pull request | `:pull_request` |
| Development | `github-development` | Environment: `development` | `:environment:development` |
| Test | `github-test` | Environment: `test` | `:environment:test` |
| Production | `github-production` | Environment: `production` | `:environment:production` |

For example, the production subject for this repository is:

```text
repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432:environment:production
```

Writer credentials use environment subjects because their jobs declare a GitHub
environment. Preview jobs run outside environments and need branch/PR subjects.
Test-feature pushes use environment `test`, so they need no individual branch
credential. Preserve valid existing credentials when adding a missing trust.

For the current three-environment model, use these registrations plus
`scripts/bootstrap-environment-rbac.sh`. The older `scripts/setup-oidc.sh` helper
targets the resource-group-only baseline and does not configure all three writers.

## 4. Configure GitHub variables and environments

Under **Settings → Secrets and variables → Actions → Variables**, set:

| Repository variable | Value |
| --- | --- |
| `AZURE_PREVIEW_CLIENT_ID` | Preview application's client ID |
| `AZURE_TENANT_ID` | Microsoft Entra tenant ID |
| `AZURE_SUBSCRIPTION_ID` | Target subscription ID |
| `AZURE_DEPLOYMENT_LOCATION` | Optional subscription deployment metadata location; defaults to `eastus` |

Resource locations come from the Bicep parameters. No Azure client secret is required.
Store any future actual credentials separately as secrets or protected runtime assets.

Under **Settings → Environments**, create/configure:

| GitHub environment | Selected deployment branches | Environment variable `AZURE_CLIENT_ID` | Required reviewers |
| --- | --- | --- | --- |
| `development` | `dev` | Development application's client ID | Optional |
| `test` | `test`, `feature/test/*` | Test application's client ID | Optional |
| `production` | `main` | Production application's client ID | At least one trusted reviewer |

Choose **Selected branches and tags** and add these as branch rules, rather than
leaving deployments unrestricted. Keep writer client IDs on their respective
environments. Do not substitute the preview client ID for a writer ID.

Use one name segment after `feature/test/`, for example `feature/test/add-resource`.
Environment wildcards do not match `/`, so deeper names are not allowed by that rule.
All test-feature branches share one test group and concurrency lock; another feature
push can update the same resources. For details and current reviewer availability,
see [GitHub deployment protection rules](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments).

For production, save the required-reviewer rule and restrict deployment to `main`.
If you enable prevention of self-review, have another eligible reviewer available.
Protect workflow/environment administration as well as application code.

## 5. Run administrator bootstrap

From the repository root containing the reviewed setup changes, sign in with the
administrator account and substitute the four application client IDs:

```bash
az login
az account set --subscription 'YOUR-SUBSCRIPTION-ID'
export SUBSCRIPTION_ID="$(az account show --query id --output tsv)"
export TENANT_ID="$(az account show --query tenantId --output tsv)"
export PREVIEW_CLIENT_ID='YOUR-PREVIEW-CLIENT-ID'
export DEVELOPMENT_CLIENT_ID='YOUR-DEVELOPMENT-CLIENT-ID'
export TEST_CLIENT_ID='YOUR-TEST-CLIENT-ID'
export PRODUCTION_CLIENT_ID='YOUR-PRODUCTION-CLIENT-ID'

bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
az provider register --namespace Microsoft.Automation --wait
bash scripts/bootstrap-environment-rbac.sh
```

The helper checks the tenant, distinct identities/groups, compiled environment
parameters and Automation role actions before changing resources or roles. It
precreates missing groups for RG-scoped role assignments and ensures:

| Role | Identity | Assignment scope |
| --- | --- | --- |
| Foundation Preview | Preview | Subscription; resource reads and validation/what-if |
| Subscription Deployment Operator | Each of the three writers | Subscription; deployment operations |
| Environment Deployer | Each writer | Only that writer's own resource group |

That is three custom role definitions and seven assignments. The helper creates
no applications, federated credentials or secrets. Reruns update the roles and
avoid duplicating assignments. Existing groups are not moved or retagged by bootstrap;
the normal Bicep deployment reconciles declared properties. Existing broader role
assignments are preserved and should be reviewed separately.

Wait for `Environment RGs and RBAC are ready`, then allow RBAC propagation before
rerunning cloud checks. The normal pipelines create/update Automation Accounts and
runtimes and publish runbooks. Bootstrap does not deploy those assets or grant the
Automation Account/worker execution identities access to target resources.

## 6. Protect branches and perform the first rollout

Require PRs, trusted review and the promotion-policy/validation checks on `dev`,
`test` and `main`. Select the actual check names shown by a completed PR run.
Keep fork write tokens disabled. Cloud PR checks execute only for trusted
same-repository authors; fork and Dependabot PRs receive local validation only.
Review changes to workflows, scripts, roles, templates and runbooks carefully.

For an existing repository receiving these pipeline changes:

1. Open the setup feature PR into `dev`, merge after checks pass, and wait for the
   development deployment and runbook publication to succeed.
2. Create `feature/test/pipeline-setup` from `test`, which was initialized from `main`.
   Apply only the reviewed pipeline/setup commits and their required dependencies
   tested in dev. Prefer cherry-picking the selected commits; do not merge dev.
   Review the complete diff against `test` for unrelated development changes.
3. Push that feature branch. Once it contains the test workflow, its pushes deploy
   to test after validation/what-if. Verify it, open `feature/test/pipeline-setup → test`,
   merge and wait for the final test-branch deployment/publication. Later test
   features start from this updated test baseline.
4. Validate the actual behavior in the test account. The pipeline starts no runbook
   jobs. The harmless sample can be run manually with `Environment=test`.
5. Open `test → main`. Its promotion check requires a successful test-branch
   deployment of that exact source commit. Direct dev/feature PRs into main are blocked.
6. After merging, production checks matching test deployment evidence and performs
   preflight. Review the what-if summary and runbook source changes before choosing
   **Review deployments → production → Approve and deploy**, or **Reject** to stop.
7. Verify the final production deployment/publication evidence and Azure resources.

Production compares complete repository trees to handle differing merge/squash SHAs.
Untested merge resolutions or destination-only changes must be tested before promotion.
The check searches the latest 100 test workflow runs; redeploy older content on test
if its evidence has fallen outside that window. A newer matching failed, cancelled
or unfinished run blocks an older success. A feature-branch deployment alone is
not production evidence.

Manual dispatch becomes available once a workflow is present on the default branch.
Initial rollout uses push triggers. Production manual dispatch is restricted to `main`
and retains the evidence and approval checks.

## 7. Develop and promote later features

Start development from `dev`:

```bash
git fetch origin
git switch --no-track -c feature/dev/add-resource origin/dev
# Implement, review and commit the feature.
git push --set-upstream origin feature/dev/add-resource
# Open a PR into dev; merge and validate the development deployment.
```

Once the feature works, create a separate branch from `test`:

```bash
git fetch origin
git switch --no-track -c feature/test/add-resource origin/test
# Apply the same selected feature; prefer cherry-picking its tested implementation commit.
# Example: git cherry-pick <tested-feature-commit>
# Review test parameters; do not copy dev resource names into them.
git push --set-upstream origin feature/test/add-resource
```

Pushes to `feature/test/add-resource` trigger local checks, full Azure validation/
what-if and deployment/publication into the shared test group using the test writer.
Feature push preflight runs in the environment-scoped writer job; PR previews and
long-lived branch previews use the read-only preview identity. Dev readiness and
selection of the implementation are manual review decisions, without requiring the
whole dev tree or its deployment history to match test.

When satisfied, open **feature/test/add-resource → test**, merge and wait for the
final test-branch deployment to succeed. Then open **test → main** and complete the
production review/approval process. Deployments share a lock per environment, with
running deployments not cancelled; newer pending runs may replace older pending runs.

## 8. Verify setup and troubleshoot

| Symptom | Check |
| --- | --- |
| OIDC login fails | Client/tenant/subscription variables; exact issuer, audience and branch/PR/environment subject; service principal existence |
| Deployment rejected for its branch | Environment branch rules, feature naming, parameter file and compiled environment mapping |
| Azure validation reports authorization failure | The identity named in the error, its scope, current custom role definitions and RBAC propagation; bootstrap after reviewed role changes |
| Creation fails with an Automation Account regional quota error | Review existing accounts and subscription quota; request an increase where eligible or select an approved account region with capacity via `automationAccountLocation`. Keep existing RG locations stable. See [Automation quotas](https://learn.microsoft.com/en-us/azure/automation/automation-subscription-limits-faq). |
| Production approval check fails | A saved nonempty Required reviewers rule, supported repository plan/visibility and Actions read access |
| Production promotion evidence missing | A successful final `deploy-test.yml` run on branch `test` for the same source commit/content, including runbook publication |
| Runbook is `Ignore` in Bicep what-if | Review source diffs and runbook reports; the separate publisher owns runbook code |
| Portal still offers Publish | Check the successful publication report and published source/state; the pipeline publishes automatically when it succeeds |

For each run, inspect the workflow summary and retained validation/deployment/runbook
artifacts. Confirm the expected subscription, resource group and Automation Account
in Azure. Publication success does not prove automation business behavior or execute jobs.
For source management and recovery, see [runbooks/README.md](runbooks/README.md).
