# smart-cyto-agent

Production Docker image for the [Smart-Cyto](https://github.com/pwwang/smart-cyto) LangGraph agent and shared MCP hub.

## Overview

`smart-cyto-agent` is Layer 3 of Smart-Cyto's layered Docker build (`base` -> `rpkgs` -> `agent`). It layers locked Python runtime dependencies (`uv export --frozen --no-dev --no-emit-project`) and the agent source onto `justold/smart-cyto-rpkgs`, trimmed with `docker/cleanup.py`.

## Modes

The entrypoint (`docker/entry-agent.sh`) supports:

- `agent` (default) — runs `langgraph dev` on port `8123` (`SC_AGENT_HOST`, `SC_AGENT_PORT`, `SC_AGENT_JOBS_PER_WORKER`)
- `hub` — runs the shared MCP hub (`python -m src.mcp_hub`) on port `8900` (`SC_MCP_BIND_HOST`, `SC_MCP_BIND_PORT`)
- `token` — manages MCP bearer tokens (`python -m src.mcp_token`)
- `help` — prints usage examples

## Quick Start

```bash
# Agent server
docker run --rm -p 8123:8123 \
  -v /path/to/state:/data/state \
  -v /path/to/work:/workdir \
  -e SC_LLM_MODEL=... -e SC_LLM_API_KEY=... \
  justold/smart-cyto-agent:latest agent

# Shared MCP hub
docker run --rm -p 8900:8900 \
  -v /path/to/state:/data/state \
  -v /path/to/work:/workdir \
  justold/smart-cyto-agent:latest hub

# Token CLI
docker run --rm -v /path/to/state:/data/state \
  justold/smart-cyto-agent:latest token issue alice
```

## Volumes & Environment

- `/data/state` (`SC_WORKING_DIRECTORY`) — checkpoints, sessions, and agent state
- `/workdir` (`SC_MCP_WORKING_DIRECTORY`) — scRNA-seq datasets and analysis artifacts

## Related Images

- `justold/smart-cyto-base`: Base conda/R/Python foundation
- `justold/smart-cyto-rpkgs`: Pinned custom R packages layer
- `justold/smart-cyto-app`: Next.js standalone frontend image
