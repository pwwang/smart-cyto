# Smart-Cyto

An AI agent for single-cell RNA-sequencing data analysis. Built with
[CopilotKit v2](https://copilotkit.ai) (Next.js frontend) and
[LangGraph](https://www.langchain.com/langgraph) (Python agent) using the
ReAct pattern — the agent plans the analysis, executes it through tools, and
interprets the results in biological terms.

The agent discovers scRNA-seq datasets on disk, builds a sample table, loads
Seurat objects, runs standard analysis workflows (normalization, PCA/UMAP,
clustering, differential expression), and produces publication-quality
plots — all through a chat interface.

## Architecture at a glance

Two servers run concurrently during development:

| Server | Port | What it does |
|--------|------|--------------|
| Next.js (`npm run dev:ui`) | 3000 | Chat UI, session management, `/api/copilotkit` runtime, `/resource/` plot proxy |
| LangGraph agent (`npm run dev:agent`) | 8123 | `langgraph-cli dev` serving the agent graph + FastMCP tool servers |

Requests flow: **browser → `/api/copilotkit` → LangGraph agent → MCP tools / subagents → R daemon → results back as chat messages and `/resource/` plot URLs**.

Key components:

- **Main agent** (`agent/main.py`) — deepagents ReAct agent with 16 MCP tools
  (sample table editing, Seurat function calls, scplotter visualizations,
  artifact listing and preview) plus seven grouped subagents: sample table,
  preprocessing, clustering, cell-type annotation, differential expression,
  metadata mutation, and insights/report.
- **Ask-the-user (HITL)** — an `ask_user_question` frontend tool registered by
  `useHumanInTheLoop` (`src/hooks/use-ask-user-question.tsx`). The agent pops
  up an inline card with 2–4 options (+ Other free text + Skip) when a choice
  determines what it does next, and the answer returns as the tool result.
- **MCP servers** (`agent/src/mcp_server/`) — five FastMCP servers that run
  either as local STDIO subprocesses or over streamable HTTP for cloud
  deployment.
- **R daemon** — a long-lived R subprocess (SQLite-backed IPC) that keeps
  Seurat objects and loaded packages in memory across tool calls, avoiding
  30–60s reloads on every call.
- **Sessions** — SQLite-backed checkpoints and session metadata; conversation
  state survives server restarts.
- **Artifact panel** — a right-hand sidebar listing every file the session has
  produced (sample table, Seurat object, plots, QC report, logs), built by
  walking the session's working directory on the agent server
  (`/artifacts/{session_id}`). Plot thumbnails enlarge on click, every row
  downloads, and the list refreshes while the agent works. See
  [docs/design/artifact-panel.md](docs/design/artifact-panel.md).

See [CLAUDE.md](CLAUDE.md) for the full architecture: the R daemon protocol,
MCP transport modes, subagent design, state persistence, and API routes.

## Prerequisites

- Node.js 20+
- Python 3.13 and [uv](https://docs.astral.sh/uv/) (Python package manager)
- An LLM API key — the model is configured via `SC_LLM_*` env vars (any
  OpenAI-compatible endpoint; DeepSeek thinking models supported)
- Optional: an R installation with Seurat / plotthis / scplotter for the
  analysis tools

## Getting started

```bash
npm install          # frontend deps (also runs `uv sync` for the agent)
cp .env.example .env # then fill in SC_LLM_MODEL and SC_LLM_API_KEY
npm run dev          # starts Next.js on :3000 + agent on :8123
```

Environment variables: see [.env.example](.env.example) and the table in
[CLAUDE.md](CLAUDE.md#environment-variables). `SC_LLM_MODEL` is required;
set `SC_TESTING=true` to run with a mock LLM.

## Available scripts

| Script | Purpose |
|--------|---------|
| `dev` | Starts both UI and agent servers concurrently |
| `dev:debug` | Development servers with debug logging |
| `dev:ui` | Next.js only |
| `dev:agent` | LangGraph agent only (`langgraph-cli dev`) |
| `build` | Next.js production build (standalone output) |
| `start` | Run the production build |
| `install:agent` | `uv sync` in `agent/` |
| `test` | Frontend vitest suite (`vitest run`) |
| `test:watch` | Frontend vitest in watch mode |

## Project structure

```
├── src/                    # Next.js frontend
│   ├── app/
│   │   ├── page.tsx        # Chat + session sidebar
│   │   ├── api/copilotkit/ # CopilotKit runtime ↔ LangGraph bridge
│   │   ├── api/sessions/   # Session CRUD proxy
│   │   ├── api/subagent-*  # Async subagent status/result polling
│   │   └── resource/       # Plot/report proxy to the agent server
│   ├── components/         # Chat UI (chat-layout, smart-cyto-layout),
│   │                       #   session list, subagent monitor, generative UI
│   └── hooks/              # Session state/context, theme, suggestions, and
│                           #   the ask_user_question HITL tool
├── agent/                  # Python LangGraph agent
│   ├── main.py             # Agent entry point (create_deep_agent)
│   ├── langgraph.json      # Graph/checkpointer/env config
│   └── src/
│       ├── config.py       # SC_* env-driven model configuration
│       ├── mcp_server/     # FastMCP servers, R daemon, QC report
│       ├── subagents/      # discover_dataset, visualize_sampletable,
│       │                   #   seurat_qc, seurat_prep
│       ├── patches/        # Import-time library patches
│       └── session_server.py  # Sessions REST API + /resource/ serving
├── scripts/                # Agent setup/run scripts + R catalog refresh
└── docker-compose.test.yml # aimock + agent + app test stack
```

## Testing

The agent has 249 pytest tests across 25 files, one skipped (R-daemon IPC, the discovery
merge, autosave/stage, the `run_r_code` guards — including the
differential-expression delegation guard — the missing-feature warnings,
cell-type annotation, the prep pipeline's UMAP step, the documented-argument
guard, the artifact listing/preview with their agent⇄MCP proxy tests, and the
literature search/synthesis plus report evidence lanes).
From `agent/`:

```bash
SC_TESTING=true .venv/bin/python -m pytest src/mcp_server/tests/ -v
```

The frontend has a vitest suite (16 files, 139 tests) covering session state,
the subagent monitor, the chat layout (report popup), the AskUserQuestion
card, the artifact panel and its hook, and the artifact proxy route:

```bash
npm test
```

The frontend type-checks with `npx tsc --noEmit` (enforced during `next build`).

## Deployment

In Docker, the agent must be deployed separately (LangGraph Cloud or `langgraph
up`) — `langgraph-cli dev` requires Docker-in-Docker. The Docker image contains
only the Next.js frontend; `docker-compose.test.yml` runs the full stack with a
mock LLM.

## Documentation

- [CLAUDE.md](CLAUDE.md) — detailed architecture and environment reference
- [LangGraph Documentation](https://langchain-ai.github.io/langgraph/)
- [CopilotKit Documentation](https://docs.copilotkit.ai)
