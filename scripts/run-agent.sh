#!/bin/bash
cd "$(dirname "$0")/../agent" || exit 1
# --n-jobs-per-worker 4: this langgraph build defaults to 1 worker job, so a
# queued turn waits behind an in-flight subagent; 4 lets them run concurrently.
uv run langgraph dev --port 8123 --no-browser --no-reload --n-jobs-per-worker 4
