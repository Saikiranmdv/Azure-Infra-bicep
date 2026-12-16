#!/usr/bin/env bash
# Used by both environments after their preflight (and production approval gate).
set -euo pipefail
trap 'printf "ERROR: deployment failed at line %s\n" "$LINENO" >&2' ERR
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
: "${AZURE_SUBSCRIPTION_ID:?Set AZURE_SUBSCRIPTION_ID.}"
: "${DEPLOYMENT_LOCATION:?Set DEPLOYMENT_LOCATION.}"
: "${DEPLOYMENT_NAME:?Set DEPLOYMENT_NAME.}"
PARAMETER_FILE="${PARAMETER_FILE:-infra/bicep/parameters/main.prod.bicepparam}"
compiled_parameters=".build/bicep/${PARAMETER_FILE#infra/bicep/}"
compiled_parameters="${compiled_parameters%.bicepparam}.json"
# Enforce full permission checks even if a local caller set a weaker validation level.
export VALIDATION_LEVEL=Provider
bash scripts/validate.sh validate
bash scripts/validate.sh what-if
az deployment sub create \
  --subscription "$AZURE_SUBSCRIPTION_ID" \
  --name "$DEPLOYMENT_NAME" \
  --location "$DEPLOYMENT_LOCATION" \
  --template-file .build/bicep/main.json \
  --parameters "@$compiled_parameters" \
  --validation-level Provider \
  --only-show-errors --output json > .build/reports/deployment.json
python3 - <<'PY'
import json
from pathlib import Path
result = json.loads(Path('.build/reports/deployment.json').read_text())
state = result.get('properties', {}).get('provisioningState')
if state != 'Succeeded':
    raise SystemExit(f'Deployment did not succeed: {state!r}')
print('Subscription deployment succeeded.')
PY
