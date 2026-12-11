#!/usr/bin/env bash
# Runs the Smart-Cyto e2e scenario suite against the real session store on an isolated port.
set -uo pipefail

SUITE_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$SUITE_DIR/../.." && pwd)"
PORT="${E2E_PORT:-8125}"
TMP_DIR="${E2E_TMP_DIR:-/tmp/smart-cyto-e2e}"
OUT="${E2E_OUT_DIR:-$TMP_DIR/results}"
mkdir -p "$TMP_DIR" "$OUT"

[ -d "$HOME/miniconda3/bin" ] && export PATH="$HOME/miniconda3/bin:$PATH"

cd "$REPO"
if [ ! -f "$REPO/.env" ]; then
  echo "Missing $REPO/.env" >&2
  exit 1
fi

port_in_use() {
  ss -ltnH 2>/dev/null | awk '{print $4}' | grep -q ":$1$"
}

# Two LangGraph servers on one SQLite checkpoint DB fail with "database is locked".
# Refuse to share the dev stack's default DB root; an isolated root is fine.
WORKDIR="$(realpath -m "${SC_WORKING_DIRECTORY:-$HOME/.smart-cyto}")"
DEFAULT_WORKDIR="$(realpath -m "$HOME/.smart-cyto")"
DEV_PORT="${SC_DEV_PORT:-8123}"
if [ "$WORKDIR" = "$DEFAULT_WORKDIR" ] && port_in_use "$DEV_PORT"; then
  echo "Another Smart-Cyto server appears to be running (port $DEV_PORT) and shares $WORKDIR;" >&2
  echo "runs will fail with 'database is locked'. Stop it, or set SC_WORKING_DIRECTORY to a separate" >&2
  echo "directory for the suite." >&2
  exit 1
fi

# A langgraph server stuck in startup ignores SIGTERM; force it.
pkill -KILL -f "langgraph dev --config langgraph.e2e.json" 2>/dev/null || true
sleep 2

if port_in_use "$PORT"; then
  echo "E2E_PORT $PORT is already in use; refusing to start. Stop the other listener or set E2E_PORT." >&2
  exit 1
fi

# Start from the repo's .env and override only the suite-scoped pins.
grep -Ev '^(SC_AGENT_URL|SC_AUTH_MODE|SC_MCP_WORKING_DIRECTORY|SC_WORKING_DIRECTORY)=' "$REPO/.env" > "$TMP_DIR/lg.env"
cat >> "$TMP_DIR/lg.env" <<EOF
SC_MCP_WORKING_DIRECTORY=$REPO/workdir
SC_WORKING_DIRECTORY=${SC_WORKING_DIRECTORY:-$HOME/.smart-cyto}
SC_AGENT_URL=http://127.0.0.1:$PORT
SC_AUTH_MODE=optional
EOF

python3 - "$REPO/agent/langgraph.json" "$REPO/agent/langgraph.e2e.json" "$TMP_DIR/lg.env" <<'PY'
import json, sys
src, dst, env_path = sys.argv[1:4]
with open(src) as f:
    cfg = json.load(f)
cfg["env"] = env_path
with open(dst, "w") as f:
    json.dump(cfg, f, indent=2)
PY

cd "$REPO/agent"
nohup setsid .venv/bin/langgraph dev --config langgraph.e2e.json --port "$PORT" --no-browser --no-reload --n-jobs-per-worker 4 > "$TMP_DIR/suite-server.log" 2>&1 &
SRV=$!
echo "$SRV" > "$TMP_DIR/suite.pid"
cd "$REPO"

cleanup() {
  # langgraph re-parents its API server into a new session, so the job's process
  # group is not enough; match the suite config name and kill both.
  pkill -TERM -f "langgraph dev --config langgraph.e2e.json" 2>/dev/null || true
  sleep 3
  pkill -KILL -f "langgraph dev --config langgraph.e2e.json" 2>/dev/null || true
  rm -f "$REPO/agent/langgraph.e2e.json"
}
trap cleanup EXIT

ready=0
# Under load the custom checkpointer can take well over a minute to answer /ok
# (55s measured standalone, longer with a dev stack running beside it), so the
# default window is 3 minutes and can be raised with E2E_READY_TRIES.
tries=${E2E_READY_TRIES:-90}
for _ in $(seq 1 "$tries"); do
  if [ "$(curl -s -o /dev/null -w '%{http_code}' -m 2 "http://127.0.0.1:$PORT/ok")" = "200" ]; then
    ready=1
    break
  fi
  sleep 2
done
echo "server ready=$ready pid=$SRV port=$PORT (waited up to $((tries * 2))s)"
[ "$ready" = "1" ] || { tail -40 "$TMP_DIR/suite-server.log"; exit 1; }

SC_AGENT_URL="http://127.0.0.1:$PORT" \
SC_MCP_WORKING_DIRECTORY="$REPO/workdir" \
E2E_OUT_DIR="$OUT" \
  "$REPO/agent/.venv/bin/python" "$SUITE_DIR/e2e_suite.py" "$@" 2>&1 | tee "$OUT/run.log"
rc=${PIPESTATUS[0]}

trap - EXIT
cleanup
echo "suite exit=$rc; port listeners=$(ss -ltn | grep -c ":$PORT "); config=$(ls "$REPO/agent/langgraph.e2e.json" 2>/dev/null || echo removed)"
exit "$rc"
