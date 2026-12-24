# Quickstart

Once [installed](installation.md) (or running via [Docker](../deployment/running-stack.md)), you can launch Smart-Cyto and walk through a complete single-cell RNA-seq analysis from chat.

## 1. Launch Smart-Cyto

=== "Local dev"

    ```bash
    npm run dev
    ```

    This runs both servers concurrently:

    - **Next.js UI**: `http://localhost:3000`
    - **LangGraph Agent**: `http://localhost:8123` (health check: `http://localhost:8123/ok`)

    `scripts/run-agent.sh` passes `--n-jobs-per-worker 4` to `langgraph dev` so async subagents can execute without blocking queued turns.

=== "Docker (single-user)"

    ```bash
    docker network create smart-cyto

    docker run -d --name agent --network smart-cyto -p 8123:8123 \
      -v "$PWD/state:/data/state" \
      -v "$PWD/workdir:/workdir" \
      -e SC_LLM_MODEL=deepseek-v4-pro \
      -e SC_LLM_API_KEY=your-api-key \
      justold/smart-cyto-agent:latest agent

    docker run -d --name app --network smart-cyto -p 3000:3000 \
      -e LANGGRAPH_DEPLOYMENT_URL=http://agent:8123 \
      justold/smart-cyto-app:latest
    ```

    See [Running the Stack](../deployment/running-stack.md) for volume permissions, multi-user auth, and a Compose file.

## 2. Open the web UI

Open [http://localhost:3000](http://localhost:3000) in your browser.

- If `SC_AUTH_MODE=optional` (the default) or `off`, you land directly in the chat workspace under the `local` account (or can sign in via the account footer).
- If `SC_AUTH_MODE=required`, sign in or register an account before creating a session.

Create a new session from the sidebar. Each session gets its own isolated working directory for sample tables, Seurat objects, plots, tables, logs, and the final HTML report.

## 3. Walk through a typical scRNA-seq workflow

Place your scRNA-seq dataset under `SC_MCP_WORKING_DIRECTORY` (default `./workdir` locally, `/workdir` in Docker), then guide the agent step by step:

1. **Dataset discovery & sample table** — Ask the agent to scan a path for scRNA-seq files (for example, Cell Ranger, HIVE, Loom, Parse Bio, or Seurat inputs). It delegates to `sampletable_agent` (synchronous discovery via `discover_dataset` / `prepare_dataset`), writes the sample table, and can attach clinical metadata via `edit_sampletable` or plot sample-table summaries asynchronously via `plotthis`.
2. **Load Seurat object & QC** — Ask to load the samples and run cell/gene QC. `preprocessing_agent` runs `load_seurat`, `run_qc`, and `run_qc_report`, saving `seurat_object.qs2` and its `seurat_object.json` stage sidecar. Optional stages handle ambient RNA contamination (`run_contam_correction`) and doublet detection (`run_doublet_detection`).
3. **Preprocessing** — Continue with `run_seurat_prep` (`NormalizeData` → `FindVariableFeatures` → `ScaleData` → `RunPCA`), which filters cells flagged as failing QC.
4. **Clustering** — Ask to cluster at one or more resolutions. `clustering_agent` runs `FindNeighbors` → `FindClusters` → `RunUMAP` and updates `seurat_object.qs2`. Because clustering is its own subagent, you can re-cluster at a new resolution without redoing preprocessing.
5. **Cell-type annotation** — Ask to annotate clusters. `celltype_annotation` pulls marker genes with `get_cluster_markers`, optionally checks candidate marker panels with `check_marker_panel`, proposes cell-type labels, and writes them into the `celltype` column via `set_cell_types`.
6. **Differential expression, pseudobulk & enrichment** — Ask for cluster markers, condition contrasts, donor-level pseudobulk checks, or pathway enrichment. `differential_agent` runs `run_de`, `summarise_de`, `compare_de_sets`, `pseudobulk_counts`, `pseudobulk_de`, `pseudobulk_support`, and `run_enrichment`, writing tables under session artifact directories without mutating `seurat_object.qs2`.
7. **Interpretation & HTML report** — Ask for a biological interpretation and final report. `insights_agent` inspects the authoritative `commands` timeline (`get_seurat_object_status`) and session artifacts, optionally gathers Europe PMC evidence (`search_literature` / `write_literature_synthesis`), and builds a self-contained `report.html` via `build_report`.

## 4. Interactive choices (HITL)

When a modeling or workflow decision depends on your preference, Smart-Cyto calls the `ask_user_question` frontend tool (`useHumanInTheLoop` in `src/hooks/use-ask-user-question.tsx`). An inline card appears in the chat with:

- **2–4 suggested options** (click to reply immediately)
- **Other…** (free-text input for a custom answer)
- **Skip** (returns `"User skipped this question."` so the agent can proceed or choose a default)

## 5. Inspect outputs in the Artifact Panel

Open the right-hand **Artifact Panel** to browse every file the session has produced (`sample_table`, `seurat_object.qs2`, plots, CSV tables, QC report, `report.html`, and logs). The panel polls `/artifacts/{session_id}` while the agent works:

- Click plot thumbnails to enlarge them.
- Preview text/table heads via `/artifacts/{session_id}/preview`.
- Download any artifact directly through `/resource/{path}`.
