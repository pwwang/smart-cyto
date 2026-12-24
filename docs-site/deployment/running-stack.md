# Running the Stack

This guide shows how to wire the Smart-Cyto containers together for single-user use, multi-user deployments with a shared MCP Hub, and Docker Compose.

## Volume ownership & permissions

`smart-cyto-agent` runs as the micromamba image's unprivileged `mambauser` account (not `root`). When bind-mounting host directories to `/data/state` or `/workdir`, inspect the exact UID/GID in the image first instead of guessing:

```bash
docker run --rm --entrypoint id justold/smart-cyto-agent:latest
```

Then prepare and `chown` your host directories using the printed UID and GID:

```bash
mkdir -p ./state ./workdir
sudo chown -R <uid>:<gid> ./state ./workdir
```

Alternatively, use Docker named volumes — Docker automatically inherits the directory ownership baked into `Dockerfile.agent` (`/data/state` and `/workdir` are chowned to `$MAMBA_USER:$MAMBA_USER` during build).

## Option A: Single-user stack (UI + Agent, built-in STDIO MCP)

For a single user or workstation deployment, run just `agent` and `app`. Because `SC_MCP_SERVER` is left unset, the agent spawns the six FastMCP servers internally over STDIO inside the `agent` container.

### Why a user-defined Docker network matters

Docker's default `bridge` network does **not** provide container-name DNS resolution. Creating a dedicated bridge network (`smart-cyto`) and naming the agent container `agent` allows the frontend (`app`) to reach the agent at `http://agent:8123` via `LANGGRAPH_DEPLOYMENT_URL`.

```bash
docker network create smart-cyto

# 1. Start the LangGraph agent (default mode: agent, built-in STDIO MCP)
docker run -d --name agent --network smart-cyto \
  -p 8123:8123 \
  -v "$PWD/state:/data/state" \
  -v "$PWD/workdir:/workdir" \
  -e SC_LLM_MODEL=deepseek-v4-pro \
  -e SC_LLM_PROVIDER=deepseek \
  -e SC_LLM_API_KEY=your-api-key \
  justold/smart-cyto-agent:latest agent

# 2. Start the Next.js frontend
docker run -d --name app --network smart-cyto \
  -p 3000:3000 \
  -e LANGGRAPH_DEPLOYMENT_URL=http://agent:8123 \
  justold/smart-cyto-app:latest
```

Optional environment variables you can pass to `agent`:

- `-e SC_LLM_BASE_URL=https://...` — custom OpenAI-compatible API endpoint
- `-e SC_LLM_TEMPERATURE=0` — explicit temperature
- `-e SC_ALLOW_R_CODE=false` — disable the guarded `run_r_code` tool
- `-e SC_TESTING=true` — run with `MockModel` instead of a real LLM

Open [http://localhost:3000](http://localhost:3000).

## Option B: Multi-user stack with a shared MCP Hub

To centralize R daemons, isolate user trees under `/workdir/users/<uid>/`, or enforce bearer-token authentication across requests, run a third container in `hub` mode.

```mermaid
flowchart LR
    Browser["Browser"] --> App["app<br/>:3000<br/>SC_AUTH_MODE=required"]
    App -->|"LANGGRAPH_DEPLOYMENT_URL<br/>http://agent:8123"| Agent["agent<br/>:8123<br/>SC_MCP_SERVER=http://hub:8900<br/>SC_MCP_TOKEN=sc_..."]
    Agent -->|"streamable HTTP<br/>Authorization: Bearer"| Hub["hub<br/>:8900<br/>SC_AUTH_MODE=required<br/>SC_TRUST_AGENT_HEADER=0"]
    State[("/data/state<br/>users.db + checkpoints.db")] --- Agent
    State --- Hub
    Work[("/workdir<br/>users/&lt;uid&gt;/...")] --- Hub
```

### Shared `users.db` requirement

When verifying bearer tokens (and when the UI checks `/auth/me` or manages sessions), both `hub` and `agent` read `users.db` (default: `{SC_WORKING_DIRECTORY}/users.db`, or the path in `SC_USERS_DB`). Mount the **same** `/data/state` volume into both containers — and run `token issue` against that same volume — so issued tokens resolve consistently.

### Step-by-step launch

```bash
docker network create smart-cyto

# 1. Start the shared MCP Hub
docker run -d --name hub --network smart-cyto \
  -p 8900:8900 \
  -v "$PWD/state:/data/state" \
  -v "$PWD/workdir:/workdir" \
  -e SC_AUTH_MODE=required \
  -e SC_TRUST_AGENT_HEADER=0 \
  -e SC_INTERNAL_TOKEN="replace-with-random-admin-secret" \
  justold/smart-cyto-agent:latest hub

# 2. Create a user account and issue a bearer token against the SAME /data/state volume
docker run --rm \
  -v "$PWD/state:/data/state" \
  justold/smart-cyto-agent:latest token issue alice --create --verbose
# Output: user=alice id=<uid> label= token=sc_...

# 3. Start the agent pointing at the hub
docker run -d --name agent --network smart-cyto \
  -p 8123:8123 \
  -v "$PWD/state:/data/state" \
  -e SC_AUTH_MODE=required \
  -e SC_ALLOW_SIGNUP=false \
  -e SC_MCP_SERVER=http://hub:8900 \
  -e SC_MCP_TOKEN="sc_paste_issued_token_here" \
  -e SC_LLM_MODEL=deepseek-v4-pro \
  -e SC_LLM_PROVIDER=deepseek \
  -e SC_LLM_API_KEY=your-api-key \
  justold/smart-cyto-agent:latest agent

# 4. Start the frontend with matching auth mode
docker run -d --name app --network smart-cyto \
  -p 3000:3000 \
  -e SC_AUTH_MODE=required \
  -e LANGGRAPH_DEPLOYMENT_URL=http://agent:8123 \
  justold/smart-cyto-app:latest
```

!!! tip "Behind a reverse proxy or SSH tunnel"
    If clients reach the hub using a non-container `Host` header (for example through an SSH tunnel or reverse proxy), set `SC_MCP_ALLOWED_HOSTS` on the `hub` container (comma-separated list) so DNS-rebinding protection accepts that hostname. See [Shared Hub & Slurm](shared-hub-slurm.md).

## Option C: Docker Compose example

Save the following as `compose.yaml` (never commit real secrets — pass them via a local `.env` file or your secret manager). The optional `hub` service is gated behind the `hub` Compose profile:

```yaml
services:
  hub:
    profiles: ["hub"]
    image: justold/smart-cyto-agent:latest
    command: ["hub"]
    ports:
      - "127.0.0.1:8900:8900"
    volumes:
      - state:/data/state
      - workdir:/workdir
    environment:
      SC_AUTH_MODE: required
      SC_TRUST_AGENT_HEADER: "0"
      SC_INTERNAL_TOKEN: "${SC_INTERNAL_TOKEN:-}"
      SC_MCP_ALLOWED_HOSTS: "${SC_MCP_ALLOWED_HOSTS:-hub:*,localhost:*,127.0.0.1:*}"
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import os, urllib.request; req = urllib.request.Request('http://127.0.0.1:8900/health', headers={'x-sc-admin-token': os.environ.get('SC_INTERNAL_TOKEN', '')}); urllib.request.urlopen(req)",
        ]
      interval: 15s
      timeout: 5s
      retries: 10
      start_period: 15s

  agent:
    image: justold/smart-cyto-agent:latest
    command: ["agent"]
    ports:
      - "8123:8123"
    volumes:
      - state:/data/state
      - workdir:/workdir
    environment:
      SC_LLM_MODEL: "${SC_LLM_MODEL}"
      SC_LLM_PROVIDER: "${SC_LLM_PROVIDER:-deepseek}"
      SC_LLM_API_KEY: "${SC_LLM_API_KEY}"
      SC_LLM_BASE_URL: "${SC_LLM_BASE_URL:-}"
      SC_AUTH_MODE: "${SC_AUTH_MODE:-optional}"
      SC_ALLOW_SIGNUP: "${SC_ALLOW_SIGNUP:-true}"
      SC_MCP_SERVER: "${SC_MCP_SERVER:-}"
      SC_MCP_TOKEN: "${SC_MCP_TOKEN:-}"
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8123/ok')",
        ]
      interval: 10s
      timeout: 5s
      retries: 20
      start_period: 20s

  app:
    image: justold/smart-cyto-app:latest
    ports:
      - "3000:3000"
    depends_on:
      agent:
        condition: service_healthy
    environment:
      LANGGRAPH_DEPLOYMENT_URL: "http://agent:8123"
      SC_AUTH_MODE: "${SC_AUTH_MODE:-optional}"
    healthcheck:
      test:
        [
          "CMD",
          "node",
          "-e",
          "const http = require('http'); const req = http.get('http://127.0.0.1:3000/', (res) => process.exit(res.statusCode === 200 ? 0 : 1)); req.on('error', () => process.exit(1)); req.setTimeout(2000, () => { req.destroy(); process.exit(1); });",
        ]
      interval: 10s
      timeout: 5s
      retries: 20
      start_period: 30s

volumes:
  state:
  workdir:
```

Launch commands:

```bash
# Option A: UI + Agent only (built-in STDIO MCP)
docker compose up -d

# Option B: Include the shared Hub
docker compose --profile hub up -d hub
docker compose --profile hub run --rm hub token issue alice --create --verbose
# Set SC_AUTH_MODE=required, SC_MCP_SERVER=http://hub:8900, SC_MCP_TOKEN=<token> in your env
docker compose --profile hub up -d
```

## Health checks & smoke commands

```bash
# LangGraph agent server
curl -sf http://localhost:8123/ok && echo "agent ok"

# Next.js frontend
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:3000/

# MCP Hub (when SC_AUTH_MODE=off or optional)
curl -sf http://localhost:8900/health

# MCP Hub (when SC_AUTH_MODE=required — pass admin header or bearer token)
curl -sf -H "x-sc-admin-token: $SC_INTERNAL_TOKEN" http://localhost:8900/health
curl -sf -H "Authorization: Bearer $SC_MCP_TOKEN" http://localhost:8900/health
```

When `SC_AUTH_MODE=required`, `GET /health` returns HTTP `401` (`{"detail": "Authentication required"}`) unless you supply a valid `x-sc-admin-token` matching `SC_INTERNAL_TOKEN`, a valid `Authorization: Bearer <token>`, or (only when `SC_TRUST_AGENT_HEADER=1`) a valid `x-smart-cyto-user` header.
