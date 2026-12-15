#!/usr/bin/env bash
# Shared environment loader for the cluster MCP hub scripts.

set -euo pipefail

SC_REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${SC_MCP_ENV_FILE:-$SC_REPO_ROOT/.mcp.env}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "ERROR: MCP environment file not found: $ENV_FILE" >&2
  exit 2
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

require_env() {
  local var
  for var in "$@"; do
    if [[ -z "${!var:-}" ]]; then
      echo "ERROR: missing required env var $var in $ENV_FILE" >&2
      exit 2
    fi
  done
}

export SC_REPO_ROOT ENV_FILE
