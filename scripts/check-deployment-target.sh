#!/usr/bin/env bash
# Keep branch, GitHub environment, and parameter file aligned before requesting OIDC.
set -euo pipefail
DEPLOYMENT_ENVIRONMENT="${1:?Pass the deployment environment.}"
PARAMETER_PATH="${2:?Pass the parameter path.}"
BRANCH_REF="${3:?Pass the Git branch ref.}"

case "$DEPLOYMENT_ENVIRONMENT" in
  development)
    EXPECTED_REF='refs/heads/dev'
    EXPECTED_PARAMETERS='infra/bicep/parameters/main.dev.bicepparam'
    EXPECTED_ENVIRONMENT='dev'
    ;;
  test)
    EXPECTED_REF='refs/heads/test'
    EXPECTED_PARAMETERS='infra/bicep/parameters/main.test.bicepparam'
    EXPECTED_ENVIRONMENT='test'
    ;;
  production)
    EXPECTED_REF='refs/heads/main'
    EXPECTED_PARAMETERS='infra/bicep/parameters/main.prod.bicepparam'
    EXPECTED_ENVIRONMENT='prod'
    ;;
  *) echo "Unsupported deployment environment: $DEPLOYMENT_ENVIRONMENT" >&2; exit 1 ;;
esac

# Feature branches created from test use the same scoped test environment. Keep
# exactly one feature-name segment, matching the GitHub environment branch policy.
if [[ "$DEPLOYMENT_ENVIRONMENT" == test && "$BRANCH_REF" =~ ^refs/heads/feature/test/[^/]+$ ]]; then
  EXPECTED_REF="$BRANCH_REF"
fi

if [[ "$BRANCH_REF" != "$EXPECTED_REF" || "$PARAMETER_PATH" != "$EXPECTED_PARAMETERS" ]]; then
  echo "Refusing deployment: $DEPLOYMENT_ENVIRONMENT requires $EXPECTED_REF and $EXPECTED_PARAMETERS." >&2
  exit 1
fi

python3 - "$PARAMETER_PATH" "$EXPECTED_ENVIRONMENT" <<'PY'
import json
from pathlib import Path
import sys
path = Path('.build/bicep') / Path(sys.argv[1]).relative_to('infra/bicep').with_suffix('.json')
actual = json.loads(path.read_text())['parameters']['environment']['value']
if actual != sys.argv[2]:
    sys.exit(f'Refusing deployment: compiled environment {actual!r} does not match {sys.argv[2]!r}.')
print(f'Deployment target verified: {sys.argv[2]}')
PY
