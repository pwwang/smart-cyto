# Environment Variables

All Smart-Cyto configuration is driven by environment variables. Workstation/agent settings live in `.env` (template: `.env.example`) while hub/cluster settings live in `.mcp.env` (template: `.mcp.env.example`). Live environment variables always take precedence over values loaded from either file.

## Frontend / UI (Next.js)

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_AGENT_URL` | *(fallback below)* | `src/lib/agent-url.ts`, `agent/src/config.py` | Highest-priority agent URL so a single `.env` entry configures both UI and agent |
| `AGENT_URL` | *(fallback below)* | `src/lib/agent-url.ts`, `agent/src/session_server.py` | First fallback for frontend API proxy routes |
| `LANGGRAPH_DEPLOYMENT_URL` | `http://localhost:8123` | `src/lib/agent-url.ts` | Final fallback agent URL (commonly set to `http://agent:8123` in Docker) |
| `SC_AUTH_MODE` | `optional` | `src/lib/auth.ts`, `agent/src/users.py` | `off`, `optional`, or `required` — controls auth gate on frontend API routes and backend |
| `COPILOTKIT_TELEMETRY_DISABLED` | *(unset; `true` in `.env.example` & `Dockerfile`)* | CopilotKit / Next.js | Disables CopilotKit telemetry |
| `NEXT_TELEMETRY_DISABLED` | *(set to `1` in `Dockerfile`)* | Next.js | Disables Next.js telemetry |

## Agent & LLM

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_ENV_FILE` | `<repo>/.env` | `agent/src/config.py` | Explicit env file path for agent/workstation role |
| `SC_LLM_MODEL` | *(required unless `SC_TESTING=true`)* | `agent/src/config.py` | Model name passed to `init_chat_model` |
| `SC_LLM_PROVIDER` | *(unset)* | `agent/src/config.py` | Provider name (`openai`, `deepseek`, `groq`, or `custom`) |
| `SC_LLM_API_KEY` | *(provider default)* | `agent/src/config.py` | API key for the configured LLM provider |
| `SC_LLM_BASE_URL` | *(unset)* | `agent/src/config.py` | Custom OpenAI-compatible endpoint base URL |
| `SC_LLM_TEMPERATURE` | *(provider default)* | `agent/src/config.py` | Optional sampling temperature |

## Authentication & per-user isolation

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_AUTH_MODE` | `optional` | `agent/src/users.py`, `src/lib/auth.ts` | `off` (legacy `local` user), `optional` (anonymous → `local`), or `required` (token/cookie mandatory) |
| `SC_ALLOW_SIGNUP` | `true` | `agent/src/users.py` | Set to `false` to disable self-registration (`/auth/register`) |
| `SC_USERS_DB` | `{SC_WORKING_DIRECTORY}/users.db` | `agent/src/users.py` | Path to shared SQLite user/token database |
| `SC_INTERNAL_TOKEN` | *(unset)* | `hub.py`, `identity.py`, `session_server.py` | Admin secret checked via `x-sc-admin-token` header on `/main/admin/users` and `GET /health` |
| `SC_TRUST_AGENT_HEADER` | `0` | `hub.py`, `identity.py`, `session_server.py` | When set to `1`, lets MCP servers trust the `x-smart-cyto-user` header; keep `0` on shared hubs |

## Working directories & R execution

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_WORKING_DIRECTORY` | `~/.smart-cyto` (`/data/state` in Docker) | `agent/src/config.py` | Agent state root (`sessions/checkpoints.db`, default `users.db`) |
| `SC_MCP_WORKING_DIRECTORY` | `./workdir` (`/workdir` in Docker) | `agent/src/config.py`, `discover_dataset.py` | Root scanned for datasets and storing session working trees |
| `SC_RSCRIPT` | `Rscript` | `agent/src/config.py`, `slurm.py` | Override path to the `Rscript` executable |
| `SC_ALLOW_R_CODE` | `true` | `agent/src/mcp_server/main.py` | Enables guarded `run_r_code` tool; set `false` (case-insensitive) to disable |

## MCP client & standalone server

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_MCP_SERVER` | *(empty → STDIO)* | `config.py`, `mcp_server/__init__.py`, `artifacts.py` | Base URL of remote MCP hub/server (e.g. `http://hub:8900`); when empty, spawns local STDIO subprocesses |
| `SC_MCP_TOKEN` | *(unset)* | `config.py`, `tools.py` | Per-account bearer token sent as `Authorization: Bearer` when `SC_MCP_SERVER` is set |
| `SC_MCP_TRANSPORT` | `stdio` | `agent/src/mcp_server/http.py` | Set to `http` to run a standalone single MCP server module over streamable HTTP |
| `SC_MCP_HOST` | `127.0.0.1` | `agent/src/mcp_server/http.py` | Bind host for standalone `python -m src.mcp_server.<slug> --http` |
| `SC_MCP_PORT` | `8900` | `agent/src/mcp_server/http.py` | Bind port for standalone single-server HTTP mode |

## Shared MCP Hub (`.mcp.env`)

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_MCP_ENV_FILE` | `<repo>/.mcp.env` | `agent/src/config.py` | Explicit env file path for hub/MCP role; setting it forces MCP-server role |
| `SC_MCP_BIND_HOST` | *(required by CLI; `0.0.0.0` in `entry-agent.sh`)* | `config.py`, `hub.py`, `entry-agent.sh` | Bind address for `python -m src.mcp_hub` |
| `SC_MCP_BIND_PORT` | *(required by CLI; `8900` in `entry-agent.sh`)* | `config.py`, `hub.py`, `entry-agent.sh` | Bind port for `python -m src.mcp_hub` |
| `SC_MCP_ALLOWED_HOSTS` | *(unset)* | `agent/src/mcp_server/hub.py` | Comma-separated allowed `Host` header values for DNS-rebinding protection |
| `SC_MCP_COMPUTE_MODE` | `local` | `config.py`, `slurm.py` | `local` (hub-host R daemons, `WAL`) or `cluster` (Slurm jobs, `DELETE`) |
| `__MCP_SERVER` | *(internal)* | `config.py`, `mcp_hub.py`, `mcp_token.py`, `mcp_server/__init__.py` | Set to `1` by hub, token CLI, and STDIO subprocesses to select MCP server role and skip LLM init |

## Slurm cluster backend (`.mcp.env`, when `SC_MCP_COMPUTE_MODE=cluster`)

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_SLURM_JOB_NAME` | `sc-r-daemon` | `slurm.py` | `-J` job name |
| `SC_SLURM_PARTITION` | *(omitted)* | `slurm.py` | `-p` Slurm partition |
| `SC_SLURM_PROBE_PARTITION` | *(unset)* | `scripts/cluster/sc-recon.sh` | Partition for compute-node probe jobs |
| `SC_SLURM_CPUS` | *(omitted)* | `slurm.py` | `-c` CPU cores per daemon job |
| `SC_SLURM_MEM` | *(omitted)* | `slurm.py` | `--mem` memory limit per daemon job |
| `SC_SLURM_TIME` | *(omitted)* | `slurm.py` | `-t` wall-clock limit per daemon job |
| `SC_SLURM_LOG_DIR` | `<session_workdir>/slurm-logs` | `utils.py`, `sc-recon.sh` | Directory for Slurm job logs (`r-daemon-%j.out`) |
| `SC_SLURM_EXTRA_ARGS` | *(omitted)* | `slurm.py` | Extra shell-quoted `sbatch` arguments |
| `SC_SLURM_START_TIMEOUT` | `300` | `slurm.py` | Seconds to wait for daemon PID registration |
| `SC_SLURM_SBATCH_BIN` | `sbatch` | `slurm.py` | Path/name of `sbatch` binary |
| `SC_SLURM_SQUEUE_BIN` | `squeue` | `slurm.py` | Path/name of `squeue` binary |
| `SC_SLURM_SACCT_BIN` | `sacct` | `slurm.py` | Path/name of `sacct` binary |
| `SC_SLURM_SCANCEL_BIN` | `scancel` | `slurm.py` | Path/name of `scancel` binary |
| `SC_DAEMON_R_PATH` | *(auto-set by `slurm.py`)* | `slurm.py` / `r-daemon.sbatch` | Path to `agent/src/mcp_server/daemon.R` passed to compute jobs |

## R daemon queue, caps & cluster layout/probes

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_DAEMON_DB_DIR` | *(session workdir)* | `config.py`, `utils.py` | Optional directory to store daemon SQLite IPC DBs |
| `SC_DAEMON_STOP_AFTER` | *(daemon.R default: `3600`)* | `config.py`, `daemon.R` | Idle seconds before an R daemon exits |
| `SC_MAX_DAEMONS` | *(unlimited)* | `config.py`, `utils.py` | Global cap on active R daemons |
| `SC_MAX_DAEMONS_PER_USER` | *(unlimited)* | `config.py`, `utils.py` | Per-user cap on active R daemons |
| `SC_HUB_IDLE_MINUTES` | `30` | `config.py`, `hub.py` | Minutes of inactivity before the cluster reaper cancels idle Slurm daemons |
| `SC_REMOTE_ROOT` / `SC_REMOTE_AGENT_DIR` / `SC_REMOTE_WORKDIR` / `SC_REMOTE_STATE_DIR` / `SC_REMOTE_PYTHON` | *(unset)* | `scripts/cluster/*` | Optional cluster filesystem and Python layout overrides |
| `SC_PROBE_HOSTS` / `SC_PROBE_R_PACKAGES` | *(unset)* | `scripts/cluster/sc-recon.sh` | Hosts and R packages verified by the cluster recon script |

## Docker entrypoint overrides (`docker/entry-agent.sh`)

| Variable | Default | Mode | Description |
|----------|---------|------|-------------|
| `SC_AGENT_HOST` | `0.0.0.0` | `agent` | `--host` passed to `langgraph dev` |
| `SC_AGENT_PORT` | `8123` | `agent` | `--port` passed to `langgraph dev` |
| `SC_AGENT_JOBS_PER_WORKER` | `4` | `agent` | `--n-jobs-per-worker` passed to `langgraph dev` |
| `SC_MCP_BIND_HOST` | `0.0.0.0` | `hub` | `--host` passed to `python -m src.mcp_hub` |
| `SC_MCP_BIND_PORT` | `8900` | `hub` | `--port` passed to `python -m src.mcp_hub` |

## Testing & telemetry

| Variable | Default | Read by | Description |
|----------|---------|---------|-------------|
| `SC_TESTING` | *(unset)* | `agent/src/config.py` | Non-empty uses `MockModel` instead of calling an LLM |
| `LANGSMITH_API_KEY` | *(unset)* | LangSmith / CopilotKit route | Optional LangSmith API key |
| `LANGSMITH_PROJECT` / `LANGSMITH_TRACING` / `LANGSMITH_ENDPOINT` | *(unset)* | LangSmith | Optional LangSmith tracing settings |
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` | *(unset)* | `docker-compose.test.yml` | Standard OpenAI env vars used in the `aimock` test stack |
