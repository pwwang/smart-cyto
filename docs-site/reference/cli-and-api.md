# CLI & HTTP API

Reference for Smart-Cyto's container entrypoint, Python CLIs, `npm` scripts, agent HTTP endpoints, and MCP hub routes.

## Container entrypoint (`docker/entry-agent.sh`)

```text
entry-agent.sh [mode] [args...]
```

| Mode | Command executed | Notes |
|------|------------------|-------|
| `agent [args...]` *(default)* | `langgraph dev --host ${SC_AGENT_HOST:-0.0.0.0} --port ${SC_AGENT_PORT:-8123} --no-browser --no-reload --n-jobs-per-worker ${SC_AGENT_JOBS_PER_WORKER:-4}` | Runs the LangGraph agent and `session_server.py` |
| `hub [args...]` | `python -m src.mcp_hub --host ${SC_MCP_BIND_HOST:-0.0.0.0} --port ${SC_MCP_BIND_PORT:-8900}` | Sets `__MCP_SERVER=1` first |
| `token [args...]` | `python -m src.mcp_token ...` | Manages bearer tokens in `users.db` |
| `help`, `-h`, `--help` | Prints usage and exits `0` | — |
| `<command>` | `exec "$@"` | Runs any command inside the activated conda env |

## Token CLI (`python -m src.mcp_token`)

Implemented in `agent/src/mcp_server/token_cli.py`. Automatically sets `__MCP_SERVER=1` so `.mcp.env` (not `.env`) is loaded.

```bash
# Create user if missing, issue a bearer token, print metadata
python -m src.mcp_token issue alice --create --verbose

# Issue a labeled token for an existing user (prints raw token only)
python -m src.mcp_token issue alice --label laptop

# Revoke all tokens for a user
python -m src.mcp_token revoke alice

# List all users and their token counts
python -m src.mcp_token list
```

| Subcommand | Arguments & flags | Output |
|------------|-------------------|--------|
| `issue` | `<username>` `[--create]` `[--label LABEL]` `[--verbose]` | Prints token (`sc_...`), or `user=... id=... label=... token=...` with `--verbose` |
| `revoke` | `<username>` | Prints `revoked <N> token(s) for <username>` |
| `list` | *(none)* | Tab-separated `username`, `id`, `role=...`, `disabled=...`, `tokens=...` |

## MCP Hub CLI (`python -m src.mcp_hub`)

Implemented in `agent/src/mcp_server/hub.py`. Automatically sets `__MCP_SERVER=1`.

```bash
python -m src.mcp_hub --host 127.0.0.1 --port 8900
```

| Flag | Env default | Requirement |
|------|-------------|-------------|
| `--host` | `SC_MCP_BIND_HOST` | Required (exits with status `2` if missing) |
| `--port` | `SC_MCP_BIND_PORT` | Required integer (exits with status `2` if missing) |

### Standalone single-server HTTP runner (`agent/src/mcp_server/http.py`)

Each individual MCP server module can also be run over streamable HTTP instead of STDIO:

```bash
python -m src.mcp_server.main --http --host 127.0.0.1 --port 8900
```

| Flag | Env default | Description |
|------|-------------|-------------|
| `--http` | `SC_MCP_TRANSPORT=http` | Serve streamable HTTP instead of STDIO |
| `--host` | `SC_MCP_HOST` (`127.0.0.1`) | Bind host |
| `--port` | `SC_MCP_PORT` (`8900`) | Bind port |

## Agent HTTP API (`agent/src/session_server.py`)

Mounted alongside LangGraph's built-in endpoints (including `GET /ok`) on port `8123`:

| Method | Path | Purpose |
|--------|------|---------|
| `POST` | `/auth/register` | Register a new user account (respects `SC_ALLOW_SIGNUP`) |
| `POST` | `/auth/login` | Authenticate with username/password and set `sc_session` cookie |
| `POST` | `/auth/logout` | Clear session cookie |
| `GET` | `/auth/me` | Return the currently authenticated user |
| `GET` | `/sessions` | List sessions (query params: `limit` default `50`, `offset` default `0`, `archived`) |
| `POST` | `/sessions` | Create a new session |
| `GET` | `/sessions/{thread_id}` | Fetch one session |
| `PATCH` | `/sessions/{thread_id}` | Rename or toggle `archived` on a session |
| `DELETE` | `/sessions/{thread_id}` | Delete a session |
| `GET`, `HEAD` | `/resource/{path:path}` | Serve or proxy allowed session plot/report resources |
| `GET` | `/artifacts/{session_id}` | List files generated inside a session |
| `GET` | `/artifacts/{session_id}/preview` | Preview a session artifact head (`?path=<relative-path>`) |

## MCP Hub HTTP routes (port `8900`)

| Path | Description |
|------|-------------|
| `GET /health` | Returns `status`, `hostname`, `pid`, `uptime_s`, `compute_mode`, `active_daemons`, `users_active`, `last_request_age_s`, and `mounts`. Requires `x-sc-admin-token`, `Authorization: Bearer`, or trusted `x-smart-cyto-user` when `SC_AUTH_MODE=required`. |
| `/main` | `smart-cyto-main` streamable HTTP MCP endpoint |
| `/main/resource/{path:path}` | `GET`/`HEAD` session resource file endpoint |
| `/main/artifacts/{session_id}` | `GET` session artifact listing |
| `/main/artifacts/{session_id}/exists` | `GET` session artifact existence probe |
| `/main/artifacts/{session_id}/preview` | `GET` session artifact preview |
| `/main/admin/users` | `GET` user list (requires `x-sc-admin-token` matching `SC_INTERNAL_TOKEN`) |
| `/main/admin/users/{user_id}` | `DELETE` user purge (requires `x-sc-admin-token` matching `SC_INTERNAL_TOKEN`) |
| `/discover_dataset` | `smart-cyto-discover_dataset` MCP endpoint |
| `/prepare_dataset` | `smart-cyto-prepare_dataset` MCP endpoint |
| `/visualize_sampletable` | `smart-cyto-visualize_sampletable` MCP endpoint |
| `/seurat_qc` | `smart-cyto-seurat_qc` MCP endpoint |
| `/seurat_prep` | `smart-cyto-seurat_prep` MCP endpoint |

## Frontend `npm` scripts

See the [`package.json` scripts table](../getting-started/installation.md#available-npm-scripts) for `dev`, `dev:debug`, `dev:ui`, `dev:agent`, `build`, `start`, `install:agent`, `postinstall`, `test`, and `test:watch`.
