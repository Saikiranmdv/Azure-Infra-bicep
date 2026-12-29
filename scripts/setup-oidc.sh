#!/usr/bin/env bash
# Administrator-run bootstrap only. Never run this with a PR/deployment identity.
# Reuses exact app/role/credential names; no passwords or certificates are created.
set -euo pipefail
trap 'printf "ERROR: OIDC bootstrap failed at line %s\n" "$LINENO" >&2' ERR
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
: "${TENANT_ID:?Set the Microsoft Entra tenant ID.}"
: "${SUBSCRIPTION_ID:?Set the target subscription ID.}"
: "${REPO_OWNER:?Set the GitHub organization or user.}"
: "${REPO_NAME:?Set the GitHub repository name.}"
# Explicit because new/renamed GitHub repositories can use immutable owner/repo IDs.
: "${OIDC_SUBJECT_PREFIX:?Set the exact repo subject prefix; see docs/azure-oidc-setup.md.}"
command -v az >/dev/null || { echo 'Azure CLI is required.' >&2; exit 1; }
command -v jq >/dev/null || { echo 'jq is required.' >&2; exit 1; }
[[ "$REPO_OWNER" =~ ^[A-Za-z0-9_.-]+$ && "$REPO_NAME" =~ ^[A-Za-z0-9_.-]+$ ]] || {
  echo 'Invalid GitHub owner or repository name.' >&2; exit 1;
}
az account set --subscription "$SUBSCRIPTION_ID"
ACTIVE_TENANT="$(az account show --query tenantId --output tsv)"
[[ "$ACTIVE_TENANT" == "$TENANT_ID" ]] || { echo 'Wrong tenant; run az login --tenant TENANT_ID.' >&2; exit 1; }
SCOPE="/subscriptions/$SUBSCRIPTION_ID"
BOOTSTRAP_DIR="$(mktemp -d)"
trap 'rm -rf "$BOOTSTRAP_DIR"' EXIT

ensure_app() {
  set -e
  local display_name="$1" matches count app_id
  matches="$(az ad app list --filter "displayName eq '$display_name'" --all --output json)"
  count="$(jq 'length' <<< "$matches")"
  if [[ "$count" == 0 ]]; then
    app_id="$(az ad app create --display-name "$display_name" --query appId --output tsv)"
  elif [[ "$count" == 1 ]]; then
    app_id="$(jq -r '.[0].appId' <<< "$matches")"
  else
    echo "Multiple apps named $display_name; resolve ambiguity before proceeding." >&2; return 1
  fi
  printf '%s\n' "$app_id"
}

ensure_sp() {
  set -e
  local app_id="$1" existing
  existing="$(az ad sp list --filter "appId eq '$app_id'" --query '[0].id' --output tsv)"
  if [[ -n "$existing" ]]; then
    printf '%s\n' "$existing"
  else
    az ad sp create --id "$app_id" --query id --output tsv
  fi
}

ensure_federation() {
  local app_id="$1" name="$2" subject="$3" credential_id
  jq -n --arg name "$name" --arg subject "$subject" '{
    name: $name,
    issuer: "https://token.actions.githubusercontent.com",
    subject: $subject,
    audiences: ["api://AzureADTokenExchange"]
  }' > "$BOOTSTRAP_DIR/federation.json"
  credential_id="$(az ad app federated-credential list --id "$app_id" --query "[?name=='$name'].id | [0]" --output tsv)"
  if [[ -n "$credential_id" ]]; then
    az ad app federated-credential update --id "$app_id" --federated-credential-id "$credential_id" \
      --parameters "@$BOOTSTRAP_DIR/federation.json" --output none
  else
    az ad app federated-credential create --id "$app_id" \
      --parameters "@$BOOTSTRAP_DIR/federation.json" --output none
  fi
}

ensure_role() {
  set -e
  local template="$1" role_name="$2" role_id
  jq --arg scope "$SCOPE" --arg name "$role_name" '.Name = $name | .AssignableScopes = [$scope]' \
    "$template" > "$BOOTSTRAP_DIR/role.json"
  role_id="$(az role definition list --name "$role_name" --scope "$SCOPE" --query '[0].name' --output tsv)"
  if [[ -n "$role_id" ]]; then
    jq --arg id "$SCOPE/providers/Microsoft.Authorization/roleDefinitions/$role_id" \
      --arg name "$role_name" '.Id = $id | .RoleName = $name' \
      "$BOOTSTRAP_DIR/role.json" > "$BOOTSTRAP_DIR/role-update.json"
    az role definition update --role-definition "@$BOOTSTRAP_DIR/role-update.json" --query name --output tsv
  else
    az role definition create --role-definition "@$BOOTSTRAP_DIR/role.json" --query name --output tsv
  fi
}

ensure_assignment() {
  local principal_id="$1" role_id="$2" assignment_id attempt
  assignment_id="$(az role assignment list --scope "$SCOPE" --assignee-object-id "$principal_id" \
    --fill-principal-name false --fill-role-definition-name false \
    --query "[?ends_with(roleDefinitionId, '/$role_id')].id | [0]" --output tsv)"
  [[ -z "$assignment_id" ]] || return 0
  # New service principals and roles can need time to propagate. Retry a bounded number
  # of times and fail the bootstrap if Azure still rejects the assignment.
  for attempt in 1 2 3 4 5; do
    if az role assignment create --assignee-object-id "$principal_id" \
      --assignee-principal-type ServicePrincipal --role "$role_id" --scope "$SCOPE" --output none; then
      return 0
    fi
    sleep "$((attempt * 5))"
  done
  echo "Could not assign role $role_id to $principal_id." >&2
  return 1
}

APP_PREFIX="gh-${REPO_OWNER}-${REPO_NAME}"
PREVIEW_APP_ID="$(ensure_app "${APP_PREFIX}-preview")"
DEPLOY_APP_ID="$(ensure_app "${APP_PREFIX}-production")"
PREVIEW_SP_ID="$(ensure_sp "$PREVIEW_APP_ID")"
DEPLOY_SP_ID="$(ensure_sp "$DEPLOY_APP_ID")"

# main is used by the pre-approval plan job, which does not reference an environment.
ensure_federation "$PREVIEW_APP_ID" github-main "${OIDC_SUBJECT_PREFIX}:ref:refs/heads/main"
ensure_federation "$PREVIEW_APP_ID" github-pull-request "${OIDC_SUBJECT_PREFIX}:pull_request"
# The writer trusts ONLY the protected environment; main alone cannot get writer access.
ensure_federation "$DEPLOY_APP_ID" github-production "${OIDC_SUBJECT_PREFIX}:environment:production"

# Optional future nonproduction branch/environment trusts use only the preview identity.
if [[ -n "${NONPROD_BRANCH:-}" ]]; then
  ensure_federation "$PREVIEW_APP_ID" github-nonprod-branch "${OIDC_SUBJECT_PREFIX}:ref:refs/heads/${NONPROD_BRANCH}"
fi
if [[ -n "${NONPROD_ENVIRONMENT:-}" ]]; then
  ensure_federation "$PREVIEW_APP_ID" github-nonprod-environment "${OIDC_SUBJECT_PREFIX}:environment:${NONPROD_ENVIRONMENT//:/%3A}"
fi

ROLE_SUFFIX="${REPO_OWNER}-${REPO_NAME}-${SUBSCRIPTION_ID:0:8}"
PREVIEW_ROLE_ID="$(ensure_role "$ROOT_DIR/infra/rbac/preview-role.json" "Foundation Preview $ROLE_SUFFIX")"
DEPLOY_ROLE_ID="$(ensure_role "$ROOT_DIR/infra/rbac/resource-group-deployer-role.json" "Foundation RG Deployer $ROLE_SUFFIX")"
ensure_assignment "$PREVIEW_SP_ID" "$PREVIEW_ROLE_ID"
ensure_assignment "$DEPLOY_SP_ID" "$DEPLOY_ROLE_ID"

printf '\nGitHub repository variables:\nAZURE_PREVIEW_CLIENT_ID=%s\nAZURE_TENANT_ID=%s\nAZURE_SUBSCRIPTION_ID=%s\n' \
  "$PREVIEW_APP_ID" "$TENANT_ID" "$SUBSCRIPTION_ID"
printf '\nGitHub production environment variable:\nAZURE_CLIENT_ID=%s\n' "$DEPLOY_APP_ID"
printf '\nThese IDs are not secrets. Configure GitHub production protection rules before enabling deployment.\n'
