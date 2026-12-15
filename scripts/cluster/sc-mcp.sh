#!/usr/bin/env bash
# Lifecycle and token management for the shared MCP hub.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=sc-env.sh
source "$SCRIPT_DIR/sc-env.sh"

usage() {
  cat >&2 <<'USAGE'
Usage: sc-mcp.sh <command> [args...]

Commands:
  start                          Start the shared MCP hub in the background
  stop                           Stop the hub process
  restart                        Stop then start the hub
  status                         Show hub health and exit non-zero if unhealthy
  token <issue|revoke|list> ...  Manage per-account bearer tokens
USAGE
  exit 2
}

hub_pid_file() {
  printf '%s/hub.pid' "$SC_REMOTE_STATE_DIR"
}

pid_alive() {
  local pid="$1"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

read_pid() {
  local pidfile
  pidfile="$(hub_pid_file)"
  [[ -f "$pidfile" ]] || return 1
  tr -d '[:space:]' < "$pidfile"
}

health_url() {
  local host="$SC_MCP_BIND_HOST"
  if [[ "$host" == "0.0.0.0" || "$host" == "::" ]]; then
    host="127.0.0.1"
  fi
  printf 'http://%s:%s/health' "$host" "$SC_MCP_BIND_PORT"
}

curl_health() {
  local url
  url="$(health_url)"
  if [[ -n "${SC_INTERNAL_TOKEN:-}" ]]; then
    curl -fsS --max-time 5 -H "x-sc-admin-token: $SC_INTERNAL_TOKEN" "$url"
  else
    curl -fsS --max-time 5 "$url"
  fi
}

start_hub() {
  require_env SC_MCP_BIND_HOST SC_MCP_BIND_PORT SC_MCP_WORKING_DIRECTORY \
    SC_REMOTE_STATE_DIR SC_REMOTE_AGENT_DIR SC_REMOTE_PYTHON

  mkdir -p "$SC_REMOTE_STATE_DIR" "$SC_MCP_WORKING_DIRECTORY"
  local pidfile existing_pid pid body
  pidfile="$(hub_pid_file)"
  if existing_pid="$(read_pid 2>/dev/null)" && pid_alive "$existing_pid"; then
    echo "ERROR: hub already running (pid $existing_pid)" >&2
    exit 1
  fi
  rm -f "$pidfile"

  (
    cd "$SC_REMOTE_AGENT_DIR"
    __MCP_SERVER=1 SC_MCP_ENV_FILE="$ENV_FILE" \
      setsid nohup "$SC_REMOTE_PYTHON" -m src.mcp_hub \
        --host "$SC_MCP_BIND_HOST" --port "$SC_MCP_BIND_PORT" \
        > "$SC_REMOTE_STATE_DIR/hub.log" 2>&1 < /dev/null &
    echo $! > "$pidfile"
  )

  pid="$(cat "$pidfile")"
  echo "started hub pid=$pid; waiting for /health ..."
  local deadline=$((SECONDS + 60))
  while (( SECONDS < deadline )); do
    if ! pid_alive "$pid"; then
      echo "ERROR: hub process $pid exited during startup; log tail:" >&2
      tail -n 30 "$SC_REMOTE_STATE_DIR/hub.log" >&2 || true
      rm -f "$pidfile"
      exit 1
    fi
    if body="$(curl_health 2>/dev/null)"; then
      echo "$body"
      return 0
    fi
    sleep 0.5
  done
  echo "ERROR: hub did not answer /health within 60s; log tail:" >&2
  tail -n 30 "$SC_REMOTE_STATE_DIR/hub.log" >&2 || true
  exit 1
}

stop_hub() {
  require_env SC_REMOTE_STATE_DIR
  local pidfile pid deadline
  pidfile="$(hub_pid_file)"
  if ! pid="$(read_pid 2>/dev/null)"; then
    echo "hub is not running (no $pidfile)"
    return 0
  fi
  if ! pid_alive "$pid"; then
    rm -f "$pidfile"
    echo "hub is not running (removed stale $pidfile)"
    return 0
  fi
  kill -TERM "$pid" 2>/dev/null || true
  deadline=$((SECONDS + 10))
  while pid_alive "$pid" && (( SECONDS < deadline )); do
    sleep 0.5
  done
  if pid_alive "$pid"; then
    kill -KILL "$pid" 2>/dev/null || true
    sleep 0.2
  fi
  rm -f "$pidfile"
  echo "stopped hub pid=$pid"
}

status_hub() {
  require_env SC_MCP_BIND_HOST SC_MCP_BIND_PORT SC_REMOTE_STATE_DIR
  local pid body ok=0
  if pid="$(read_pid 2>/dev/null)" && pid_alive "$pid"; then
    echo "process: running (pid $pid)"
  else
    echo "process: not running"
    ok=1
  fi
  if body="$(curl_health 2>/dev/null)"; then
    echo "health: $body"
  else
    echo "health: unreachable at $(health_url)"
    ok=1
  fi
  return "$ok"
}

token_cmd() {
  require_env SC_REMOTE_AGENT_DIR SC_REMOTE_PYTHON
  (
    cd "$SC_REMOTE_AGENT_DIR"
    __MCP_SERVER=1 SC_MCP_ENV_FILE="$ENV_FILE" \
      "$SC_REMOTE_PYTHON" -m src.mcp_token "$@"
  )
}

[[ $# -ge 1 ]] || usage
cmd="$1"
shift

case "$cmd" in
  start)
    [[ $# -eq 0 ]] || usage
    start_hub
    ;;
  stop)
    [[ $# -eq 0 ]] || usage
    stop_hub
    ;;
  restart)
    [[ $# -eq 0 ]] || usage
    stop_hub
    start_hub
    ;;
  status)
    [[ $# -eq 0 ]] || usage
    status_hub
    ;;
  token)
    [[ $# -ge 1 ]] || usage
    case "$1" in
      issue|revoke|list) ;;
      *) usage ;;
    esac
    token_cmd "$@"
    ;;
  *)
    usage
    ;;
esac
