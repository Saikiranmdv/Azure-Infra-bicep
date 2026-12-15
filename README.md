# Azure security automation infrastructure

Phase 1 creates and updates resource groups using subscription-scoped Bicep, GitHub OIDC,
read-only PR previews, and a protected production deployment. Existing resource-group
name `rg-security-automation-prod-bicep` is retained in the production parameters.

```text
.github/
  dependabot.yml
  workflows/
    _validate-bicep.yml          # Reusable offline and Azure preflight jobs
    pr-validation.yml           # main PR lint, validation, what-if comment/evidence
    deploy.yml                  # main/manual plan → production approval → deployment
infra/
  bicep/
    bicepconfig.json
    main.bicep                  # Subscription orchestration and outputs
    parameters/
      main.prod.bicepparam      # Native Bicep parameters, not JSON
    modules/
      resourceGroup.bicep       # Subscription-scoped reusable resource group
      automation/README.md      # Reserved for account/group modules in Phase 2
      runbookAssets/README.md   # Reserved for runbooks, schedules and assets
      workers/README.md         # Reserved for networking, VMs and extensions
  rbac/
    preview-role.json
    resource-group-deployer-role.json
runbooks/README.md              # Future versioned PowerShell/Python sources
scripts/
  setup-oidc.sh                 # Administrator bootstrap; never run by CI
  setup-bicep.sh                # Pinned Bicep and minimum Azure CLI check
  validate.sh                   # lint / validate / what-if
  summarize-what-if.py          # Bounded summary and blocking checks
  deploy.sh                    # Synchronous subscription deployment
tests/                         # Failure-handling and preview-policy checks
docs/
  azure-oidc-setup.md            # Executable CLI setup and GitHub settings
  phase-2-architecture.md       # Scope/dependency examples and worker checklist
.bicep-version                 # Reviewed compiler version
```

Start with [OIDC and production setup](docs/azure-oidc-setup.md), then review
[Phase 2 architecture](docs/phase-2-architecture.md). No Azure or GitHub account settings
are changed simply by adding these files. Create the protected `production` environment
before enabling deployment; declaring an environment in YAML does not create approvals.

## Deploy after merging to main

The pipeline is [`.github/workflows/deploy.yml`](.github/workflows/deploy.yml):

1. Merge a PR into `main`. The push event starts Bicep lint/build, Azure template
   validation and subscription what-if using the preview identity.
2. The workflow checks that `production` has required reviewers. It fails if the
   environment is missing, its configuration cannot be read, or no reviewers are set.
3. The deployment waits for approval. In the Actions run, inspect the what-if summary
   and `preview-<run-id>-<attempt>` artifact, then select **Review deployments →
   production → Approve and deploy**. Select **Reject** to stop it.
4. After approval, the job signs in with the production OIDC identity, repeats full
   validation and what-if, and deploys. Failed checks block deployment.

Configure **Settings → Environments → production → Required reviewers** before the
first run. Enable prevent self-review and disable administrator bypass as appropriate,
and restrict deployment branches to `main`. Required-reviewer availability depends on
your repository visibility and GitHub plan; see [GitHub's environment protections](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments).
Protect `main` to require PR merges; otherwise direct pushes also trigger this pipeline.
The existing **Run workflow** option on `main` follows the same checks and approval gate.
Azure variable and federation requirements are listed in the [OIDC setup guide](docs/azure-oidc-setup.md).

To test the pipeline with a small resource, select **Run workflow → branch main →
target smoke-test**. This uses `main.smoke.bicepparam` to create only the empty resource
group `rg-security-automation-cicd-smoke` in `eastus`, with test/governance tags. It uses
the same OIDC identities, validation, what-if and production approval gate as the normal
deployment. Pushes to `main` continue to select the production parameters. Inspect the
preview before approving; a missing approval configuration blocks the test as well.
The test group remains after deployment until explicitly deleted; removing it from the
parameter file does not delete it.

## Local validation

With Azure CLI >= 2.76.0 on PATH:

```bash
bash scripts/setup-bicep.sh
bash scripts/validate.sh lint
python3 -m unittest discover -s tests -v
```

For optional Azure preflight with an appropriately authorized signed-in identity:

```bash
export AZURE_SUBSCRIPTION_ID='your-subscription-id'
export DEPLOYMENT_LOCATION='eastus' # Region for ARM deployment metadata
export DEPLOYMENT_NAME="local-preview-$(date -u +%Y%m%d%H%M%S)"
export VALIDATION_LEVEL='ProviderNoRbac'
az login
bash scripts/validate.sh validate
bash scripts/validate.sh what-if
```

Compiled JSON is written to `.build/bicep/`; evidence is written to `.build/reports/`.
Native `.bicepparam` files compile to JSON before CLI deployment, so `@file` is used only
for the generated JSON parameters. When deploying a native `.bicepparam` directly, use
`--parameters path/to/file.bicepparam` without `@`.

## Adding resource groups and environments

Add entries to `resourceGroups` in `main.prod.bicepparam`. Every entry needs a unique name
and location, and can add `tags`. Global and group tags are merged; `Environment`,
`ManagedBy=bicep`, and `Purpose=SecurityAutomation` are enforced by the orchestrator.
The production parameter interface now uses a typed resource-group array in place of
`rgName` and a top-level `location`; the original deployed resource name is preserved.

Add `main.dev.bicepparam` and a pipeline calling `_validate-bicep.yml` with its parameter
path when introducing another environment. Use separate subscriptions/identities and a
protected deployment environment for each environment that receives write permissions.
Phase 2 resource modules are deliberately reserved, not active: Phase 1 cannot create
Automation Accounts or VMs, and its writer role has no permissions for those services.

Bicep deployments are incremental: omission does not delete a resource group. The preview
blocks reported deletions/unsupported changes, and the writer cannot delete groups.
What-if can include unresolved/ignored resources; inspect its diagnostics and full JSON.
Artifacts and PR summaries must never contain runtime secrets or sensitive runbook assets.
