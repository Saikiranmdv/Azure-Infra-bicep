# Azure Automation operation catalog

`automation-operations.json` records the public operation names returned on 2026-12-17:

```bash
az provider operation show --namespace Microsoft.Automation \
  --query 'resourceTypes[].operations[].name' --output json
```

It deliberately has no explicit `runtimeEnvironments` operations: Azure rejects those
literal custom-role entries even though runtime authorization requests them. Tests and
offline CI use this snapshot to catch that distinction. The administrator bootstrap
queries and checks the live catalog before any group/role mutations. Refresh this
snapshot after reviewing provider changes; do not add invented operation names.
