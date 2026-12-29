# Automation modules

`automationAccount.bicep` creates a Basic Automation Account with a system-assigned
managed identity, local authentication disabled and public network access disabled.
It exposes name, resource ID and identity principal ID. Runtime permissions are not
granted automatically. Dev and production use the same module with different names,
groups and tags.

Runtime infrastructure lives in `../runbookAssets/`; versioned source publishing is
handled by `scripts/runbooks.py` after infrastructure deployment. Hybrid Worker groups,
private endpoints and DNS remain future modules. Add private connectivity before using
the account's worker/webhook endpoints.
