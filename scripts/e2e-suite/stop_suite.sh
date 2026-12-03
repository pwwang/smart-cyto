#!/usr/bin/env bash
# Stops any running Smart-Cyto e2e suite and its isolated LangGraph server.
set -uo pipefail

PORT="${E2E_PORT:-8125}"
TMP_DIR="${E2E_TMP_DIR:-/tmp/smart-cyto-e2e}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"

pkill -f "e2e_suite.py" 2>/dev/null || true
pkill -f "run_suite.sh" 2>/dev/null || true
[ -f "$TMP_DIR/suite.pid" ] && kill -TERM -- -"$(cat "$TMP_DIR/suite.pid")" 2>/dev/null || true
sleep 3
rm -f "$REPO/agent/langgraph.e2e.json"

ss -ltn | grep -q ":$PORT " && echo "$PORT STILL LISTENING" || echo "$PORT free"
pgrep -af "e2e_suite|langgraph dev --config langgraph.e2e.json" | grep -v pgrep || echo "no suite processes"
