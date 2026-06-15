# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Development (starts Next.js on :3000 + LangGraph agent on :8123)
npm run dev

# Individual servers
npm run dev:ui          # Next.js frontend only
npm run dev:agent       # LangGraph agent only (langgraph-cli dev)

# Install Python agent deps
npm run install:agent   # runs `uv sync` in agent/

# Build for production
npm run build           # Next.js build (standalone output)

# Docker
docker build -t smart-cyto .
docker compose -f docker-compose.test.yml up
```

No test suite exists yet. No linting is configured.

## Architecture

This is a **CopilotKit v2 + LangGraph** agent application for scRNA-seq data analysis.
The frontend is Next.js 16 (React 19, TailwindCSS 4). The backend is a Python LangGraph
agent built with `deepagents.create_deep_agent` using the **ReAct (Reasoning + Acting)**
pattern — the LLM reasons about the user's request, selects and calls tools, observes
results, and iterates until the task is complete.

### How it runs

Two servers run concurrently:
1. **Next.js** (port 3000) — serves the UI and the `/api/copilotkit` endpoint
2. **LangGraph agent** (port 8123) — `langgraph-cli dev` serves the agent graph

The CopilotKit API route (`src/app/api/copilotkit/[[...slug]]/route.ts`) creates a
`CopilotRuntime` with a `LangGraphAgent` pointing at the agent server. Requests flow:
**browser → /api/copilotkit → LangGraph agent → LLM**.

### Agent entry point (`agent/main.py`)

Uses `deepagents.create_deep_agent` (not `langchain.agents.create_agent`). Registers
MCP tools and two subagents:

| Tool | Purpose |
|------|---------|
| `check_mcp` | Checks whether the MCP server (`SC_MCP_SERVER`) is configured and alive |
| MCP tools (via `get_mcp_tools`) | Tools from the `smart-cyto-main` MCP server: `get_current_time`, `edit_sampletable` |

The agent uses three middleware layers:

| Middleware | Purpose |
|------------|---------|
| `AutoCheckAsyncTasksMiddleware` | Polls running async subagent tasks before each model call, updating `state["async_tasks"]` so the frontend always sees live status |
| `CopilotKitMiddleware` | Bridges LangGraph state with CopilotKit's frontend agent hooks |
| `AutoTitleMiddleware` | Auto-generates a 2-5 word thread title after the first user/assistant exchange |

### ReAct agent pattern

The agent follows the standard LangGraph ReAct loop:
1. **Reason**: LLM examines the conversation, system prompt, and tool results
2. **Act**: LLM selects and invokes tools (MCP tools, subagents)
3. **Observe**: Tool results are fed back into the conversation
4. **Repeat** until the LLM produces a final text response

The `deepagents.create_deep_agent` function wraps this pattern with built-in support
for middleware, subagents, and state management. The agent graph is a single node
(LangGraph `create_agent`-style) — the ReAct loop is managed internally by deepagents,
not as separate graph nodes.

### Model configuration (`agent/src/config.py`)

The model is configured entirely via `SC_*` environment variables (not `OPENAI_*`):

- `SC_LLM_MODEL` — model name (required, e.g. `deepseek-v4-pro`)
- `SC_LLM_PROVIDER` — provider for `init_chat_model` (optional: `openai`, `deepseek`, `groq`, or custom)
- `SC_LLM_BASE_URL` — custom API base URL (optional)
- `SC_LLM_API_KEY` — API key (optional, falls back to provider default)
- `SC_LLM_TEMPERATURE` — temperature (optional)
- `SC_TESTING=true` — uses `MockModel` (keyword-based fake responses) instead of a real LLM
- `SC_WORKING_DIRECTORY` — agent working directory (default: `~/.smart-cyto`)
- `SC_MCP_WORKING_DIRECTORY` — data directory for MCP tools (default: `./workdir`)
- `SC_MCP_SERVER` — external MCP server URL; when set, uses streamable HTTP instead of STDIO
- `SC_AGENT_URL` — agent server URL (default: `http://localhost:8123`)

### DeepSeek reasoning_content patch (`agent/src/patch.py`)

DeepSeek thinking-mode models require `reasoning_content` to be round-tripped on every
assistant message in multi-turn tool calls. LangChain's `_convert_message_to_dict`
silently drops it from `additional_kwargs`. This patch monkey-patches
`ChatDeepSeek._get_request_payload` to re-inject `reasoning_content` from the message
objects back into the API request dict. Imported as a side effect in `config.py`.
See LangChain issue #34166 and PR #34516.

---

## MCP server design (cloud-deployable)

The agent uses two **FastMCP** servers, each with its own `mount_path`, that can run in
**two transport modes** — local or cloud:

| Server | Mount path | Tools |
|--------|-----------|-------|
| `main` | `/main` | `get_current_time`, `edit_sampletable` |
| `discover_dataset` | `/discover_dataset` | `discover_dataset` |

### Dual transport architecture (`agent/src/mcp_server/__init__.py`)

The `_connection()` function selects transport at runtime based on `SC_MCP_SERVER`:

- **`SC_MCP_SERVER` SET → streamable HTTP**: Tools are exposed over HTTP at
  `{SC_MCP_SERVER}{mount_path}`. The MCP servers can run as a standalone cloud
  deployment (e.g. Railway, Fly.io) with `mcp.run(transport="streamable-http")`.
  The agent connects via `langchain-mcp-adapters` `MultiServerMCPClient`.

- **`SC_MCP_SERVER` NOT SET → STDIO**: Each MCP server is spawned as a Python
  subprocess (`python -m src.mcp_server.{module}`). `SC_*` env vars are explicitly
  forwarded. The subprocess detects `__MCP_SERVER=1` to skip client-side imports.

This dual design means the **same tool code runs in both local dev and cloud
production** — only the transport layer changes.

### session_id injection interceptor

An `MCPToolCallRequest` interceptor (`_inject_session_id`) automatically injects
`session_id` from `runtime.execution_info.thread_id` into every MCP tool call.
The LLM never needs to know or pass session IDs — they're transparently provided
by the framework, ensuring data isolation per conversation thread.

### MCP tools as subagent graphs

The `discover_dataset_agent` subagent is a separate LangGraph agent whose tools
come entirely from the MCP server (`get_mcp_tools("smart-cyto-discover_dataset")`).
This means the subagent's tools can be served from a cloud MCP server — the subagent
graph runs locally but its tools execute remotely, enabling compute-heavy data
discovery to be offloaded.

### Data format detection (`agent/src/mcp_server/formats/`)

The `discover_dataset` tool walks directories and detects scRNA-seq data formats
via a pluggable registry:

| Format | Detector |
|--------|----------|
| 10X Genomics (CellRanger) | `cellranger.py` — detects `matrix.mtx` + barcodes + features, or `.h5` with 10X structure |
| Loom | `loom_.py` — detects `.loom` HDF5 files |
| ParseBio | `parsebio.py` |
| Hive | `hive.py` |
| Seurat | `seurat.py` — detects `.RDS`, `.qs`, `.qs2` files |

Each detector provides `can_handle(path)` and `extract_sample_name(path)`. Found
datasets are written to a per-session `samples.tsv` file for downstream tools.

---

## Memory-efficient R daemon design

R is a single-threaded, slow-starting interpreter. Loading scRNA-seq packages
(Seurat, plotthis) and datasets can take 30-60+ seconds. The R daemon solves this
by keeping an **R process alive across multiple tool calls**, loading packages and
data once and reusing them.

### Architecture

```
Python (async)                    R daemon (long-running subprocess)
┌──────────────┐                  ┌──────────────────────┐
│ call_rfunc() │──► SQLite DB ──►│ Poll calls table      │
│              │   (job queue)    │ Claim pending row      │
│ 1. INSERT    │                  │ Execute function       │
│    pending   │                  │ Write result back      │
│ 2. Poll for  │◄── SQLite DB ◄──│ Update heartbeat       │
│    done/err  │                  │ Idle timeout → exit    │
└──────────────┘                  └──────────────────────┘
```

### SQLite-backed IPC (`agent/src/mcp_server/utils.py` + `agent/src/mcp_server/daemon.R`)

The Python side and R daemon communicate through a per-tag SQLite database
(`{tag}.db`) in WAL mode, which supports concurrent readers and a single writer
without corruption. The DB has two tables:

- **`calls`**: Job queue — `id`, `function`, `args` (JSON), `status` (pending/running/done/error), timestamps, `error`, `result`
- **`daemon_state`**: Key-value store for `pid` and `heartbeat` (epoch timestamp)

### Lifecycle

1. **First call**: `call_rfunction()` checks `_daemon_alive()` → false → spawns
   `Rscript daemon.R <db_path>` via `asyncio.create_subprocess_exec()`. If a
   `setup` string is provided (R code), it's enqueued as a `.setup` call first
   (evaluates code in `.GlobalEnv`).

2. **Subsequent calls**: Same daemon process handles new jobs. Data/packages
   loaded by `setup` remain in memory — **no reload needed**.

3. **Heartbeat**: Daemon writes `Systime()` to `daemon_state.heartbeat` every
   second. Python considers the daemon dead if heartbeat is stale >30s or PID
   is no longer running (`os.kill(pid, 0)`).

4. **Idle shutdown**: After `--stop-after` seconds (default 3600) with no pending
   calls, the daemon exits cleanly (`DELETE FROM daemon_state`, disconnect DB).

5. **Crash recovery**: If the daemon dies mid-call, Python marks the call as
   `error` with "R daemon died unexpectedly". The next `call_rfunction` invocation
   auto-relaunches and re-runs setup.

### `r:` prefix protocol

JSON can't represent R objects (data frames, matrices). When a function argument
value is a string starting with `r:`, the daemon evaluates the remainder as R code
in `.GlobalEnv`. For example, `"r:data"` passes the in-memory R `data` variable
directly — avoiding serialization of potentially huge data frames.

### Plot fallback (ggplot objects)

ggplot and other plot objects can't be serialized to JSON. When `jsonlite::toJSON`
fails, the daemon saves the plot as a PNG file and returns `plot://<path>`. Python
reads the file, base64-encodes it, and returns a `data:image/png;base64,...` data URI
that renders directly in the chat as `![title](data:image/png;base64,...)`.

### Setup reuse pattern

The `visualize_sampletable_agent` exemplifies the memory-efficient pattern:
```python
setup = (
    "library(plotthis)\n"
    "data <- read.csv('{table_path}', sep='\\t', check.names=FALSE)\n"
)
```
The `library(plotthis)` and CSV reading happen **once** when the daemon launches.
All subsequent `call_plot_function` calls (different plot types, different
parameters) execute instantly on the in-memory data frame.

---

## Agent / subagent design

Smart-Cyto uses a **hierarchical subagent architecture** where the main agent
delegates specialized work to subagents. There are two subagent types, reflecting
two different execution patterns:

### CompiledSubAgent (inline execution)

`CompiledSubAgent` wraps a LangGraph `Runnable` and executes **inline within the
main agent's graph**. The main agent waits for the subagent to complete before
continuing. Used for fast, deterministic tasks.

**`discover_dataset_agent`** ([agent/src/subagents/discover_dataset.py](agent/src/subagents/discover_dataset.py)):
- Tools come from the MCP `discover_dataset` server
- Walks directories, detects scRNA-seq formats, writes `samples.tsv`
- Fast I/O-bound task — completes in seconds

### AsyncSubAgent (background execution)

`AsyncSubAgent` spawns the subagent as a **separate LangGraph run** on a new thread
with its own `thread_id`. The main agent's graph does NOT block — it receives an
immediate acknowledgement and can continue other work. The subagent runs in the
background, and its status is tracked in `state["async_tasks"]`.

This pattern is specifically designed for **long-running tasks**:
- Seurat object preparation (loading, normalization, clustering)
- QC analysis (quality metrics across thousands of cells)
- Complex visualizations (multi-panel figures)
- Any computation exceeding the typical 30-60s LLM timeout

**`visualize_sampletable_agent`** ([agent/src/subagents/visualize_sampletable.py](agent/src/subagents/visualize_sampletable.py)):
- Uses a **discovery-then-execute** pattern: `lookup_plot_function` (search catalog) → `call_plot_function` (render plot)
- `call_plot_function` bridges to the R daemon via `call_rfunction()`
- The plotthis function catalog (`agent/src/mcp_server/plotthis/`) has ~59 functions with parameter metadata in TOML
- Plot results are returned as base64 data URIs embedded in markdown images

### Async task lifecycle

1. **Spawn**: Main agent creates an `AsyncSubAgent` run. The subagent's `thread_id`
   and `run_id` are stored in `state["async_tasks"]`.
2. **Poll**: `AutoCheckAsyncTasksMiddleware` polls the LangGraph server for status
   updates before each main-agent model call.
3. **Frontend display**: `<SubAgentMonitor>` ([src/components/subagent-monitor/index.tsx](src/components/subagent-monitor/index.tsx))
   reads `agent.state.async_tasks` and polls `/api/subagent-status` every 3 seconds
   for live status badges.
4. **Completion**: When the async task completes, the main agent sees the updated
   status and can present results to the user.

### Subagent registration

Subagents are registered in two places:
1. **`agent/main.py`**: Imported and passed to `create_deep_agent(subagents=[...])`
2. **`agent/langgraph.json`**: Each subagent graph is listed under `"graphs"` so
   the LangGraph Platform server can serve it as an independently callable endpoint

```json
"graphs": {
    "main_agent": "./main.py:graph",
    "discover_dataset_agent": "./src/subagents/discover_dataset.py:graph",
    "visualize_sampletable_agent": "./src/subagents/visualize_sampletable.py:graph"
}
```

---

## State persistence

### Checkpointer (`agent/src/sqlite_checkpointer.py`)

`AsyncSqliteSaver` persists graph checkpoints to `~/.smart-cyto/sessions/checkpoints.db`.
This means conversation state survives server restarts.

### Session metadata

The same SQLite database has a `sessions` table (`thread_id`, `name`, `created_at`,
`updated_at`). The `session_server.py` FastAPI app provides REST endpoints
(`GET/POST/PATCH/DELETE /sessions`) that the Next.js frontend proxies — replacing
the LangGraph Platform's unreliable in-memory `/threads` endpoints.

---

## Frontend layout

- `layout.tsx`: Wraps the app in `CopilotKit` provider with A2UI catalog and theme
- `page.tsx`: Renders `SmartCytoLayout` (chat + sidebar) with `CopilotChat`
- `SmartCytoLayout`: Left sidebar with session management + main chat area

Call stack:

```
<html>                                       // src/app/layout.tsx
  <body>
    <ThemeProvider>                          // src/hooks/use-theme.tsx
      <CopilotKit>                           // @copilotkit/react-core/v2
        <HomePage>                           // src/app/page.tsx
          └─ <SmartCytoLayout>              // src/components/smart-cyto-layout/index.tsx

               ┌── LEFT SIDEBAR
               ├─ Logo
               ├─ <SessionList>             // session CRUD + switcher
               └─ <SubAgentMonitor>         // src/components/subagent-monitor/index.tsx
                    ├─ useAgent({ updates: [OnStateChanged] })
                    ├─ reads agent.state.async_tasks
                    └─ polls /api/subagent-status every 3s

               ┌── CHAT AREA
               └─ <CopilotChat>            // @copilotkit/react-core/v2
                    ├─ attachments enabled
                    └─ renders messages, generative UI, tool calls
```

### State flow

Agent state lives in the LangGraph backend. The frontend reads via `agent.state` and
writes via `agent.setState()`. The agent can also modify state via tools. CopilotKit
syncs bidirectionally.

---

## Docker / production

In Docker, `langgraph-cli dev` is unavailable (requires Docker-in-Docker). Instead:
1. The agent is deployed separately (via `langgraph up` or LangGraph Cloud)
2. The Docker image contains only the Next.js frontend
3. `entrypoint.sh` starts Next.js standalone on port 3000

The `docker-compose.test.yml` stack runs three services: `aimock` (mock LLM),
`agent` (LangGraph agent with Dockerfile.agent), and `app` (Next.js frontend).

---

## Environment variables

| Variable | Purpose |
|----------|---------|
| `SC_LLM_MODEL` | **Required.** Model name (e.g. `deepseek-v4-pro`) |
| `SC_LLM_PROVIDER` | Provider for `init_chat_model` (openai, deepseek, groq, etc.) |
| `SC_LLM_BASE_URL` | Custom API base URL |
| `SC_LLM_API_KEY` | API key |
| `SC_LLM_TEMPERATURE` | Model temperature |
| `SC_TESTING` | Set to `true` to use MockModel |
| `SC_WORKING_DIRECTORY` | Agent working directory (default: `~/.smart-cyto`) |
| `SC_MCP_WORKING_DIRECTORY` | Data directory for MCP tools (default: `./workdir`) |
| `SC_MCP_SERVER` | External MCP server URL; enables cloud/streamable HTTP transport |
| `SC_AGENT_URL` | Agent server URL (default: `http://localhost:8123`) |
| `SC_PORT` | Next.js port (default: 7578) |
| `AGENT_URL` / `LANGGRAPH_DEPLOYMENT_URL` | Agent server URL for frontend (default: `http://localhost:8123`) |
| `LANGSMITH_API_KEY` | LangSmith tracing (optional) |
| `COPILOTKIT_TELEMETRY_DISABLED` | Set to `true` to disable telemetry |
