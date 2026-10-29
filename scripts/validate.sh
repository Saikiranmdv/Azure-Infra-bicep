#!/usr/bin/env bash
# Local checks require no login. Cloud checks always propagate failures.
set -euo pipefail
trap 'printf "ERROR: validation failed at line %s\n" "$LINENO" >&2' ERR
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
MODE="${1:-lint}"
PARAMETER_FILE="${PARAMETER_FILE:-infra/bicep/parameters/main.prod.bicepparam}"
BUILD_DIR="$ROOT_DIR/.build/bicep"
REPORT_DIR="$ROOT_DIR/.build/reports"
command -v az >/dev/null || { echo 'Azure CLI is required; add az to PATH.' >&2; exit 1; }
case "$MODE" in
  lint)
    az bicep version
    # Include future modules that are not yet referenced by main.
    while IFS= read -r -d '' template; do
      relative="${template#infra/bicep/}"
      destination="$BUILD_DIR/${relative%.bicep}.json"
      mkdir -p "$(dirname "$destination")"
      az bicep lint --file "$template"
      az bicep build --file "$template" --outfile "$destination"
    done < <(find infra/bicep -type f -name '*.bicep' -print0)
    while IFS= read -r -d '' parameters; do
      relative="${parameters#infra/bicep/}"
      destination="$BUILD_DIR/${relative%.bicepparam}.json"
      mkdir -p "$(dirname "$destination")"
      az bicep build-params --file "$parameters" --outfile "$destination"
    done < <(find infra/bicep/parameters -type f -name '*.bicepparam' -print0)
    echo 'Bicep lint, module compilation, and parameter compilation succeeded.'
    ;;
  validate|what-if)
    : "${AZURE_SUBSCRIPTION_ID:?Set AZURE_SUBSCRIPTION_ID explicitly.}"
    : "${DEPLOYMENT_LOCATION:?Set the region used to store deployment metadata.}"
    : "${DEPLOYMENT_NAME:?Set a unique ARM deployment name.}"
    [[ -f "$BUILD_DIR/main.json" ]] || { echo 'Run validate.sh lint first.' >&2; exit 1; }
    compiled_parameters="$BUILD_DIR/${PARAMETER_FILE#infra/bicep/}"
    compiled_parameters="${compiled_parameters%.bicepparam}.json"
    [[ -f "$compiled_parameters" ]] || { echo "Missing compiled parameters: $compiled_parameters" >&2; exit 1; }
    az account show --subscription "$AZURE_SUBSCRIPTION_ID" --output none
    mkdir -p "$REPORT_DIR"
    arguments=(
      --subscription "$AZURE_SUBSCRIPTION_ID"
      --name "$DEPLOYMENT_NAME"
      --location "$DEPLOYMENT_LOCATION"
      --template-file "$BUILD_DIR/main.json"
      --parameters "@$compiled_parameters"
      --validation-level "${VALIDATION_LEVEL:-ProviderNoRbac}"
      --only-show-errors --output json
    )
    if [[ "$MODE" == validate ]]; then
      az deployment sub validate "${arguments[@]}" > "$REPORT_DIR/validation.json"
    else
      # A failed refresh must not leave a previous successful preview behind.
      rm -f "$REPORT_DIR/what-if.md"
      az deployment sub what-if "${arguments[@]}" --no-pretty-print > "$REPORT_DIR/what-if.json"
      python3 scripts/summarize-what-if.py "$REPORT_DIR/what-if.json" "$REPORT_DIR/what-if.md"
    fi
    ;;
  *) echo 'Usage: bash scripts/validate.sh [lint|validate|what-if]' >&2; exit 2 ;;
esac
