# Runbook assets

`runtimeEnvironments.bicep` deploys versioned runtimes from `runbooks/manifest.json`
after the Automation Account exists. It consumes the account name, location and tags.

Runbook metadata and source content are owned by `scripts/runbooks.py`, which uploads
local files through the authenticated ARM API after infrastructure deployment. Do not
also deploy the same runbook resource from Bicep: competing writers can reset drafts.

Future modules here can manage schedules, job schedules and non-secret variables.
Keep credentials in Key Vault or protected Automation assets, never deployment outputs.
