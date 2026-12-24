# Installation

This guide covers setting up Smart-Cyto directly on a local workstation for development or analysis. To run prebuilt containers instead, see [Running the Stack](../deployment/running-stack.md).

## Prerequisites

- **Node.js 20+**
- **Python 3.13** and [**uv**](https://docs.astral.sh/uv/) (Python package manager)
- **An LLM API key** — Smart-Cyto reads its model configuration from `SC_LLM_*` environment variables (any OpenAI-compatible endpoint; DeepSeek thinking models are supported). You can skip this during development by enabling mock mode (`SC_TESTING=true`).
- **Optional: R 4.5+** with analysis packages for running the MCP tools locally. Exact requirements depend on the workflows you run:
    - Core packages listed in `README.md`: `Seurat`, `SeuratObject`, `biopipen.utils`, `scplotter`, `plotthis`, `enrichit`, `qs2`, `edgeR`, `Matrix`, `jsonlite`, `DBI`, `RSQLite`, `rlang`, `dplyr`.
    - Full container stack in `docker/environment_base.yml` and `docker/environment_rpkgs.yml` also includes `DESeq2`, `BiocParallel`, `glmGamPoi`, `celda`, `scDblFinder`, `DoubletFinder`, `ComplexHeatmap`, `presto`, `scCDC`, `hdf5r`, `SeuratDisk`, `SeuratWrappers`, `metap`, `bracer`, `matrixStats`, `logger`, `tidyseurat`, `ggpubr`, `harmony`, `sctransform`, `uwot`, `ape`, `leidenbase`, `gglogger`, and `hitype`.

## Local install

Clone the repository and install dependencies from the repo root:

```bash
git clone https://github.com/pwwang/smart-cyto.git
cd smart-cyto
npm install
```

`npm install` installs the Next.js dependencies and automatically triggers the `postinstall` hook, which runs `npm run install:agent` (`scripts/setup-agent.sh` on Unix or `scripts\setup-agent.bat` on Windows) to execute `uv sync` inside `agent/`.

To resync only the Python agent environment later:

```bash
npm run install:agent
```

## Environment setup

Copy the example environment file at the repository root:

```bash
cp .env.example .env
```

Edit `.env` and fill in your LLM credentials:

```dotenv
SC_LLM_MODEL=deepseek-v4-pro        # Required unless SC_TESTING=true
SC_LLM_PROVIDER=deepseek            # openai, deepseek, groq, or custom
SC_LLM_API_KEY=your-api-key-here
# SC_LLM_BASE_URL=                  # Custom OpenAI-compatible API base URL
# SC_LLM_TEMPERATURE=               # Optional; defaults to provider default
```

Optional local settings in `.env`:

```dotenv
# Agent data (sessions, SQLite checkpoints, users.db)
SC_WORKING_DIRECTORY=~/.smart-cyto

# Directory scanned for scRNA-seq datasets
SC_MCP_WORKING_DIRECTORY=./workdir

# Disable CopilotKit telemetry (enabled in .env.example)
COPILOTKIT_TELEMETRY_DISABLED=true
```

See the [Environment Variables](../reference/environment.md) reference for all configuration options, including authentication (`SC_AUTH_MODE`), remote MCP hub connection (`SC_MCP_SERVER`), and guarded R execution (`SC_ALLOW_R_CODE`).

!!! info "Mock mode (`SC_TESTING=true`)"
    Set `SC_TESTING=true` in `.env` (or prefix a command with it) to run the agent with `agent/src/mock_model.py` instead of calling an external LLM API. This is useful for UI development, smoke testing, and automated test suites.

## Available `npm` scripts

All scripts are defined in `package.json`:

| Script | Command | Purpose |
|--------|---------|---------|
| `dev` | `concurrently "npm run dev:ui" "npm run dev:agent" ...` | Starts both Next.js UI (`:3000`) and LangGraph agent (`:8123`) concurrently |
| `dev:debug` | `LOG_LEVEL=debug npm run dev` | Starts both dev servers with debug logging |
| `dev:ui` | `next dev --turbopack` | Starts the Next.js frontend only |
| `dev:agent` | `./scripts/run-agent.sh \|\| scripts\run-agent.bat` | Starts the LangGraph agent only (`uv run langgraph dev --port 8123 --no-browser --no-reload --n-jobs-per-worker 4`) |
| `build` | `next build` | Builds the standalone Next.js production bundle |
| `start` | `next start` | Runs the production Next.js server |
| `install:agent` | `./scripts/setup-agent.sh \|\| scripts\setup-agent.bat` | Runs `uv sync` in `agent/` |
| `postinstall` | `npm run install:agent` | Automatically syncs the Python agent after `npm install` |
| `test` | `vitest run` | Runs the frontend Vitest suite once |
| `test:watch` | `vitest` | Runs the frontend Vitest suite in watch mode |

!!! note "Separate `.mcp.env` for shared hubs"
    If you connect a workstation to a remote shared MCP hub, keep all hub-side settings (bind address, Slurm options, compute mode, daemon caps) in `.mcp.env` on the hub host — never in your workstation `.env`. See [Shared Hub & Slurm](../deployment/shared-hub-slurm.md).
