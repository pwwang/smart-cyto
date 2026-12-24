#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'USAGE'
Usage: entry-agent.sh [mode] [args...]

Modes:
  agent [args...]   Start the LangGraph agent server (default)
                    Host/port: SC_AGENT_HOST (0.0.0.0), SC_AGENT_PORT (8123)
                    Jobs/worker: SC_AGENT_JOBS_PER_WORKER (4)
  hub [args...]     Start the shared MCP hub server
                    Host/port: SC_MCP_BIND_HOST (0.0.0.0), SC_MCP_BIND_PORT (8900)
  token [args...]   Manage MCP bearer tokens (python -m src.mcp_token)
  help, -h, --help  Show this help message and exit
  <command>         Execute an arbitrary command inside the container environment

Examples:
  docker run --rm -p 8123:8123 -v /path/to/state:/data/state -v /path/to/work:/workdir \
    -e SC_LLM_MODEL=... -e SC_LLM_API_KEY=... \
    justold/smart-cyto-agent:<tag> agent

  docker run --rm -p 8900:8900 -v /path/to/state:/data/state -v /path/to/work:/workdir \
    justold/smart-cyto-agent:<tag> hub

  docker run --rm -v /path/to/state:/data/state \
    justold/smart-cyto-agent:<tag> token issue alice
USAGE
}

if [[ $# -gt 0 ]]; then
    case "$1" in
        help|-h|--help)
            usage
            exit 0
            ;;
    esac
fi

cd /smart-cyto/agent

if [[ $# -eq 0 ]]; then
    exec langgraph dev \
        --host "${SC_AGENT_HOST:-0.0.0.0}" \
        --port "${SC_AGENT_PORT:-8123}" \
        --no-browser \
        --no-reload \
        --n-jobs-per-worker "${SC_AGENT_JOBS_PER_WORKER:-4}"
fi

mode="$1"
case "$mode" in
    agent)
        shift
        exec langgraph dev \
            --host "${SC_AGENT_HOST:-0.0.0.0}" \
            --port "${SC_AGENT_PORT:-8123}" \
            --no-browser \
            --no-reload \
            --n-jobs-per-worker "${SC_AGENT_JOBS_PER_WORKER:-4}" \
            "$@"
        ;;
    hub)
        shift
        export __MCP_SERVER=1
        exec python -m src.mcp_hub \
            --host "${SC_MCP_BIND_HOST:-0.0.0.0}" \
            --port "${SC_MCP_BIND_PORT:-8900}" \
            "$@"
        ;;
    token)
        shift
        exec python -m src.mcp_token "$@"
        ;;
    *)
        exec "$@"
        ;;
esac
