# Versioned runbook sources

`manifest.json` is the allowlist of runbooks to publish and their runtime definitions.
Develop sources from `dev`, then apply the selected tested feature on a separate
`feature/test/<name>` branch created from `test`. Merge it back into `test` before
promoting test → main. Account and resource-group names come from the selected
infrastructure parameters and successful deployment outputs.
Keep environment-specific resource names out of scripts; pass them as runbook parameters.

```text
runbooks/
  manifest.json
  powershell/Get-AutomationDeploymentInfo.ps1
  python/                     # Add when a Python runbook is needed
scripts/
  runbooks.py                 # Offline validation / authenticated ARM publishing
  test-runbooks.ps1           # PowerShell syntax and harmless example tests
tests/test_runbooks.py         # Publisher, target isolation and failure tests
```

## Add or update a runbook

1. Create a feature branch from `dev` and add a UTF-8 `.ps1` under `powershell/` or
   `.py` under `python/`. Every source under those folders must be registered.
2. Add an entry to `manifest.json` with a unique name, relative source path, description
   and `runtimeEnvironment` name. Start with `PowerShell-74` for PowerShell scripts.
   For Python, add a runtime with language `Python`, version `3.10`, `defaultPackages: {}`,
   and give the runbook that runtime name. Names are case insensitive and must be unique.
3. Run the offline checks below and add behavioral tests for your automation. Validation
   parses sources without executing them; the PowerShell helper additionally runs only
   the known harmless example locally. It starts no Azure jobs.
4. Open a feature → dev PR. Review the script diff, runtime changes, test results,
   runbook source summary and infrastructure what-if. The source report is an inventory
   and SHA-256 fingerprint, not a comparison against Azure's currently published code.
5. Merge into `dev`. After infrastructure succeeds, the same environment job uploads
   each registered source as a draft, publishes it, then verifies its runtime, published
   state and content hash. Inspect the dev account, then apply the selected changes to
   `feature/test/<name>` from `test`. Each push deploys/publishes to the shared test account.
   After validation, merge that feature into `test` and wait for its final deployment
   before opening test → main.
6. Production uses the same publisher inside the existing `production` approval gate.
   Review both the promotion PR code and the workflow evidence before approving.

```bash
python3 scripts/runbooks.py validate
pwsh -NoProfile -File scripts/test-runbooks.ps1
python3 -m unittest discover -s tests -v
```

The initial `Get-AutomationDeploymentInfo` example returns runtime information only and
requires no Azure or network access. To test it in Azure after publication, start it
manually with `Environment=dev`, `Environment=test` or `Environment=prod` in the appropriate account.
Deployment never starts a runbook, creates a schedule or grants runtime access to targets.

## Runtimes, authentication and permissions

Bicep manages runtime infrastructure from the same manifest via
`infra/bicep/modules/runbookAssets/runtimeEnvironments.bicep`. The publisher owns runbook
metadata and content; do not also declare the same runbooks in a Bicep module. This
avoids two writers resetting each other's draft/published state.

The initial PowerShell 7.4 runtime needs no additional packages. Pin supported default
packages such as `Az` to explicit `major.minor.patch` versions in `defaultPackages` when
needed. Custom PowerShell modules and Python packages need additional runtime package
infrastructure and dependency tests before a runbook can use them. Hybrid Workers also
need their own installed runtime/modules, network connectivity and execution identity.

Publishing uses the environment's existing OIDC Azure CLI login and the ARM API. No
secrets, public source URLs, storage SAS tokens, PATs, Python packages or Azure CLI
extensions are required. This publisher targets Azure public cloud.

When setting up the repository or changing its reviewed role definitions, run
`scripts/bootstrap-environment-rbac.sh` as an administrator, following the
[SETUP.md administrator command block](../SETUP.md#5-run-administrator-bootstrap). It updates the
preview role with runtime read access and the environment deployment role with runtime
read/write, runbook read/write, draft upload, publish and operation status read permissions.
Account read/write permissions alone do not authorize child runtime resources.
Assignments stay scoped to each of the three writers' own resource groups.
No job execution, schedule management, resource deletion or target permissions are added.
Review any inherited/legacy broader roles separately.

Azure's custom-role operation catalog currently omits explicit runtime actions. Use
whole-segment `automationAccounts/*/read` and `/write` patterns. Literal runtime actions
and partial wildcards such as `r*` are rejected by Azure. Both roles exclude unrelated
categories and draft test jobs. Bootstrap checks syntax, registered actions and effective
permissions before changing resources or roles. See the root README for scope/tradeoffs.

Execution permissions belong to the Automation Account/Hybrid Worker identity, independently
of the publishing identity. Keep credentials in Key Vault or protected Automation assets,
not source code, manifest entries, logs or workflow artifacts. Require review of code
changes because published code can use the execution identity's permissions when run.

## Evidence and recovery

The preflight summary and `runbooks-source-<run>-<attempt>` artifact record source paths,
runtime names, commit and normalized UTF-8 text SHA-256 hashes. Deployment artifacts also
contain `runbooks-publish.json`/`.md` with each runbook's last publication stage. BOM and
CRLF differences are normalized for verification; all other source text must match.
Both asynchronous upload and publication must complete before success is reported.

Publication is sequential and is not a transaction. If a later runbook fails, earlier
ones may already be published. Inspect the retained evidence, fix the failure and rerun
the workflow. Infrastructure can succeed while publication fails; reruns update the same
resources. To restore older code, revert it through a reviewed PR and promote again.

Removing an entry stops managing it; it does not delete the Azure runbook or disable an
existing schedule. Handle decommissioning explicitly. Portal edits to listed runbooks
are overwritten on the next successful deployment. Existing schedules invoke the newly
published version on their next run, even though this pipeline never starts jobs.

References: [runbook management](https://learn.microsoft.com/en-us/azure/automation/manage-runbooks),
[runtime infrastructure](https://learn.microsoft.com/en-us/azure/templates/microsoft.automation/2024-10-23/automationaccounts/runtimeenvironments),
[draft content upload](https://learn.microsoft.com/en-us/rest/api/automation/runbook-draft/replace-content?view=rest-automation-2024-10-23),
[publication API](https://learn.microsoft.com/en-us/rest/api/automation/runbook/publish?view=rest-automation-2024-10-23).
