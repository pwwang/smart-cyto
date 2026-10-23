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

# Frontend tests (vitest + React Testing Library; 7 files / 47 tests —
# session state, subagent monitor, chat layout, AskUserQuestion card,
# artifact panel + its hook, artifact proxy route)
npm test
npm run test:watch      # vitest in watch mode

# Docker
docker build -t smart-cyto .
docker compose -f docker-compose.test.yml up
```

Agent tests live in `agent/src/mcp_server/tests/` (214 pytest tests across
20 files — R-daemon IPC, discovery merge, autosave/stage, `run_r_code`
guards (including the differential-expression delegation guard),
missing-feature warnings, undocumented-argument guards on the
R-forwarding tools, cell-type annotation (prompt builder,
assignment validation, markers → cell types round trip), the prep
pipeline's UMAP step, and the session artifact listing/preview with their
agent⇄MCP proxy tests; run with
`SC_TESTING=true` from `agent/`; skipped when
`Rscript`, `RSQLite`, `DBI` or `jsonlite` is missing).
No linting is configured.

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
`CopilotRuntime` with a `LangGraphAgent` pointing at the agent server. It applies four
monkey-patches to the LangGraph agent:

1. **"Message not found" recovery**: When the frontend sends only a new message without
   full history, the patch fetches thread state, merges existing messages, and retries.
2. **`dispatchEvent` suppression**: Suppresses `MESSAGES_SNAPSHOT` events while a message
   or tool call is still being streamed, preventing client-side message list corruption.
3. **JSON parse error recovery**: Sanitizes malformed JSON in tool call arguments and retries.
4. **`MESSAGES_SNAPSHOT` re-conversion**: Patches `getStateAndMessagesSnapshots` to
   convert checkpoint messages with the app's own `langChainToAGUIMessage` (system
   messages filtered) instead of the adapter's conversion, which mangled/truncated
   multi-tool-call and subagent messages — a bad snapshot replaces the client's whole
   message list (thread connect replays, subgraph switches, run end). Falls back to the
   adapter's version on failure.

Requests flow: **browser → /api/copilotkit → LangGraph agent → LLM**.

### Agent entry point (`agent/main.py`)

Uses `deepagents.create_deep_agent` (not `langchain.agents.create_agent`). Registers
MCP tools and four subagents (`discover_dataset_agent`, `visualize_sampletable_agent`,
`seurat_qc_agent`, `seurat_prep_agent`):

| Tool | Purpose |
|------|---------|
| `check_mcp` | Checks whether the MCP server (`SC_MCP_SERVER`) is configured and alive |
| MCP tools (via `get_mcp_tools`) | All 11 tools from the `smart-cyto-main` MCP server (see the table below) |
| `ask_user_question` (frontend HITL tool) | Registered by `useHumanInTheLoop` in `src/hooks/use-ask-user-question.tsx` and forwarded to the agent via AG-UI. Pops up an inline question card with options (+ Other free text, Skip) in the chat; the user's choice returns as the tool result |
| `start_async_task` / `check_async_task` | Built into deepagents' `AsyncSubAgentMiddleware` (added because the agent registers async subagents). `start_async_task(subagent_type=…)` launches an async subagent and returns a task id; `check_async_task(task_id=…)` returns its status/result |

The agent uses three middleware layers:

| Middleware | Purpose |
|------------|---------|
| `AutoCheckAsyncTasksMiddleware` | Polls running async subagent tasks before each model call, updating `state["async_tasks"]` so the frontend always sees live status |
| `CopilotKitMiddleware` | Bridges LangGraph state with CopilotKit's frontend agent hooks |
| `AutoTitleMiddleware` | Auto-generates a 2-5 word thread title after the first user/assistant exchange. Runs title generation on a background thread (sync) or asyncio task (async) to avoid blocking the agent. Persists via `upsert_session()` and skips if a title already exists. |

`create_deep_agent` also appends `AsyncSubAgentMiddleware` itself (deepagents
0.5.3, `graph.py`) when async subagents are registered — that middleware is what
contributes the `start_async_task` / `check_async_task` tools and the
`state["async_tasks"]` state key.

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
objects back into the API request dict. Wired as a side effect in
`agent/src/patches/__init__.py` (no-op when langchain-deepseek isn't installed).
See LangChain issue #34166 and PR #34516.

### Deepagents async subagent patch (`agent/src/patches/`)

The `agent/src/patches/` package applies import-time monkey-patches to third-party
libraries. It's imported as a side effect at the top of `main.py` before
`create_deep_agent` is called. Each sub-module is idempotent.

#### `deepagents_async.py` — session_id sharing for async subagents

Without this patch, `deepagents`' `start_async_task` creates a brand-new `thread_id`
for each async subagent. The `_inject_session_id` MCP interceptor then injects that
*subagent* thread_id as `session_id` into tool calls — but session-scoped data
(sample table, working directory, R daemon DB) lives under the *parent* agent's
thread_id. The subagent can't find anything.

The patch fixes this with two hooks:

1. **`_ClientCache` wrapper**: Every client's `runs.create()` injects a `session_id`
   from a `contextvars.ContextVar` into the run `config`.
2. **`_build_async_subagent_tools` wrapper**: Every async subagent tool sets that
   context variable from `runtime.config["configurable"]["thread_id"]` (the parent's
   thread_id) before the underlying tool function executes.

Result: `_inject_session_id` finds the parent's `session_id` in
`runtime.config.configurable.session_id` — the subagent transparently shares the
parent's session-scoped data.

---

## MCP server design (cloud-deployable)

The agent uses five **FastMCP** servers, each with its own `mount_path`, that can run in
**two transport modes** — local or cloud:

| Server | Mount path | Tools |
|--------|-----------|-------|
| `main` | `/main` | `get_current_time`, `get_seurat_object_status`, `edit_sampletable`, `list_seurat_functions`, `validate_seurat_function`, `get_seurat_function_args`, `call_seurat_function`, `run_r_code`, `list_scplotter_functions`, `validate_scplotter_function`, `get_scplotter_function_args`, `call_scplotter_function`, `mutate_meta`, `build_report`, `list_artifacts`, `preview_artifact`, `get_insight_context`, `search_literature`, `write_literature_synthesis` |
| `discover_dataset` | `/discover_dataset` | `discover_dataset` |
| `visualize_sampletable` | `/visualize_sampletable` | `read_sampletable`, `list_plot_functions`, `validate_selected_plot_function`, `get_plot_function_args`, `call_plot_function` |
| `seurat_qc` | `/seurat_qc` | `get_load_seurat_args`, `load_seurat`, `run_qc`, `run_qc_report`, `get_contam_args`, `run_contam_correction`, `get_doublet_args`, `run_doublet_detection`, `get_qc_args` |
| `seurat_prep` | `/seurat_prep` | `get_seurat_prep_args`, `run_seurat_prep`, `run_seurat_clustering`, `get_cluster_markers`, `set_cell_types`, `get_de_args`, `run_de`, `list_enrichment_gene_sets`, `get_enrichment_args`, `run_enrichment` |

`get_insight_context`, `search_literature` (Europe PMC) and
`write_literature_synthesis` are **insights-only**: `agent/main.py` filters them out of the
main agent, which must delegate research to `insights_agent`. External literature is
rendered in its own report lanes, never mixed into dataset-derived results.

The Seurat loading / QC / report tools live **only** on the `seurat_qc` server —
the main agent physically cannot call them and must delegate the whole
load/QC/report flow to the `seurat_qc_agent` async subagent (see below), which
keeps the chat responsive while the heavy R work runs in the background. The
clustering tools live **only** on the `seurat_prep` server, and the main agent
delegates clustering to the `seurat_prep_agent` async subagent the same way.
The cell-type annotation tools live there too (see
[LLM cell-type annotation](#llm-cell-type-annotation)).

### Dual transport architecture (`agent/src/mcp_server/__init__.py`)

The `_connection()` function selects transport at runtime based on `SC_MCP_SERVER`:

- **`SC_MCP_SERVER` SET → streamable HTTP**: Tools are exposed over HTTP at
  `{SC_MCP_SERVER}{mount_path}`. The MCP servers can run as a standalone cloud
  deployment (e.g. Railway, Fly.io) with `mcp.run(transport="streamable-http")`.
  The agent connects via `langchain-mcp-adapters` `MultiServerMCPClient`.

- **`SC_MCP_SERVER` NOT SET → STDIO**: Each MCP server is spawned as a Python
  subprocess (`python -m src.mcp_server.{module}`). `SC_*` env vars are explicitly
  forwarded. The subprocess detects `__MCP_SERVER=1` to skip client-side imports.

- **The session-file paths follow the same switch.** The artifact listing
  (`/artifacts/{session_id}`), its preview and `/resource/{path}` live in
  `mcp_server/artifacts.py` (tools `list_artifacts` / `preview_artifact` plus the
  three HTTP routes). With `SC_MCP_SERVER` set, `session_server.py` proxies them
  to the MCP host, so a split deployment keeps every session file on the MCP
  side and the agent host never reads one — `MCP_WORKDIR` there is only the
  fallback root. `python -m src.mcp_server.<name> --http` (or
  `SC_MCP_TRANSPORT=http`, `SC_MCP_HOST` / `SC_MCP_PORT`) runs any server
  standalone.

This dual design means the **same tool code runs in both local dev and cloud
production** — only the transport layer changes.

### session_id injection interceptor

An `MCPToolCallRequest` interceptor (`_inject_session_id`) automatically injects
`session_id` from the LangGraph runtime into every MCP tool call. Resolution order:

1. `runtime.config.configurable.session_id` — set by the parent agent when spawning
   an async subagent (via the deepagents_async patch), so the subagent shares the
   parent's session-scoped data.
2. `runtime.execution_info.thread_id` — fallback for the main agent (no explicit
   `session_id` configured).

The LLM never needs to know or pass session IDs — they're transparently provided
by the framework, ensuring data isolation per conversation thread.

### MCP tools as subagent graphs

`discover_dataset_agent`, `visualize_sampletable_agent`, `seurat_qc_agent`, and
`seurat_prep_agent` are separate LangGraph agents whose tools come entirely from
MCP servers (`get_mcp_tools("smart-cyto-discover_dataset")`,
`get_mcp_tools("smart-cyto-visualize_sampletable")`,
`get_mcp_tools("smart-cyto-seurat_qc")`, and
`get_mcp_tools("smart-cyto-seurat_prep")`, respectively). This means the
subagents' tools can be served from a cloud MCP server — the subagent graph runs locally
but its tools execute remotely, enabling compute-heavy work to be offloaded.

The `seurat_qc_agent`'s tools (Seurat loading + QC + report) and the
`seurat_prep_agent`'s tools (clustering) exist **only** on their own servers, so
the main agent must delegate those flows to the async subagents —
delegation is enforced by tool availability, not just prompt instructions.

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

Each detector provides `can_handle(path)` and `extract_sample_name(path)`.
`discover_dataset` resolves the path it is given: `~` is expanded and a
**relative** path resolves against `SC_MCP_WORKING_DIRECTORY` (the data
directory) — not against the MCP subprocess's CWD; absolute paths are used
as-is. The response's `workdir` and message name the resolved path. Found
datasets are written to a per-session `samples.tsv` file for downstream tools.
When that file already exists, the scan is **merged onto it by `Sample`**
instead of overwriting it: the scan's own columns (`RNAData`, `Format`) come
from the new scan, columns attached since the last scan (`Group`, clinical
columns from `edit_sampletable`) are preserved, new samples are appended, and
the response reports `preserved_columns`, `added_samples` and
`dropped_samples`.

### Resource serving (plot PNGs)

Plot results from the R daemon are saved as PNG files on disk. The flow:

1. **R daemon** saves the plot PNG and returns `plot://<absolute-path>`
2. **MCP tools** (`call_plot_function`, `call_scplotter_function`, `run_qc_report`,
   etc.) convert `plot://` to a `/resource/` URL path
3. **Next.js** proxies `/resource/{path}` to the agent server at request time
   (`src/app/resource/[[...path]]/route.ts`, resolving the agent URL via
   `src/lib/agent-url.ts`)
4. **`session_server.py`** (`GET /resource/{path}`) serves the file from the local
   filesystem via `FileResponse` — restricted to paths under the working directory —
   or proxies to the MCP host when `SC_MCP_SERVER` is set (see the dual transport
   section)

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

- **`calls`**: Job queue — `id`, `function`, `args` (JSON), `status` (pending/running/done/error/cancelled), timestamps, `error`, `result`
- **`daemon_state`**: Key-value store for `pid` and `heartbeat` (epoch timestamp)

### Lifecycle

1. **First call**: `call_rfunction()` checks `_daemon_alive()` → false → spawns
   `Rscript daemon.R <db_path>` via `asyncio.create_subprocess_exec()`. If a
   `setup` string is provided (R code), it's enqueued as a `.setup` call first
   (evaluates code in `.GlobalEnv`).

2. **Subsequent calls**: Same daemon process handles new jobs. Data/packages
   loaded by `setup` remain in memory — **no reload needed**.

3. **Liveness**: The daemon writes `Systime()` to `daemon_state.heartbeat` every
   second, but Python bases liveness on the PID alone (`os.kill(pid, 0)`). The
   heartbeat freezes during any long call (it's written only between calls), so
   staleness must not be treated as death — doing so relaunched a second daemon
   on the same DB and split the job queue (and the `.GlobalEnv` state) between
   two processes. A PID that no longer exists still fails fast.

4. **Idle shutdown**: After `--stop-after` seconds (default 3600) with no pending
   calls, the daemon exits cleanly (`DELETE FROM daemon_state`, disconnect DB).
   A daemon keeps its loaded object resident, so it holds ~1 GB for that whole
   idle window. Nothing reaps daemons in production, so they accumulate — one
   per session/tag that has been used and gone quiet. Run
   `scripts/reap-daemons.sh` (idle-only by default, `--all`, `--dry-run`,
   `--idle-min=N`) after heavy test runs or long sessions; it skips any daemon
   with a `pending`/`running` call. And do **not** run two R-heavy jobs at once
   (two full pytest runs, a test run beside a real analysis): the peak is what
   OOMs the host, and on WSL an OOM kill can leave the VM wedged. The pytest
   suite reaps its own daemons per test (`tests/conftest.py:42-60`), so a test
   run no longer needs the reaper — but a session left behind still does.

5. **Crash recovery**: If the daemon dies mid-call, Python marks the call as
   `error` with "R daemon died unexpectedly". The next `call_rfunction` invocation
   auto-relaunches and re-runs setup.

6. **Status-guarded claim**: The daemon claims a row with
   `UPDATE … SET status='running' WHERE id=? AND status='pending'` and executes it
   only when the update affected exactly one row.

7. **Cancelled-call semantics**: When a call hits its Python-side deadline,
   `call_rfunction` flips the row to `cancelled` *only if it is still `pending`*
   — the daemon (per #6) then never executes it. The raised message says which
   case applies: cancelled while queued (will not run), or already `running`
   (still completes in the background, result discarded). When another call holds
   the session, the message names it — e.g. `timed out after 600s — the R session
   is busy with call #12 (run_seurat_prep, running since 20:31:02)` — so a timeout
   spent queueing behind prep/QC is not reported as an analysis failure.

### `r:` prefix protocol

JSON can't represent R objects (data frames, matrices). When a function argument
value is a string starting with `r:`, the daemon evaluates the remainder as R code
in `.GlobalEnv`. For example, `"r:data"` passes the in-memory R `data` variable
directly — avoiding serialization of potentially huge data frames.

### Plot fallback (ggplot objects)

ggplot and other plot objects can't be serialized to JSON. When `jsonlite::toJSON`
fails, the daemon saves the plot as a PNG file to disk and returns `plot://<absolute-path>`.
The `call_plot_function` MCP tool converts this to a `/resource/` URL path, which
Next.js proxies to the agent server. `session_server.py` serves the file directly
via `FileResponse`. The frontend renders it as `![title](/resource/...)`.

### Setup reuse pattern

The `visualize_sampletable_agent` exemplifies the memory-efficient pattern:
```python
setup = (
    f"library(plotthis)\n"
    f"data <- read.csv('{table_path}', sep='\\t', check.names=FALSE)\n"
)
```
The `library(plotthis)` and CSV reading happen **once** when the daemon launches.
All subsequent `call_plot_function` calls (different plot types, different
parameters) execute instantly on the in-memory data frame. Tools that need to
(re)load R code into the daemon pass `force_setup=True` (e.g. `run_qc_report`
re-`source()`s `qc_report.R` before each call) — the daemon's `.GlobalEnv`,
including the loaded Seurat object, survives.

Seurat objects persist in the daemon's `.GlobalEnv` as `seurat_obj` (the daemon
stores any `Seurat`-class result there and returns a status string instead).
Downstream calls reference it via the `r:` protocol — `"r:seurat_obj"`.

### Seurat object persistence (qs2)

Beyond the in-memory `.GlobalEnv` copy, the session's Seurat object is persisted
to `seurat_object.qs2` in the session's working directory
(`{MCP_WORKDIR}/.smart-cyto/{session_id}/`), using `biopipen.utils`'s
`save_obj()` / `load_obj()` with `type="qs2"` — the same pattern as
`samples.tsv` (see [seurat_persist.R](agent/src/mcp_server/seurat/seurat_persist.R)):

- **`load_seurat`** saves the QC'd object to `seurat_object.qs2` right after
  loading (Call 2 on the same daemon: `smartcyto_save_seurat`). The save is
  retried once; `persisted: true/false` is always returned and a failure is
  reported as a `WARNING:` note (the object would otherwise be lost when that
  R session exits).
- **`run_seurat_prep`** overwrites `seurat_object.qs2` with the clustered
  object when clustering finishes.
- **Autosave on modification** — a `call_seurat_function` /
  `call_scplotter_function` whose R function returns a `Seurat` object is a
  modification; the daemon's Seurat-capture branch then calls
  `smartcyto_autosave()`, which saves it to the same qs2 file inside
  `tryCatch`. The tool result carries `object_modified: true` plus `persisted`
  and a `note`; ordinary (read-only) results carry `object_modified: false`.
  Every `seurat_analysis` setup runs `smartcyto_register_qs2('<qs2_file>')`
  to arm this (`.smartcyto_autosave_enabled` defaults to TRUE). A failed
  autosave never fails the call — it is reported as `persist_error`.

Each save also writes a **stage sidecar** `seurat_object.json` beside the qs2
file (best-effort, in `tryCatch`) with `stage`, `saved_at` (ISO-8601 UTC),
`n_cells`, `n_features`, `reductions`, `has_clusters` and `size_bytes`. Callers
pass the stage: `load_seurat` → `"loaded"`, `prep.R` → `"prepared"`, autosave →
`"modified"`. `get_seurat_object_status` reads it to report the stage
(`"unknown"` when the sidecar is missing or unreadable — found/not_found is
unchanged).
- **`smartcyto_reload_seurat(qs2_file)`** — mtime-guarded reload: reloads
  `seurat_obj` from the qs2 file into `.GlobalEnv` **only when** the file is
  newer than the in-memory object (or when nothing is in memory yet). A no-op
  when the file is missing. This is what forces every agent's R session to see
  the latest persisted object after `seurat_prep_agent` overwrites the file —
  the guard is part of the setup string of every `seurat_analysis` daemon call
  (`call_seurat_function`, `call_scplotter_function`, `run_qc_report`,
  `run_seurat_prep`), which run with `force_setup=True`.
- **`get_seurat_object_status`** (main server) reports whether
  `seurat_object.qs2` exists — the main agent calls it to decide whether to
  delegate loading (`not_found`) or start analysis directly (`found`) — and,
  on `found`, the stage recorded in the sidecar (`stage`, `saved_at`,
  `has_clusters`, `reductions`; `stage: "unknown"` without a readable sidecar).

### `run_r_code` — the guarded R escape hatch

The catalog tools cannot express every question (summarising a metadata
column, a quick statistic). `run_r_code(code, session_id)` on the **main**
server evaluates a short snippet in the session's R session, via
`smartcyto_run_code` in `seurat/run_code.R` — sourced by the same setup
strings that source `seurat_persist.R`, so `seurat_obj` is reachable and the
daemon's Seurat-capture + autosave path (G1) applies unchanged to a snippet
that returns a `Seurat` object. The result passes through the daemon
untouched apart from the usual `plot://` → `/resource/` conversion, and
always carries `executed`.

Guards, all best-effort — this is a **guard, not a sandbox**, so
`SC_ALLOW_R_CODE` (not the denylist) is the real control:

- A static denylist checked on **both** sides: in the tool before anything is
  enqueued, and again inside `smartcyto_run_code` via `grepl` (defense in
  depth — a caller reaching the daemon directly is still refused). Covers
  `system(`, `system2(`, `shell(`, `pipe(`, `download.file(`, `url(`,
  `socketConnection(`, `install.packages(`, `dyn.load(`, `quit(`, `q(`,
  `setwd(`, `unlink(`, `file.remove(`, `file.rename(`, `writeLines(`,
  `write.csv(`, `write.table(`, `saveRDS(`, `Sys.setenv(`, `options(`,
  `eval(parse(`, `parse(text =`, backticks, `:::`, `Rscript`, an absolute
  `source(`, plus `.GlobalEnv`/`.smartcyto_`, subscript assignment
  (`x[[1]] <- 2`) and bare path literals. A denied pattern raises with the
  pattern name and never executes.
- A 4000-character cap and a non-empty check.
- `SC_ALLOW_R_CODE` — enabled by default; `false` (any case) returns a
  `disabled` result without touching the daemon.
- An audit line per attempt (outcome + snippet truncated to 200 chars) in
  the daemon log (`seurat_analysis.log`, next to the tag's SQLite DB).

### Parameter guard (`agent/src/mcp_server/param_guard.py`)

The same failure class from the other side: a wrong **argument name** is
swallowed by R's `...` and the call returns `success` with a result that
silently ignored it — `scplotter::CellDimPlot(group.by = "celltype")` plotted
cluster identity under a "cell types" title, and an invalid column name there
raised nothing. Before dispatching, `call_seurat_function` and
`call_scplotter_function` (catalog `seurat` / `scplotter`) and
`run_seurat_prep` (`SeuratPrep`) check the caller's keys against the
function's own `.md` doc:

- a key that normalizes (`.`/`-`/`_` are equivalent) to a documented argument
  spelled differently — `group.by` vs `group_by` — is an **error** naming the
  documented spelling, as is a `difflib` near-miss (cutoff 0.75, e.g.
  `n_pcs` → `npcs`);
- anything else undocumented is a **warning** only (it may be a legitimate
  `...` passthrough), so the call still runs and the response carries
  `warnings`;
- an error is returned in the `run_r_code` rejection shape
  (`{"status": "error", "guard": "unknown_argument", ...}`) with the sorted
  documented list, and R is never called.

Note the check is per catalog, not global: `group.by` is correct for
`FindAllMarkers` (Seurat documents it) and wrong for `CellDimPlot`. The
argument list is read from the doc's `Arguments` section, which comes in
three shapes (man-page, markdown table, bullet list) — the parser detects
which one a doc uses, and an unreadable/missing doc yields an empty set
(the guard then stays silent rather than inventing an error).

### The `r:` argument form

A string argument starting with `r:` is evaluated as R code in `.GlobalEnv`
by the daemon (`daemon.R:223`), which is how in-memory objects and R
expressions are passed as JSON — `{"dims": "r:1:30"}`, `{"object":
"r:seurat_obj"}`. Any other string is passed through verbatim, so a bare
`"1:30"` fails inside R. The footnote appended by the arg-listing tools
(`get_seurat_function_args`, `get_scplotter_function_args`,
`get_plot_function_args`) states this, since that is the artifact the agent
reads when choosing argument values.

A successful `call_seurat_function` whose `params` name features (a JSON
list, or an `r:` expression with quoted names) additionally checks which of
them are absent from the object (one extra daemon call,
`smartcyto_missing_features`) and reports `missing_features` plus a note when
any are — Seurat's feature-taking functions silently ignore genes that are
not in the object. Nothing missing, no object loaded or no feature list means
no warning, and a failure in the check never turns a successful call into an
error.

See [docs/design/data-object-lifecycle.md](docs/design/data-object-lifecycle.md)
for the full stage-by-stage lifecycle, the daemon contract, and the conformance audit.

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
- Uses a **discovery-then-execute** pattern: `read_sampletable` (inspect columns) → `list_plot_functions` (search catalog) → `call_plot_function` (render plot)
- `call_plot_function` bridges to the R daemon via `call_rfunction()`
- The plotthis function catalog (`agent/src/mcp_server/plotthis/functions.json`) has 31 functions with parameter metadata in JSON
- Plot results are returned as `/resource/` URL paths that Next.js proxies to the agent server, which serves them from its own filesystem or from the MCP host when `SC_MCP_SERVER` is set
- Uses the `viz_sampletable` R daemon — a separate daemon from `seurat_analysis`,
  so sample-table plots run concurrently with Seurat loading/QC

**`seurat_qc_agent`** ([agent/src/subagents/seurat_qc.py](agent/src/subagents/seurat_qc.py)):
- Handles the whole **load → QC → report** flow: `get_load_seurat_args` → `load_seurat` → `run_qc_report`
- Its tools live **only** on the `seurat_qc` MCP server, so the main agent must
  delegate via `start_async_task(subagent_type="seurat_qc_agent")` — delegation
  is enforced by tool availability, not prompt instructions
- Uses the same `seurat_analysis` R daemon tag as the main agent's
  `call_seurat_function` / `call_scplotter_function` — the subagent shares the
  parent's session (via the deepagents_async patch), so `seurat_obj` loaded by
  the subagent persists for the main agent's downstream analysis
- `load_seurat` also saves the QC'd object to `seurat_object.qs2` (via
  `smartcyto_save_seurat`), so later agents can reload it from disk
- The main agent returns control immediately after launching and presents the
  QC summary + report link when the user asks (via `check_async_task`)

**`seurat_prep_agent`** ([agent/src/subagents/seurat_prep.py](agent/src/subagents/seurat_prep.py)):
- Runs **unsupervised clustering** on the persisted Seurat object:
  `get_seurat_prep_args` → `run_seurat_prep` (NormalizeData →
  FindVariableFeatures → ScaleData → RunPCA → FindNeighbors → FindClusters,
  one pass per resolution → RunUMAP, dims 1:npcs, skippable with
  `run_umap = false`), so the prepared object carries `pca` + `umap`
- Its tools live **only** on the `seurat_prep` MCP server, so the main agent
  must delegate via `start_async_task(subagent_type="seurat_prep_agent")`
- Uses the same `seurat_analysis` R daemon as everything else; errors cleanly
  if `seurat_object.qs2` does not exist (load must run first)
- On success it **overwrites `seurat_object.qs2`** with the clustered object —
  every other agent's R session reloads it on its next call (mtime guard, see
  "Seurat object persistence (qs2)")
- The main agent returns control immediately after launching and presents the
  cluster summary when the user asks (via `check_async_task`)

### LLM cell-type annotation

The MCP tools have **no LLM ability** — they are deterministic tool servers,
and no tool here calls a model or the network. Annotation is therefore a
**tool ↔ agent round trip** *inside* the `seurat_prep_agent` run, so clustering
and annotation happen in one background task:

1. **`get_cluster_markers`** runs `Seurat::FindAllMarkers` on the session's
   object (via `celltype.R`'s `smartcyto_get_cluster_markers`) and returns each
   cluster's top-N positive markers, the full marker table written to
   `{session}/cluster_markers.csv`, and a **ready-to-answer prompt** built in
   Python by `build_celltype_prompt()`.
2. **The agent answers that prompt with its own knowledge.** The subagent's
   `create_deep_agent` graph has the session's model — that LLM call happens in
   the agent's own ReAct loop, never in a tool. The prompt states the output
   contract (exactly N lines, one per cluster, same order, plain names,
   mixtures allowed) because without it models add preambles or wrap lines.
3. **`set_cell_types`** takes the agent's `{"<cluster>": "<cell type>"}` JSON,
   validates it in Python and again in R against the object's real cluster
   levels, and writes a `celltype` factor column via
   `smartcyto_set_cell_types`. That function **returns the object**, so the
   daemon's Seurat-capture branch fires and autosaves it to
   `seurat_object.qs2` (stage `modified`) — the annotated object becomes the
   new canonical prepared object. The tool reports `object_modified` /
   `persisted` / `note` exactly like `call_seurat_function`. The full mapping
   (tissue, per-cluster names, timestamp) is also written to
   `{session}/cell_types.json` for auditability.

The prompt convention is borrowed from LLMCelltype (`R/llmcelltype.R`): keep
**positive** markers only (`avg_log2FC > 0`), order by cluster then descending
`avg_log2FC`, keep the top N (default 10) per cluster, and build one
`"<cluster>:<gene1,gene2,...>"` row per cluster. Its hallucination caveat is
carried verbatim into the tool docs, the returned instructions and the subagent
prompt: *"It is always recommended to check the results returned by the model
in case of AI hallucination, before going to downstream analysis."* The names
are an LLM-derived proposal, so the main agent presents them as one and offers
to revise — re-annotation is just another delegated prep task.

The stage sidecar gains `has_celltype` (+ `n_celltypes`) on every save, and
`get_seurat_object_status` reports both, so the main agent can tell whether an
object is annotated before it plots `group.by = "celltype"`.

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
    "visualize_sampletable_agent": "./src/subagents/visualize_sampletable.py:graph",
    "seurat_qc_agent": "./src/subagents/seurat_qc.py:graph",
    "seurat_prep_agent": "./src/subagents/seurat_prep.py:graph"
}
```

The `langgraph.json` also configures:
- **Checkpointer**: `"checkpointer": {"path": "./src/sqlite_checkpointer.py:create_checkpointer"}`
- **HTTP app**: `"http": {"app": "./src/session_server.py:app"}` — mounts the session
  server (sessions REST API + `/resource/` file serving) at the agent root
- **Env file**: `"env": "../.env"` — loads the parent `.env` file for the agent server

---

## State persistence

### Checkpointer (`agent/src/sqlite_checkpointer.py`)

`AsyncSqliteSaver` persists graph checkpoints to `~/.smart-cyto/sessions/checkpoints.db`.
This means conversation state survives server restarts.

### Session metadata

The same SQLite database has a `sessions` table (`thread_id`, `name`, `created_at`,
`updated_at`). The `session_server.py` FastAPI app provides REST endpoints
(`GET/POST/PATCH/DELETE /sessions`) that the Next.js frontend proxies — replacing
the LangGraph Platform's unreliable in-memory `/threads` endpoints. It also serves
plot PNGs via `GET /resource/{path}` for visualization results, and lists a
session's generated files via `GET /artifacts/{session_id}` for the artifact panel.

---

## Frontend layout

- `layout.tsx`: Wraps the app in `CopilotKit` provider (`runtimeUrl="/api/copilotkit"`) and `ThemeProvider`
- `page.tsx`: Renders `SmartCytoLayout` (chat + sidebar) with `CopilotChat`
- `SmartCytoLayout`: Three columns — sessions/subagents on the left, the chat in
  the middle, session artifacts on the right (collapsible, hidden below `lg`,
  state persisted in `localStorage`)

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
                    ├─ attachments disabled (the custom ChatLayout receives
                    │  no attachment props, so files would attach with no
                    │  visible queue or way to remove them — see page.tsx)
                    ├─ children → <ChatLayout>   // src/components/chat-layout/
                    │    ├─ suggestion pills above the input
                    │    └─ /resource/*.html links open in a report popup iframe
                    └─ renders messages, generative UI, tool calls
                         └─ ask_user_question calls render the inline
                            AskUserQuestionCard (options + Other free text +
                            Skip); after answering, a compact Q&A record stays
                            in the transcript. Registered by useAskUserQuestion
                            (src/hooks/use-ask-user-question.tsx), called from
                            HomePage (page.tsx)

               ┌── RIGHT SIDEBAR (artifacts for the current session)
               └─ <ArtifactPanel sessionId={currentSessionId} />
                    ├─ useArtifacts (src/hooks/use-artifacts.ts) polls
                    │  /api/artifacts/<session_id> every 5s while open
                    ├─ groups: Plots (thumbnails, click to enlarge) / Tables /
                    │  Objects / Reports & data / Session files (collapsed)
                    └─ every row links to /resource/<path> for download
```

### State flow

Agent state lives in the LangGraph backend. The frontend reads via `agent.state` and
writes via `agent.setState()`. The agent can also modify state via tools. CopilotKit
syncs bidirectionally. The selected session id is persisted to localStorage
(`smart-cyto:current-session`) so a page reload restores the last-viewed session
instead of jumping to the most-recently-updated one; the sidebar polls every 5s
(max 60s) until the auto-generated title lands.

### API routes

| Route | Method | Purpose |
|-------|--------|---------|
| `/api/copilotkit/[[...slug]]` | GET, POST | CopilotKit runtime; creates `LangGraphAgent` (graphId `main_agent`, with `AutoStopAgentRunner`), applies the four monkey-patches above |
| `/api/sessions/[[...slug]]` | GET, POST, PATCH, DELETE | Session CRUD; proxies to agent's SQLite-backed `/sessions` with platform `/threads` fallback |
| `/api/sessions/{id}/state` | GET | Returns thread messages (converted to AG-UI format) and `async_tasks` |
| `/api/subagent-status` | POST | Polls LangGraph run status for active async subagent tasks |
| `/api/subagent-result` | GET, POST | Fetches a completed async subagent run's result |
| `/api/artifacts/[[...slug]]` | GET | Proxies the current session's artifact listing from the agent server (see below) |
| `/resource/[[...path]]` | GET | Proxies plot PNGs to the agent server at request time (see below) |

### Resource proxy

`src/app/resource/[[...path]]/route.ts` proxies `/resource/*` to
`${getAgentUrl()}/resource/{path}` at request time (`getAgentUrl()` resolves
`SC_AGENT_URL || AGENT_URL || LANGGRAPH_DEPLOYMENT_URL || http://localhost:8123`),
so plot PNGs served by `session_server.py` are accessible at the same path on the
Next.js origin — no build-time rewrites.

### Artifact proxy

`src/app/api/artifacts/[[...slug]]/route.ts` proxies `/api/artifacts/<session_id>` to
`${getAgentUrl()}/artifacts/<session_id>` with the same request-time pattern and status
passthrough. The agent's `session_server.py` walks
`{SC_MCP_WORKING_DIRECTORY}/.smart-cyto/<session_id>/` (≤ 3 levels, symlinks escaping the
session dropped), classifies each file (`plot`/`table`/`object`/`report`/`data`/`log`/
`internal`) and returns `{name, rel_path, url, kind, ext, size, mtime}` — `url` is the
existing `/resource/<abs path>` form, so no new URL scheme. A missing session directory
returns `[]`; a session id that is not a single path segment (`..`, `a/b`) returns 404.
Filenames are discovered by the walk, never a hardcoded list: the plot directory is named
after the daemon tag and new tools add new files.

---

## Docker / production

In Docker, `langgraph-cli dev` is unavailable (requires Docker-in-Docker). Instead:
1. The agent is deployed separately (via `langgraph up` or LangGraph Cloud)
2. The Docker image contains only the Next.js frontend
3. `entrypoint.sh` starts Next.js standalone on port 3000

The `docker-compose.test.yml` stack defines four services: `aimock` (mock LLM),
`agent` (LangGraph agent with Dockerfile.agent), `app` (Next.js frontend with
Dockerfile.app), and `tests` (Playwright smoke tests, mounting
`../../../showcase/tests` — a path outside this repo).

---

## Environment variables

| Variable | Purpose |
|----------|---------|
| `SC_LLM_MODEL` | **Required.** Model name (e.g. `deepseek-v4-pro`) |
| `SC_LLM_PROVIDER` | Provider for `init_chat_model` (openai, deepseek, groq, etc.) |
| `SC_LLM_BASE_URL` | Custom API base URL |
| `SC_LLM_API_KEY` | API key |
| `SC_LLM_TEMPERATURE` | Model temperature |
| `SC_TESTING` | Set to `true` to use `MockModel` |
| `SC_WORKING_DIRECTORY` | Agent working directory (default: `~/.smart-cyto`) |
| `SC_MCP_WORKING_DIRECTORY` | Data directory for MCP tools; scanned for scRNA-seq datasets (default: `./workdir`) |
| `SC_MCP_SERVER` | External MCP server URL; when set, uses streamable HTTP instead of STDIO **and** the session-file paths (artifact listing, preview, `/resource`) are served from the MCP host instead of the agent's disk |
| `SC_ALLOW_R_CODE` | Enabled by default; set to `false` to disable the `run_r_code` tool (it returns a `disabled` result without touching the daemon) |
| `SC_AGENT_URL` | Agent server URL for both middleware and config (default: `http://localhost:8123`) |
| `AGENT_URL` | Agent server URL for frontend API proxies (default: `http://localhost:8123`) |
| `LANGGRAPH_DEPLOYMENT_URL` | Fallback agent URL for frontend (default: `http://localhost:8123`) |
| `LANGSMITH_API_KEY` | LangSmith tracing (optional) |
| `LANGSMITH_PROJECT` | LangSmith project name (optional) |
| `LANGSMITH_TRACING` | Set to `true` to enable LangSmith tracing |
| `LANGSMITH_ENDPOINT` | Custom LangSmith endpoint (optional) |
| `COPILOTKIT_TELEMETRY_DISABLED` | Set to `true` to disable telemetry |

### How `resolve_workdir` works

`config.py`'s `resolve_workdir()` handles a quirk of `langgraph-cli dev`: the agent
process runs with CWD inside `agent/`, but the user runs commands from the repo root.
Relative paths (like `./workdir`) are resolved relative to the repo root when CWD is
`agent/`, preventing nested `agent/workdir/` directories.
