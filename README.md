# Azure infrastructure promotion: feature → dev → main

The same Bicep modules deploy an Automation Account and runbook runtimes into separate
development and production resource groups. The workflow then publishes versioned runbook
sources into that environment's account. Parameter files supply names, locations and tags.
Merging code promotes the desired configuration; it does not copy Azure resources or data.

| Change | Pipeline behavior | Azure target |
| --- | --- | --- |
| Feature PR targeting `dev` | Lint, compilation, tests, Azure validation and what-if | Preview development parameters |
| Feature PR merged into `dev` | Preflight, then automatic development deployment | `rg-security-automation-dev-bicep` / `aa-security-automation-dev` |
| `dev` PR targeting `main` | Promotion-path check and production preflight | Preview production parameters |
| `dev` merged into `main` | Preflight, required manual approval, then production deployment | `rg-security-automation-prod-bicep` / `aa-security-automation-prod` |

Use feature branches created from `dev`. Production PRs must originate from this
repository's `dev` branch. Configure branch protection on both long-lived branches to
require PRs and passing checks; push triggers also run for direct pushes if those remain
permitted. Dependabot now opens new updates against `dev`.

## Repository layout

```text
.github/workflows/
  pr-validation.yml          # PRs to dev/main; enforce dev → main promotion
  deploy-dev.yml             # Push to dev → development preflight and deployment
  deploy.yml                 # Push to main → preflight → production approval
  _validate-bicep.yml         # Shared lint, tests, validation and what-if
  _deploy-bicep.yml           # Shared deployment; environment-scoped writer identity
infra/bicep/
  main.bicep                 # Subscription orchestration: RG → account module
  parameters/
    main.dev.bicepparam
    main.prod.bicepparam
  modules/
    resourceGroup.bicep
    automation/automationAccount.bicep
    workers/                 # Future worker infrastructure
    runbookAssets/runtimeEnvironments.bicep
infra/rbac/
  preview-role.json
  subscription-deployment-role.json
  environment-deployer-role.json
scripts/
  setup-bicep.sh
  validate.sh                # lint / validate / what-if
  check-deployment-target.sh # Enforce branch, environment and compiled parameters
  deploy.sh                  # Full validation, fresh what-if, deployment
  runbooks.py                # Source validation, draft upload, publish and verification
  test-runbooks.ps1          # Syntax checks and harmless local example tests
  bootstrap-environment-rbac.sh
runbooks/
  manifest.json              # Runbook names, source paths and runtime definitions
  powershell/Get-AutomationDeploymentInfo.ps1
```

## One-time Azure and GitHub setup

The workflow code alone does not create deployment identities or environment settings.
Keep the existing preview and production identities. Register a separate development
application manually, then give each writer only its own resource-group permissions.

### 1. Register the development application manually

In Microsoft Entra ID → App registrations → New registration, create
`gh-Saikiranmdv-Azure-Infra-bicep-development`, single tenant, with no redirect URI or
client secret. Record its Application (client) ID.

Add its federated credential using these exact values for this repository:

| Field | Value |
| --- | --- |
| Issuer | `https://token.actions.githubusercontent.com` |
| Audience | `api://AzureADTokenExchange` |
| Name | `github-development` |
| Subject | `repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432:environment:development` |

On the existing **preview application**, add credential `github-dev` with subject:

```text
repo:Saikiranmdv@138604057/Azure-Infra-bicep@1438295432:ref:refs/heads/dev
```

Use the same issuer/audience. Preserve its existing `main` and `pull_request` credentials.
Feature branches do not need their own federated credentials: authenticated PR previews
use the repository's `pull_request` subject. Keep the production writer's federation
restricted to `environment:production`.

### 2. Create the development GitHub environment

In Settings → Environments, create **development**:

- Allow only branch `dev` under Selected branches and tags.
- Add environment variable **AZURE_CLIENT_ID** containing the development application's
  client ID. This environment intentionally has no required reviewers, so deployment can
  run automatically after the preflight job.

Keep **production** restricted to branch `main`, with Required reviewers configured.
Its environment variable **AZURE_CLIENT_ID** remains the production application's ID.
The production workflow verifies the reviewer rule before requesting deployment.

Both use the existing repository variables **AZURE_PREVIEW_CLIENT_ID**,
**AZURE_TENANT_ID**, **AZURE_SUBSCRIPTION_ID**, and optionally
**AZURE_DEPLOYMENT_LOCATION** (default `eastus`). IDs are configuration, not client secrets.
The supplied dev/prod parameters target different groups in the same subscription.
If later splitting subscriptions, also separate preview configuration and role assignments.

### 3. Bootstrap resource groups and narrow RBAC

Run the following **yourself as an Azure administrator**, after creating the development
application. The script creates no application, secret or federated credential.
It creates missing environment groups so resource-group-scoped roles can be assigned,
then creates/updates the required custom roles and assignments. Bicep subsequently manages
these groups and their Automation Accounts.

```bash
az login
az account set --subscription 'YOUR-SUBSCRIPTION-ID'
export SUBSCRIPTION_ID="$(az account show --query id --output tsv)"
export TENANT_ID="$(az account show --query tenantId --output tsv)"
export PREVIEW_CLIENT_ID='EXISTING-PREVIEW-CLIENT-ID'
export DEVELOPMENT_CLIENT_ID='NEW-DEVELOPMENT-CLIENT-ID'
export PRODUCTION_CLIENT_ID='EXISTING-PRODUCTION-CLIENT-ID'

bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
az provider register --namespace Microsoft.Automation --wait
bash scripts/bootstrap-environment-rbac.sh
```

Bootstrap permissions include Entra service-principal reads plus subscription resource-group
creation, provider registration, custom-role definition writes and role-assignment writes.
These administrative permissions are not granted to CI.

| Identity | Assignment scope | Allowed operations |
| --- | --- | --- |
| Preview | Subscription | RG/deployment metadata reads, account/runtime reads, validate and what-if; no resource writes |
| Development writer | Subscription | Deployment operations and metadata reads |
| Development writer | Dev group only | Group update, nested deployments, account management and runbook publication |
| Production writer | Subscription | Deployment operations and metadata reads |
| Production writer | Prod group only | Group update, nested deployments, account management and runbook publication |

The bootstrap preserves existing permissions. For strict group isolation, review and
remove obsolete broad assignments such as the old subscription-wide Foundation Resource
Group Deployer role after verifying the replacement roles. It otherwise continues granting
subscription-wide group metadata writes. No account deletion, runtime data access, role
assignment or job execution permissions are added to the new writer roles. Runbook
publication permissions include metadata read/write, draft upload, publish and status reads.
Runtime resources require child-resource authorization, but Azure currently omits the
literal `runtimeEnvironments/read` and `/write` operations from its custom-role catalog.
Adding those literals fails with `InvalidActionOrNotAction`, even though deployment
validation requests them. The templates therefore use
`Microsoft.Automation/automationAccounts/r*/read` for preview and writers, plus
`Microsoft.Automation/automationAccounts/r*/write` for writers. These patterns match
registered runbook operations and also cover runtime operations, including runtime
package configuration. Writers exclude `runbooks/draft/testJob/*` in `NotActions` so
the write pattern does not authorize test-job execution. These exclusions apply only
to this role; other assignments can still grant access.

The wildcard read pattern also permits reading runbook content/status; preview remains
read-only. Writer assignments remain on their own environment groups. No Automation
job, schedule, key-listing or deletion permissions are added. Review any future new
resource types beginning with `r`, since wildcard permissions can include future actions.
The bootstrap checks the live Automation operation catalog before making changes;
CI checks a recorded catalog snapshot in `tests/fixtures/automation-operations.json`.
Rerun the bootstrap when role templates change, then allow time for Azure RBAC
propagation before rerunning failed GitHub jobs.

### 4. Protect branches and roll out the pipeline

For `dev` and `main`, require PRs and successful **Verify branch promotion path** and
**Validate Bicep** checks in repository rulesets/branch protection. Require trusted review
for workflows, scripts, Bicep, and RBAC changes. Keep fork write tokens disabled.
Only trusted same-repository PRs receive Azure previews; forks and Dependabot receive local
lint/build/tests. Move approved external changes to a trusted branch for Azure preflight.
Retarget existing Dependabot PRs from `main` to `dev` if necessary.

After the manual Azure/GitHub setup is complete, merge the feature PR into `dev`. Its push
runs the development pipeline. Verify the development Automation Account in Azure before
opening a **dev → main** promotion PR. That PR previews the production target. After merging,
review the production run's what-if summary/artifact and select **Review deployments →
production → Approve and deploy**, or reject it. Prevent self-review only when another
reviewer is available. GitHub must support Required reviewers for the repository's plan
and visibility; the pipeline fails if that rule is missing.

For later features:

```bash
git switch dev
git pull --ff-only origin dev
git switch -c feature/add-your-resource
# Edit shared modules; use dev/prod parameter files for environment-specific values.
# Commit/push, open a feature → dev PR, then promote dev → main after dev succeeds.
```

A deployment applies the entire desired template. It creates missing resources and updates
existing ones; it does not create a new account for every commit. Removing a resource from
an incremental template does not delete it. Runtime data and secrets are not promoted by Git.

## Manage runbook code

See [runbooks/README.md](runbooks/README.md) for adding PowerShell/Python sources,
runtime dependencies, publication evidence and recovery. The initial harmless example
is `Get-AutomationDeploymentInfo`, using a Bicep-managed PowerShell 7.4 runtime.
Dev publishes automatically after infrastructure; production publication runs inside
the existing approval gate. Review runbook source diffs and the source hash summary
alongside what-if, which does not explain script behavior.

**Before merging runbook support**, rerun the administrator bootstrap command block in
step 3 above to update the existing environment deployment role. No new identities,
secrets or GitHub variables are needed. The bootstrap only changes permissions when you
run it; editing the role JSON does not update Azure by itself.

## Local verification and operational notes

```bash
bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
python3 scripts/runbooks.py validate
pwsh -NoProfile -File scripts/test-runbooks.ps1
python3 -m unittest discover -s tests -v
```

Compiled JSON lives in `.build/bicep/`; CI evidence lives in `.build/reports/`. Deployment
jobs verify the branch/environment/compiled parameter mapping before OIDC, then perform
full provider permission validation and a fresh what-if. Failed or invalid previews,
predicted deletions, and unsupported changes block deployment. Dev and prod each have a
separate concurrency lock. There is no automatic rollback for partially applied changes.
Production approval reviews a point-in-time preview; the post-approval refresh does not
request a second approval or compare plans automatically.

Automation Accounts use the Basic SKU, a system-assigned identity, disabled local auth and
disabled public network access. ARM management still works. Add Private Link/DNS before
using Hybrid Worker/webhook endpoints. Runbooks are published but never executed by this
pipeline. No workers, schedules or runtime target RBAC are created; identity enablement
alone grants no access to automation targets.
