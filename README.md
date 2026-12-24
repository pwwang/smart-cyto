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

- **Main agent** (`agent/main.py`) — deepagents ReAct agent using MCP tools
  (sample table editing, Seurat function calls, scplotter visualizations,
  artifact listing and preview, and user memory) plus eight grouped subagents:
  sample table (synchronous discovery and async plotting), preprocessing,
  clustering, cell-type annotation, differential expression, metadata mutation,
  and insights/report.
- **Ask-the-user (HITL)** — an `ask_user_question` frontend tool registered by
  `useHumanInTheLoop` (`src/hooks/use-ask-user-question.tsx`). The agent pops
  up an inline card with 2–4 options (+ Other free text + Skip) when a choice
  determines what it does next, and the answer returns as the tool result.
- **MCP servers** (`agent/src/mcp_server/`) — six FastMCP servers (`main`,
  `discover_dataset`, `prepare_dataset`, `visualize_sampletable`, `seurat_qc`,
  and `seurat_prep`). When `SC_MCP_SERVER` is unset, the agent spawns them as
  local STDIO subprocesses; when `SC_MCP_SERVER` is set, it connects over
  streamable HTTP (optionally with bearer authentication). Each tool call passes
  through an interceptor that injects the session id and user header from the
  LangGraph runtime so subagents share the parent session's working directory.
- **R daemon** (`agent/src/mcp_server/daemon.R`) — a long-lived R subprocess
  communicating over a per-session SQLite IPC queue (`calls` and `daemon_state`
  tables). It keeps the loaded Seurat object (`seurat_obj` in `.GlobalEnv`) and
  packages in memory across tool calls, avoiding 30–60s reloads on every call,
  persists updates to `seurat_object.qs2` with an accompanying
  `seurat_object.json` stage sidecar, and exits after an idle timeout.
- **Sessions and state persistence** — SQLite-backed LangGraph checkpoints and
  session metadata survive server restarts. Per-session artifacts live under
  the session working directory on the agent server, scoped by user when auth
  is enabled.
- **Artifact panel** — a right-hand sidebar listing every file the session has
  produced (sample table, Seurat object, plots, QC report, logs), built by
  walking the session's working directory on the agent server
  (`/artifacts/{session_id}`). Plot thumbnails enlarge on click, every row
  downloads, and the list refreshes while the agent works.

## Prerequisites

- Node.js 20+
- Python 3.13 and [uv](https://docs.astral.sh/uv/) (Python package manager)
- An LLM API key — the model is configured via `SC_LLM_*` env vars (any
  OpenAI-compatible endpoint; DeepSeek thinking models supported)
- Optional: R with `Seurat`, `SeuratObject`, `biopipen.utils`, `scplotter`,
  `plotthis`, `enrichit`, `qs2`, `edgeR`, `Matrix`, `jsonlite`, `DBI`,
  `RSQLite`, `rlang`, and `dplyr` for the analysis tools (package requirements
  depend on which workflows you run)

## Getting started

```bash
npm install          # frontend deps (also runs `uv sync` for the agent)
cp .env.example .env # then fill in SC_LLM_MODEL and SC_LLM_API_KEY
npm run dev          # starts Next.js on :3000 + agent on :8123
```

Environment variables: see [.env.example](.env.example). `SC_LLM_MODEL` is
required; set `SC_TESTING=true` to run with a mock LLM.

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
│       ├── mcp_server/     # Six FastMCP servers, R daemon, QC report
│       ├── subagents/      # sampletable, preprocessing, clustering,
│       │                   #   celltype_annotation, differential, mutate,
│       │                   #   insights, suggest
│       ├── patches/        # Import-time library patches
│       └── session_server.py  # Sessions REST API + /resource/ serving
├── scripts/                # Agent setup/run scripts + R catalog refresh
└── docker-compose.test.yml # aimock + agent + app test stack
```

## Testing

The agent has 818 pytest tests collected across 76 files (last full run: 811
passed, 7 skipped) covering R-daemon IPC, discovery merge, autosave/stage
persistence, `run_r_code` and delegation guards, cell-type annotation, prep
pipeline steps, documented-argument checks, artifact listing/preview and proxy
routes, literature search/synthesis, and report evidence lanes.
From `agent/`:

```bash
SC_TESTING=true .venv/bin/python -m pytest src/mcp_server/tests/ -v
```

The frontend has a vitest suite (37 files / 346 tests) covering session state,
the subagent monitor, the chat layout (report popup), the AskUserQuestion
card, the artifact panel and its hook, message rendering, auth controls, and
proxy routes:

```bash
npm test
```

The frontend type-checks with `npx tsc --noEmit` (enforced during `next build`).

## Deployment

Smart-Cyto ships as four layered Docker images published to Docker Hub under
`justold/` (built automatically by
[.github/workflows/docker.yml](.github/workflows/docker.yml) on pushes to
`copilotkit` and `v*` tags):

| Image | Dockerfile | Purpose |
|-------|------------|---------|
| `justold/smart-cyto-base` | `Dockerfile.base` | Slimmed conda/micromamba foundation (Python 3.13, `uv`, R 4.5, core Bioconductor/Seurat stack) |
| `justold/smart-cyto-rpkgs` | `Dockerfile.rpkgs` | Adds pinned custom R packages (`biopipen.utils`, `scplotter`, `plotthis`, `enrichit`, `gglogger`, `hitype`) |
| `justold/smart-cyto-agent` | `Dockerfile.agent` | Locked Python agent dependencies (`uv export`) + runtime code; runs as `agent` (port 8123), `hub` (port 8900), or `token` CLI |
| `justold/smart-cyto-app` | `Dockerfile` | Minimal 3-stage `node:22-alpine` Next.js standalone frontend (port 3000) |

The conda-based layers use multi-stage builds and `docker/cleanup.py` with
`docker/cleanup.list` to strip compilers, headers, static libraries, docs, and
caches while preserving runtime-required R `data`/`extdata` directories.

```bash
# Agent server (default mode)
docker run --rm -p 8123:8123 \
  -v /path/to/state:/data/state \
  -v /path/to/work:/workdir \
  -e SC_LLM_MODEL=... -e SC_LLM_API_KEY=... \
  justold/smart-cyto-agent:latest agent

# Shared MCP hub (optional)
docker run --rm -p 8900:8900 \
  -v /path/to/state:/data/state \
  -v /path/to/work:/workdir \
  justold/smart-cyto-agent:latest hub

# Frontend
docker run --rm -p 3000:3000 \
  -e LANGGRAPH_DEPLOYMENT_URL=http://agent:8123 \
  justold/smart-cyto-app:latest
```

`docker-compose.test.yml` builds `Dockerfile.agent` and `Dockerfile` against
`aimock` for end-to-end smoke testing.

## Documentation

- [Smart-Cyto Documentation](https://pwwang.github.io/smart-cyto/) (source in
  `docs-site/`; preview locally with `zensical serve`)
- [LangGraph Documentation](https://langchain-ai.github.io/langgraph/)
- [CopilotKit Documentation](https://docs.copilotkit.ai)

## Licence

MIT License — Copyright (c) 2026 pwwang. See [LICENSE](LICENSE) for the full
text. Third-party attribution for portions derived from the CopilotKit
LangGraph starter template is provided separately in [NOTICE](NOTICE).

## Research Use Only

Smart-Cyto is intended for research use only. It is not a medical device and is
not intended for clinical diagnosis, prognosis, or treatment decisions.
