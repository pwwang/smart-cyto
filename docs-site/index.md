# Smart-Cyto

Smart-Cyto is an AI agent for single-cell RNA-sequencing (scRNA-seq) data analysis. Built with [CopilotKit v2](https://copilotkit.ai) (Next.js frontend) and [LangGraph](https://www.langchain.com/langgraph) (Python agent) using the ReAct pattern, it plans an analysis, executes it through tools, and interprets the results in biological terms — all from a chat interface.

Through conversation, Smart-Cyto discovers scRNA-seq datasets on disk, builds a sample table, loads Seurat objects, runs quality control, normalization, PCA/UMAP, clustering, cell-type annotation, differential expression, pseudobulk validation, pathway enrichment, and generates publication-quality plots and an HTML report.

!!! warning "Research Use Only"
    Smart-Cyto is intended for research use only. It is not a medical device and is not intended for clinical diagnosis, prognosis, or treatment decisions.

## How it fits together

```mermaid
flowchart LR
    Browser["Browser"] --> UI["Next.js UI<br/>:3000"]
    UI -->|"/api/copilotkit<br/>/api/sessions<br/>/api/artifacts"| Agent["LangGraph Agent<br/>:8123"]
    UI -->|"/resource/*"| Agent
    Agent -->|"STDIO subprocesses<br/>or streamable HTTP"| MCP["6 FastMCP Servers<br/>(Hub :8900 optional)"]
    MCP -->|"SQLite IPC queue<br/>(calls / daemon_state)"| R["R Daemon<br/>(daemon.R / Seurat)"]
    R --> Artifacts["Session Artifacts<br/>qs2, plots, CSV, report.html"]
    Artifacts -->|"/artifacts/{session_id}<br/>/resource/{path}"| UI
```

Two core processes handle requests:

- **Next.js UI** (`:3000`) — chat workspace, session sidebar, artifact panel, authentication controls, CopilotKit runtime bridge (`/api/copilotkit`), and plot/report proxy (`/resource/`).
- **LangGraph Agent** (`:8123`) — serves `main_agent` and eight specialized graphs, SQLite-backed checkpoints, session/auth REST routes, and connects to six FastMCP tool servers (either spawned locally over STDIO or hosted on a shared HTTP MCP Hub at `:8900`).

Each session runs a persistent **R daemon** (`daemon.R`) communicating over a SQLite queue so the loaded Seurat object and R packages stay warm in memory across tool calls.

## Where to start

<div class="grid cards" markdown>

-   **Local Setup**

    ---

    Install Node.js, Python 3.13, `uv`, and optional R packages, configure `.env`, and run both servers locally.

    [Installation](getting-started/installation.md) · [Quickstart](getting-started/quickstart.md)

-   **Docker Stack Deployment**

    ---

    Deploy prebuilt `justold/smart-cyto-*` containers for single-user or multi-user setups with an optional shared MCP Hub.

    [Docker Images](deployment/docker-images.md) · [Running the Stack](deployment/running-stack.md) · [Shared Hub & Slurm](deployment/shared-hub-slurm.md)

-   **Configuration & API**

    ---

    Look up every `SC_*` environment variable, entrypoint mode, token CLI flag, HTTP endpoint, and MCP mount path.

    [Environment Variables](reference/environment.md) · [CLI & HTTP API](reference/cli-and-api.md)

-   **Architecture Internals**

    ---

    Explore the request lifecycle, all nine LangGraph graphs, six FastMCP servers, R daemon IPC, and persistence layout.

    [Overview](architecture/overview.md) · [Agents & Subagents](architecture/agents.md) · [MCP Servers & R Daemon](architecture/mcp-and-r-daemon.md)

</div>

## License

MIT License — Copyright &copy; 2026 `pwwang`. See `LICENSE` in the repository root for the full text. Third-party attribution for portions derived from the CopilotKit LangGraph starter template is recorded in `NOTICE`.
