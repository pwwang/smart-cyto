#!/usr/bin/env bash
# Run the shared MCP hub inside a Slurm allocation (optional wrapper).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=sc-env.sh
source "$SCRIPT_DIR/sc-env.sh"

require_env SC_MCP_BIND_HOST SC_MCP_BIND_PORT SC_REMOTE_PYTHON SC_REMOTE_AGENT_DIR

export __MCP_SERVER=1
export SC_MCP_ENV_FILE="$ENV_FILE"
cd "$SC_REMOTE_AGENT_DIR"
exec "$SC_REMOTE_PYTHON" -m src.mcp_hub \
  --host "$SC_MCP_BIND_HOST" --port "$SC_MCP_BIND_PORT"
