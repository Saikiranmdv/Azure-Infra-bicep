# Azure infrastructure: independent dev/test features and approved production

Develop a feature from `dev` and validate it in development. When ready, create a separate
branch from `test`, apply the selected feature and push `feature/test/<name>` to deploy
into test. Merge the tested feature back into `test`, then promote `test` to `main`.
Environments share Bicep modules/runbook sources with separate parameters and identities.
Initialize the long-lived `test` branch from `main` so it starts with the production
baseline. Keep it after promotion and add selected features through test feature PRs.

| Branch | GitHub environment | Resource group | Automation Account |
| --- | --- | --- | --- |
| `dev` | `development` | `rg-security-automation-dev-bicep` | `aa-security-automation-dev` |
| `test` | `test` | `rg-security-automation-test-bicep` | `aa-security-automation-test` |
| `feature/test/<name>` | `test` | The same test resource group | The same test Automation Account |
| `main` | `production` | `rg-security-automation-prod-bicep` | `aa-security-automation-prod` |

Supplied parameters keep the groups in `eastus` in one subscription. The dev account
defaults to its group location; test sets `automationAccountLocation = 'eastus2'`
and production sets it to `westus` to avoid the observed East US account-quota issue.
At selection time, this subscription had no Automation Accounts in West US. Runtime and
runbook regions follow their account. Promotion applies configuration;
it does not copy Azure resources, data or secrets between groups.

## Promotion gates

| Action | Required checks and result |
| --- | --- |
| Feature → dev PR | Lint/build, source checks, tests, dev Azure validation and what-if |
| Merge into dev | Automatically deploy development infrastructure and publish runbooks |
| Push to feature/test/name | Local checks, then full Azure validation/what-if and test deployment/publication |
| Feature/test/name → test PR | Test parameters are used for validation and what-if; dev readiness is a review decision |
| Merge into test | Deploy/publish the final test branch version, establishing production promotion evidence |
| Test → main PR | Exact source commit must have a successful test deployment; preview prod parameters |
| Merge into main | Verify the same repository content passed test, run preflight, require production approval, then deploy/publish |

Feature → main, dev → main and dev → test PRs are rejected. Test PRs must originate from
`feature/test/<name>` in this repository; development uses its own feature PRs.
Configure protection on all three long-lived branches to require PRs, trusted review and passing checks. Keep production
required reviewers and restrict its environment to main.

Dev-to-test selection is manual. The pipeline does not compare the test feature with the
entire dev tree, since dev may contain unrelated experiments. Apply the same reviewed
implementation, preferably by cherry-picking its feature commits instead of rewriting it.

For production, `scripts/check-promotion.cjs` reads successful test workflow runs.
The test → main PR requires the exact source SHA. Production compares repository tree IDs:
merge/squash commits may have different SHAs but must contain the same files as the tested
version. Merge-resolution changes or destination-only edits must pass a test deployment
first. Manual dispatch/direct pushes to main also run the gate. A newer matching
failed, cancelled or unfinished run blocks an older success. Search is bounded to the latest
100 runs; redeploy older content on test if its evidence has fallen outside that window.

Use exactly one feature-name segment after `feature/test/`. All those branches share the
test resource group and one deployment lock. They are not isolated environments; another
feature push can update shared resources. Feature pushes use the existing test environment
identity for full Azure validate/what-if before deployment. No per-feature Azure federation
is needed. PR previews use the existing pull_request preview trust; the test branch itself
retains its separate read-only Azure preview. Production requires a successful deployment
from branch `test`, not merely a feature branch deployment.

Successful test deployment proves infrastructure deployment, source publication and the
configured checks. It does not run security automations or prove their business behavior.
Perform relevant functional validation in test before opening test → main and approving prod.
Existing schedules, if any, use newly published code on their next execution.

## Repository setup

Follow **[SETUP.md](SETUP.md)** for prerequisites, all OIDC identities and federation,
GitHub environments, administrator RBAC bootstrap and rollout across dev, test and
production. Bootstrap requires separate preview, development, test and production
client IDs. Register applications manually before running the helper; editing
these files alone does not create cloud identities or resources.

## Repository map

```text
.github/workflows/
  pr-validation.yml          # PRs to dev/test/main; test evidence required for main
  deploy-dev.yml             # Development deployment
  deploy-test.yml            # Test and feature/test/* pushes → test deployment
  deploy.yml                 # Test evidence → production preflight/approval/deployment
  _verify-promotion.yml       # Read-only proof of successful test deployment for production
  _validate-bicep.yml         # Shared lint, tests, validation and what-if
  _deploy-bicep.yml           # Shared infrastructure and runbook publishing job
infra/bicep/
  main.bicep                 # Subscription: RG → account → runtimes
  parameters/main.dev.bicepparam
  parameters/main.test.bicepparam
  parameters/main.prod.bicepparam
  modules/resourceGroup.bicep
  modules/automation/automationAccount.bicep
  modules/runbookAssets/runtimeEnvironments.bicep
  modules/workers/           # Reserved for future workers
infra/rbac/                  # Preview/subscription deployment/environment role templates
scripts/
  setup-bicep.sh
  validate.sh                # lint / validate / what-if
  check-deployment-target.sh # Branch/environment/compiled parameter guard
  check-promotion.cjs        # GitHub deployment evidence
  deploy.sh                  # Full validation, fresh preview and deployment
  runbooks.py                # Source validation, draft upload, publish and verification
  test-runbooks.ps1          # Syntax and harmless local sample tests
  check-rbac-actions.py      # Role syntax/catalog/effective permission checks
  bootstrap-environment-rbac.sh
runbooks/
  manifest.json
  powershell/Get-AutomationDeploymentInfo.ps1
tests/                      # Python helpers and Node promotion-gate tests
```

## Authentication and permissions

Repository variables: `AZURE_PREVIEW_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
and optional `AZURE_DEPLOYMENT_LOCATION` (default eastus). Each GitHub environment has
its own `AZURE_CLIENT_ID`. IDs are configuration; no long-lived client secret is used.

Preview has subscription metadata/account/runbook/runtime reads and validation/what-if,
without resource writes. Each writer has subscription deployment operations and an
additional deployment role only on its own group. Runtime managed identities receive no
target access automatically. CI cannot grant itself new roles.

The administrator bootstrap checks distinct identities, distinct groups, environment
parameters and role actions before mutation. It precreates missing groups to permit
RG-scoped role assignments. Existing assignments are preserved; review legacy broad roles.

Azure currently omits runtime action literals from its custom-role catalog. The templates
use whole-segment `automationAccounts/*/read` and `/*/write`, with exclusions for unrelated
categories and draft test jobs. Partial `r*` wildcards are invalid. The bootstrap checks
syntax, live registration and effective permissions; CI uses the recorded catalog and
regression tests. NotActions only subtracts from that role; other assignments can grant
access, and already-assigned wildcards may cover future operations. Review provider changes
and switch to explicit runtime operations when registered by Azure.

## Runbook and deployment behavior

See [runbooks/README.md](runbooks/README.md) for adding sources, dependencies and recovery.
Bicep owns accounts/runtimes; `scripts/runbooks.py` owns runbook metadata/content through
authenticated ARM calls. It uploads drafts, publishes and verifies the published bytes.
What-if may show an existing runbook as `Ignore` because it is not declared in Bicep.
Review code diffs and source reports separately. Production approval covers deployment
and publication. Publishing never starts a job or creates a schedule.

Removing a declaration/manifest entry does not delete an Azure resource. Incremental
deployment recreates missing declared resources. Changes are not transactional and have
no automatic rollback. Review full evidence when recovering. The post-approval what-if
refresh does not automatically request a second approval.

Accounts use Basic SKU, system-assigned identity, disabled local auth and disabled public
network access. ARM management remains available. Appropriate networking/DNS, extension-based
workers and runtime dependencies must be added before hybrid execution.

## Local verification

```bash
bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
python3 scripts/runbooks.py validate
python3 scripts/check-rbac-actions.py tests/fixtures/automation-operations.json \
  infra/rbac/preview-role.json infra/rbac/environment-deployer-role.json
pwsh -NoProfile -File scripts/test-runbooks.ps1
python3 -m unittest discover -s tests -v
node --test tests/test_promotion.cjs
```

Use Azure CLI, Python, jq, PowerShell and Node for the respective commands. Bicep is pinned
in `.bicep-version`. Build/evidence files live under ignored `.build/` and Actions artifacts.
Each environment has its own deployment concurrency lock. Failed previews, deletions and
unsupported changes block deployment; only trusted same-repo PRs get Azure preflight.
Actions are pinned; Dependabot targets dev. Dedicated security scanners are not added here.
