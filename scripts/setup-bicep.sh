#!/usr/bin/env bash
# Ubuntu hosted runners already include Azure CLI and Python 3.
set -euo pipefail
trap 'printf "ERROR: toolchain setup failed at line %s\n" "$LINENO" >&2' ERR
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
command -v az >/dev/null || { echo 'Azure CLI is required.' >&2; exit 1; }
command -v python3 >/dev/null || { echo 'Python 3 is required.' >&2; exit 1; }
AZ_CLI_VERSION="$(az version --query '"azure-cli"' --output tsv)"
python3 - "$AZ_CLI_VERSION" <<'PY'
import sys
if tuple(map(int, sys.argv[1].split('.'))) < (2, 76, 0):
    sys.exit('Azure CLI >= 2.76.0 is required for ProviderNoRbac validation.')
PY
az bicep install --version "$(tr -d '\r\n' < "$ROOT_DIR/.bicep-version")"
az bicep version
