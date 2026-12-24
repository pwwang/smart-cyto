# Agents & Subagents

Smart-Cyto uses a `deepagents` ReAct main agent (`agent/main.py`) that delegates domain stages to focused subagents. Splitting responsibilities keeps prompts compact, enforces tool boundaries, and lets iterative steps (like re-clustering or re-annotating) run without redoing upstream stages.

## Main agent (`agent/main.py`)

`main_agent` is built with `create_deep_agent` and `recursion_limit: 200`.

### Middleware stack

Applied in order so mode enforcement is the outermost wrapper:

1. `ModeMiddleware` — enforces the composer's mode (`ask`, `plan`, or `agent`); strips tools in `ask` mode and appends mode instructions in `plan`/`ask`.
2. `SanitizeMessageContentMiddleware` — normalizes message content blocks.
3. `TodoListMiddleware` — provides `write_todos` and the `todos` state channel used for planning.
4. `CopilotKitMiddleware` — bridges agent state, tool calls, and HITL interactions with CopilotKit.
5. `AutoTitleMiddleware` — automatically titles new sessions.
6. `UserMemoryMiddleware` — loads the caller's `MEMORY.md` into the prompt on each run (`FilesystemBackend(root_dir="/")`).

### Tools bound to `main_agent`

- `check_mcp` (`src/tools.py`)
- User memory tools: `read_memory`, `edit_memory`, `write_memory`
- All tools from `smart-cyto-main` **except** the four report/evidence tools owned by `insights_agent`:
    - `build_report`
    - `get_insight_context`
    - `search_literature`
    - `write_literature_synthesis`

Withholding those four tools forces the main agent to delegate report assembly and literature synthesis to `insights_agent`.

## Subagent inventory

All eight subagent specs registered on `main_agent` (plus the standalone `suggest_agent` provider graph):

| Subagent | Dispatch | Module | MCP server(s) | Key tools |
|----------|----------|--------|---------------|-----------|
| `sampletable_agent` *(discovery)* | Sync (`CompiledSubAgent`) | `src/subagents/sampletable.py` | `discover_dataset`, `prepare_dataset`, `visualize_sampletable`, `main` | `discover_dataset`, `prepare_dataset`, `read_sampletable`, `edit_sampletable` |
| `sampletable_agent` *(plotting)* | Async (`AsyncSubAgent`) | `src/subagents/sampletable.py` (`plot_graph`) | `visualize_sampletable` | `read_sampletable`, `list_plot_functions`, `validate_selected_plot_function`, `get_plot_function_args`, `call_plot_function` |
| `preprocessing_agent` | Async (`AsyncSubAgent`) | `src/subagents/preprocessing.py` | `seurat_qc`, `seurat_prep` | `get_load_seurat_args`, `load_seurat`, `get_qc_args`, `run_qc`, `run_qc_report`, `get_contam_args`, `run_contam_correction`, `get_doublet_args`, `run_doublet_detection`, `get_seurat_prep_args`, `run_seurat_prep` |
| `clustering_agent` | Async (`AsyncSubAgent`) | `src/subagents/clustering.py` | `seurat_prep` | `get_seurat_prep_args`, `run_seurat_clustering` |
| `celltype_annotation` | Async (`AsyncSubAgent`) | `src/subagents/celltype_annotation.py` | `seurat_prep` | `get_cluster_markers`, `check_marker_panel`, `set_cell_types` |
| `differential_agent` | Async (`AsyncSubAgent`) | `src/subagents/differential.py` | `seurat_prep` | `get_cluster_markers`, `get_de_args`, `run_de`, `summarise_de`, `compare_de_sets`, `list_enrichment_gene_sets`, `get_enrichment_args`, `run_enrichment`, `pseudobulk_counts`, `pseudobulk_de`, `pseudobulk_support` |
| `mutate_agent` | Async (`AsyncSubAgent`) | `src/subagents/mutate.py` | `main` | `mutate_meta`, `run_r_code`, `write_artifact` |
| `insights_agent` | Async (`AsyncSubAgent`) | `src/subagents/insights.py` | `main` | `get_seurat_object_status`, `build_report`, `get_insight_context`, `search_literature`, `write_literature_synthesis` |
| `suggest_agent` *(graph only)* | Provider graph | `src/subagents/suggest.py` | — | Returns 2–3 concrete, session-specific follow-up suggestion chips for CopilotKit |

## Stage boundaries & object mutation

- **Synchronous vs async `sampletable_agent`**: dataset discovery runs synchronously (`CompiledSubAgent`) because downstream steps depend on the sample table existing. Sample-table plotting runs asynchronously (`AsyncSubAgent`) alongside Seurat loading. Both share the `sampletable_agent` name and `sampletable_sys.md` prompt.
- **`preprocessing_agent`**: runs stages up to PCA (`load_seurat` → `run_qc` → `run_qc_report` → optional contamination/doublets → `run_seurat_prep`). Each stage is its own tool so redoing QC or doublet detection does not require reloading raw data.
- **`clustering_agent`**: runs `FindNeighbors` → `FindClusters` (one pass per resolution) → `RunUMAP` and overwrites `seurat_object.qs2`, letting users iterate on resolution without redoing preparation.
- **`celltype_annotation`**: fetches cluster markers, optionally verifies candidate marker panels (read-only), decides labels, and writes the `celltype` column back to `seurat_object.qs2`.
- **`differential_agent`**: does **not** mutate `seurat_object.qs2`. Seurat DE/enrichment tools append to `commands` and write tables to artifacts; `pseudobulk_*` write under `pseudobulk-output/`; `summarise_de` and `compare_de_sets` operate purely on CSV files in Python without R or `qs2`.
- **`mutate_agent`**: edits metadata only (shape guard prevents changing cell count) using `mutate_meta`, with `run_r_code` as a guarded escape hatch and `write_artifact` for atomic safe writes (`.csv`, `.tsv`, `.json`, `.txt`, `.md`).
- **`insights_agent`**: reads the `commands` timeline and session artifacts, optionally searches Europe PMC while keeping external evidence separate from dataset-derived results, proposes at most three follow-up analyses for user approval, and assembles `report.html`.

!!! info "Filesystem tools stripped in subagents"
    Subagents import `src.patches` to strip `deepagents`' built-in filesystem tools so all data access goes through MCP tools scoped to the session working directory.
