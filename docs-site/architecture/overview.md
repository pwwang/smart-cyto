# Architecture Overview

Smart-Cyto separates the interactive chat UI, LangGraph agent orchestration, MCP tool execution, and long-lived R compute into clean layers that can run either on a single workstation or split across a container stack or HPC cluster.

## Request & data flow

```mermaid
sequenceDiagram
    participant B as Browser
    participant UI as Next.js UI (:3000)
    participant AG as LangGraph Agent (:8123)
    participant MCP as FastMCP Server(s)
    participant R as R Daemon (daemon.R)

    B->>UI: Send chat message
    UI->>AG: POST /api/copilotkit (with auth cookie/Bearer)
    AG->>AG: ModeMiddleware, TodoList, UserMemory, AutoTitle
    AG->>MCP: Call tool (_inject_session_id adds session_id & user header)
    MCP->>R: Insert row into SQLite `calls` table
    R->>R: Execute R/Seurat call, keep `seurat_obj` in memory
    R-->>MCP: Update `calls` row (done/error) + save qs2/plots
    MCP-->>AG: Structured tool result
    AG-->>UI: Streamed response + HITL cards / suggestions
    UI->>AG: GET /artifacts/{session_id}, GET /resource/{path}
    AG-->>UI: Artifact list, previews, plot images, report.html
```

## Directory layout

```text
├── src/                        # Next.js 16 frontend (React 19, Tailwind v4)
│   ├── app/
│   │   ├── page.tsx            # Chat workspace + session & artifact sidebars
│   │   ├── api/artifacts/      # Artifact listing & preview proxy
│   │   ├── api/auth/           # Auth proxy (/auth/*)
│   │   ├── api/copilotkit/     # CopilotKit runtime ↔ LangGraph bridge
│   │   ├── api/sessions/       # Session CRUD proxy
│   │   ├── api/subagent-*/     # Async subagent status & result polling
│   │   └── resource/           # Plot/report proxy to agent server
│   ├── components/             # Chat layout, artifact panel, session list,
│   │                           #   subagent monitor, auth controls, generative UI
│   ├── hooks/                  # Session context, artifacts, suggestions, theme,
│   │                           #   propose-plan, ask_user_question HITL hook
│   └── lib/                    # agent-url.ts, auth.ts, plan/mode/session helpers
├── agent/                      # Python 3.13 LangGraph agent
│   ├── main.py                 # Main deepagents ReAct graph
│   ├── langgraph.json          # 9 graphs, SQLite checkpointer, HTTP app config
│   ├── pyproject.toml          # Agent dependencies (managed with uv)
│   └── src/
│       ├── config.py           # Role-aware env loader & model initialization
│       ├── mcp_hub.py          # Entrypoint: python -m src.mcp_hub
│       ├── mcp_token.py        # Entrypoint: python -m src.mcp_token
│       ├── session_server.py   # Auth, sessions, /resource/, /artifacts/ routes
│       ├── sqlite_checkpointer.py # Persistent AsyncSqliteSaver checkpointer
│       ├── users.py            # SQLite user accounts & SHA-256 hashed API tokens
│       ├── user_memory.py      # Per-user MEMORY.md middleware & tools
│       ├── mode_middleware.py  # Composer mode enforcement (ask / plan / agent)
│       ├── auto_title_middleware.py # Automatic session titling
│       ├── subagents/          # 8 subagent modules (7 async/sync + suggest)
│       ├── prompts/            # Markdown system prompts
│       ├── patches/            # Import-time deepagents / AG-UI patches
│       ├── improvements/       # Self-improvement journal, detectors & writers
│       └── mcp_server/         # 6 FastMCP servers, R daemon, catalogs, tests
├── docker/                     # Conda env specs, cleanup manifest, entry-agent.sh
├── scripts/                    # Dev setup/run scripts, cluster/Slurm helpers,
│                               #   e2e-suite, R catalog refresh scripts
├── Dockerfile                  # Frontend standalone image
├── Dockerfile.base             # Base conda/R foundation image
├── Dockerfile.rpkgs            # Custom R package overlay image
├── Dockerfile.agent            # Agent / Hub / Token CLI image
└── docker-compose.test.yml     # aimock + agent + app + Playwright smoke stack
```

## Registered LangGraph graphs (`agent/langgraph.json`)

| Graph ID | Entrypoint | Role |
|----------|------------|------|
| `main_agent` | `./main.py:graph` | Top-level ReAct orchestrator |
| `sampletable_agent` | `./src/subagents/sampletable.py:plot_graph` | Async sample-table plotting graph |
| `preprocessing_agent` | `./src/subagents/preprocessing.py:graph` | Load, QC, contamination, doublets, prep up to PCA |
| `clustering_agent` | `./src/subagents/clustering.py:graph` | Neighbors, clusters (multi-resolution), UMAP |
| `celltype_annotation` | `./src/subagents/celltype_annotation.py:graph` | Marker review, panel check, label write-back |
| `differential_agent` | `./src/subagents/differential.py:graph` | Markers, DE, CSV summaries, pseudobulk, enrichment |
| `mutate_agent` | `./src/subagents/mutate.py:graph` | Metadata mutations & guarded R escape hatch |
| `insights_agent` | `./src/subagents/insights.py:graph` | Evidence synthesis, literature search, HTML report |
| `suggest_agent` | `./src/subagents/suggest.py:graph` | Dynamic follow-up suggestion chips for CopilotKit |

`agent/langgraph.json` sets `disable_persistence: true` for LangGraph's built-in store and wires a custom SQLite checkpointer (`./src/sqlite_checkpointer.py:create_checkpointer`) alongside the custom HTTP app (`./src/session_server.py:app`).

## Persistence & state layout

### Checkpoints (`agent/src/sqlite_checkpointer.py`)

Conversation and graph checkpoints are stored in `{SC_WORKING_DIRECTORY}/sessions/checkpoints.db` via `AsyncSqliteSaver`, so sessions survive server restarts.

### Users & auth (`agent/src/users.py`)

User accounts and API tokens are stored in `users.db` (default `{SC_WORKING_DIRECTORY}/users.db`, overridable via `SC_USERS_DB`) with WAL journaling:

- Passwords use PBKDF2-HMAC-SHA256 (`200_000` iterations) with per-user 16-byte random salts.
- API tokens use the `sc_<urlsafe>` format; only SHA-256 hashes are stored in `api_tokens`.
- `SC_AUTH_MODE` controls enforcement on both the frontend (`src/lib/auth.ts`) and backend (`agent/src/users.py`):
    - `off` — no identity; every request maps to the legacy `local` account.
    - `optional` *(default)* — a bearer token or `sc_session` cookie selects an account; anonymous requests fall back to `local`.
    - `required` — every request must present a valid bearer token or `sc_session` cookie.

## Artifact serving & proxy routes

Per-session files live under the session working directory (scoped by user tree when auth is enabled). `agent/src/session_server.py` exposes:

- `GET /artifacts/{session_id}` — lists generated session artifacts.
- `GET /artifacts/{session_id}/preview?path=...` — returns a bounded preview of an artifact.
- `GET`/`HEAD /resource/{path}` — serves allowed plots, HTML reports, and session resources (proxying to the remote MCP hub when `SC_MCP_SERVER` is configured).

On the frontend, Next.js API routes under `src/app/api/artifacts/[[...slug]]/route.ts` and `src/app/resource/[[...path]]/route.ts` forward cookies and `Authorization` headers to the agent URL resolved by `src/lib/agent-url.ts`.

## Human-in-the-loop (`ask_user_question`)

The frontend registers `ask_user_question` via `useHumanInTheLoop` from `@copilotkit/react-core/v2` (`src/hooks/use-ask-user-question.tsx`). When the agent needs user input before proceeding, the browser renders an inline card with the question, 2–4 clickable options, an **Other…** free-text field, and a **Skip** action.
