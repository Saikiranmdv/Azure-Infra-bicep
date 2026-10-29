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
