# Azure infrastructure promotion: feature → dev → test → main

Develop on a feature branch from `dev`, deploy to development, promote into an isolated
test environment, and then promote the tested code to production. All environments use
shared Bicep modules/runbook sources with separate parameters, groups, accounts and identities.

| Branch | GitHub environment | Resource group | Automation Account |
| --- | --- | --- | --- |
| `dev` | `development` | `rg-security-automation-dev-bicep` | `aa-security-automation-dev` |
| `test` | `test` | `rg-security-automation-test-bicep` | `aa-security-automation-test` |
| `main` | `production` | `rg-security-automation-prod-bicep` | `aa-security-automation-prod` |

Supplied parameters use `eastus` in one subscription. Promotion applies configuration;
it does not copy Azure resources, data or secrets between groups.

## Promotion gates

| Action | Required checks and result |
| --- | --- |
| Feature → dev PR | Lint/build, source checks, tests, dev Azure validation and what-if |
| Merge into dev | Automatically deploy development infrastructure and publish runbooks |
| Dev → test PR | Exact source commit must have a successful dev deployment; preview test parameters |
| Merge into test | Verify the same repository content passed dev, then deploy/publish into test |
| Test → main PR | Exact source commit must have a successful test deployment; preview prod parameters |
| Merge into main | Verify the same repository content passed test, run preflight, require production approval, then deploy/publish |

Feature → test/main and dev → main PRs are rejected. Configure branch protection on all
three long-lived branches to require PRs, trusted review and passing checks. Keep production
required reviewers and restrict its environment to main.

`scripts/check-promotion.cjs` reads the previous environment's deployment workflow runs.
PR checks require the exact source SHA. Deployment gates compare Git repository tree IDs:
merge/squash commits may have different SHAs but must contain the same files as the tested
version. Merge-resolution changes or destination-only edits must pass the preceding
stage first. Manual dispatch/direct pushes to test/main also run the gate. A newer matching
failed, cancelled or unfinished run blocks an older success. Search is bounded to the latest
100 runs; redeploy older content upstream if its evidence has fallen outside that window.

Successful test deployment proves infrastructure deployment, source publication and the
configured checks. It does not run security automations or prove their business behavior.
Perform relevant functional validation in test before opening test → main and approving prod.
Existing schedules, if any, use newly published code on their next execution.

## Set up test

Follow **[SETUP_TEST.md](SETUP_TEST.md)** for the branch, OIDC identity, preview federation,
GitHub environment, administrator RBAC bootstrap and first rollout. The helper now requires
`TEST_CLIENT_ID` alongside the existing preview/development/production IDs. Applications
remain manually registered; editing these files does not create cloud identities or resources.

## Repository map

```text
.github/workflows/
  pr-validation.yml          # PRs to dev/test/main and previous-stage deployment check
  deploy-dev.yml             # Development deployment
  deploy-test.yml            # Dev evidence → test validation/deployment
  deploy.yml                 # Test evidence → production preflight/approval/deployment
  _verify-promotion.yml       # Read-only proof of the previous environment's deployment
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
