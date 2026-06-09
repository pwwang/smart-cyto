#!/bin/bash
set -e

echo "[entrypoint] Starting: smart-cyto"

# The agent server is expected to be running separately (via langgraph up or langgraph dev)
# Set AGENT_URL to point to the agent server

# Start Next.js standalone
echo "[entrypoint] Starting Next.js on port ${PORT:-3000}..."
HOSTNAME=0.0.0.0 PORT=${PORT:-3000} node server.js 2>&1 &
NEXT_PID=$!

echo "[entrypoint] Next.js=$NEXT_PID"
wait $NEXT_PID
exit $?
