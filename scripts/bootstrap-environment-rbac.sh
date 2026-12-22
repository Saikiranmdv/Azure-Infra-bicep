#!/usr/bin/env bash
# Administrator-run, one-time setup. Applications/federation are created manually.
# This script creates missing RGs and custom RBAC roles; it creates no app or secret.
set -euo pipefail
trap 'printf "ERROR: environment bootstrap failed at line %s\n" "$LINENO" >&2' ERR
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${SUBSCRIPTION_ID:?Set the target subscription ID.}"
: "${TENANT_ID:?Set the Microsoft Entra tenant ID.}"
: "${PREVIEW_CLIENT_ID:?Set the existing preview application client ID.}"
: "${DEVELOPMENT_CLIENT_ID:?Set the manually created development application client ID.}"
: "${TEST_CLIENT_ID:?Set the manually created test application client ID.}"
: "${PRODUCTION_CLIENT_ID:?Set the existing production application client ID.}"
command -v az >/dev/null
command -v jq >/dev/null
az account set --subscription "$SUBSCRIPTION_ID"
[[ "$(az account show --query tenantId --output tsv)" == "$TENANT_ID" ]] || {
  echo 'The selected subscription belongs to another tenant.' >&2; exit 1;
}
SCOPE="/subscriptions/$SUBSCRIPTION_ID"
BOOTSTRAP_DIR="$(mktemp -d)"
trap 'rm -rf "$BOOTSTRAP_DIR"' EXIT

ensure_role() {
  set -e
  local template="$1" name role_id
  name="$(jq -r .Name "$template") (${SUBSCRIPTION_ID:0:8})"
  jq --arg name "$name" --arg scope "$SCOPE" '.Name=$name | .AssignableScopes=[$scope]' \
    "$template" > "$BOOTSTRAP_DIR/role.json"
  role_id="$(az role definition list --name "$name" --scope "$SCOPE" --query '[0].name' --output tsv)"
  if [[ -n "$role_id" ]]; then
    jq --arg id "$SCOPE/providers/Microsoft.Authorization/roleDefinitions/$role_id" \
      '.Id=$id | .RoleName=.Name' "$BOOTSTRAP_DIR/role.json" > "$BOOTSTRAP_DIR/role-update.json"
    az role definition update --role-definition "@$BOOTSTRAP_DIR/role-update.json" --query name --output tsv
  else
    az role definition create --role-definition "@$BOOTSTRAP_DIR/role.json" --query name --output tsv
  fi
}

ensure_assignment() {
  local principal="$1" role="$2" target_scope="$3" existing attempt
  # --all cannot be combined with --scope. Query this exact scope and principal;
  # no Graph display-name enrichment is needed for an existence check.
  existing="$(az role assignment list --scope "$target_scope" --assignee-object-id "$principal" \
    --fill-principal-name false --fill-role-definition-name false \
    --query "[?ends_with(roleDefinitionId, '/$role')].id | [0]" --output tsv)"
  [[ -z "$existing" ]] || return 0
  for attempt in 1 2 3 4 5; do
    if az role assignment create --assignee-object-id "$principal" \
      --assignee-principal-type ServicePrincipal --role "$role" --scope "$target_scope" --output none; then
      return 0
    fi
    [[ "$attempt" == 5 ]] || sleep 5
  done
  echo "Role assignment did not propagate: $role at $target_scope" >&2
  return 1
}

# Resolve all manually registered identities before changing infrastructure or roles.
PREVIEW_PRINCIPAL="$(az ad sp show --id "$PREVIEW_CLIENT_ID" --query id --output tsv)"
DEV_PRINCIPAL="$(az ad sp show --id "$DEVELOPMENT_CLIENT_ID" --query id --output tsv)"
TEST_PRINCIPAL="$(az ad sp show --id "$TEST_CLIENT_ID" --query id --output tsv)"
PROD_PRINCIPAL="$(az ad sp show --id "$PRODUCTION_CLIENT_ID" --query id --output tsv)"
principals=("$PREVIEW_PRINCIPAL" "$DEV_PRINCIPAL" "$TEST_PRINCIPAL" "$PROD_PRINCIPAL")
for ((left=0; left<${#principals[@]}; left++)); do
  for ((right=left+1; right<${#principals[@]}; right++)); do
    [[ "${principals[left]}" != "${principals[right]}" ]] || {
      echo 'Use separate preview, development, test and production identities.' >&2; exit 1;
    }
  done
done

# Read-only preflight before creating groups or changing role definitions. Runtime
# actions requested by ARM validation may be absent from this provider catalog.
# Reject unsupported literal actions; templates use registered wildcard patterns.
az provider operation show --namespace Microsoft.Automation \
  --query 'resourceTypes[].operations[].name' --output json > "$BOOTSTRAP_DIR/automation-operations.json"
python3 "$ROOT_DIR/scripts/check-rbac-actions.py" "$BOOTSTRAP_DIR/automation-operations.json" \
  "$ROOT_DIR/infra/rbac/preview-role.json" "$ROOT_DIR/infra/rbac/environment-deployer-role.json"

# Validate all targets before any mutation. Groups must remain separate so an
# accidental parameter edit cannot grant two writers access to the same scope.
group_names=()
group_locations=()
for environment in dev test prod; do
  compiled_parameters="$ROOT_DIR/.build/bicep/parameters/main.$environment.json"
  [[ -f "$compiled_parameters" ]] || { echo 'Run scripts/validate.sh lint before bootstrap.' >&2; exit 1; }
  group_name="$(jq -er --arg expected "$environment" \
    '.parameters | select(.environment.value == $expected) | .resourceGroups.value[0].name' "$compiled_parameters")"
  group_location="$(jq -er '.parameters.resourceGroups.value[0].location' "$compiled_parameters")"
  for ((previous=0; previous<${#group_names[@]}; previous++)); do
    existing_group="${group_names[previous]}"
    [[ "$(printf '%s' "$existing_group" | tr '[:upper:]' '[:lower:]')" != "$(printf '%s' "$group_name" | tr '[:upper:]' '[:lower:]')" ]] || {
      echo 'Each environment must use a different resource group.' >&2; exit 1;
    }
  done
  group_names+=("$group_name")
  group_locations+=("$group_location")
done
DEV_GROUP="${group_names[0]}"
TEST_GROUP="${group_names[1]}"
PROD_GROUP="${group_names[2]}"

# Existing groups are not retagged or moved. Precreation permits RG-scoped RBAC.
labels=(dev test prod)
for ((index=0; index<${#labels[@]}; index++)); do
  if [[ "$(az group exists --subscription "$SUBSCRIPTION_ID" --name "${group_names[index]}")" == false ]]; then
    az group create --subscription "$SUBSCRIPTION_ID" --name "${group_names[index]}" --location "${group_locations[index]}" \
      --tags "Environment=${labels[index]}" ManagedBy=bicep Purpose=SecurityAutomation --output none
  fi
done

PREVIEW_ROLE="$(ensure_role "$ROOT_DIR/infra/rbac/preview-role.json")"
ROOT_ROLE="$(ensure_role "$ROOT_DIR/infra/rbac/subscription-deployment-role.json")"
ENV_ROLE="$(ensure_role "$ROOT_DIR/infra/rbac/environment-deployer-role.json")"
ensure_assignment "$PREVIEW_PRINCIPAL" "$PREVIEW_ROLE" "$SCOPE"
ensure_assignment "$DEV_PRINCIPAL" "$ROOT_ROLE" "$SCOPE"
ensure_assignment "$TEST_PRINCIPAL" "$ROOT_ROLE" "$SCOPE"
ensure_assignment "$PROD_PRINCIPAL" "$ROOT_ROLE" "$SCOPE"
ensure_assignment "$DEV_PRINCIPAL" "$ENV_ROLE" "$SCOPE/resourceGroups/$DEV_GROUP"
ensure_assignment "$TEST_PRINCIPAL" "$ENV_ROLE" "$SCOPE/resourceGroups/$TEST_GROUP"
ensure_assignment "$PROD_PRINCIPAL" "$ENV_ROLE" "$SCOPE/resourceGroups/$PROD_GROUP"
printf 'Environment RGs and RBAC are ready. Existing broader assignments were not revoked.\n'
