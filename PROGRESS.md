# Smart-Cyto — Progress Report (Jul 15 → Aug 12, 2026)

**28 commits** across three work bursts. The project went from "agent that can
discover datasets and render sample-table plots" to "full scRNA-seq analysis
agent" — Seurat analysis + scplotter visualization toolsets, automated QC
reporting, async subagent delegation of the load/QC/report flow, a hardened
resource-serving pipeline, and a codebase cleaned of all starter-template
remnants.

## What shipped this month

### feature burst 1 (6 commits)

- **Resource handling & session management** (`314a442`) — plot PNGs served
  through the session server, `/resource/` path infrastructure
- **Async subagent results popup** (`d49e09a`) — `/api/subagent-result` fetches
  completed async-subagent runs and renders them in a popup
- **Scroll-to-chat** (`9bc23dd`) + **MessageBubble** (`8e6b184`) — message
  rendering and navigation polish in the subagent monitor
- **6 more Seurat functions** (`9e950ac`) — SCTransform, ScaleData,
  SelectIntegrationFeatures, SketchData, TopFeatures, TransferData
- **Architecture docs** (`1c1efeb`) — first detailed CLAUDE.md

### feature burst 2 (5 commits)

- **Seurat analysis + scplotter visualization toolsets** (`3c37093`) — 39
  Seurat analysis functions and 7 scplotter plot functions registered on the
  main agent as first-class MCP tools (function discovery → arg validation →
  execution via the R daemon)
- **`read_sampletable`** (`3a76ef3`) — prevents the visualization subagent's
  infinite column-guessing loop
- **Recursion limit** (`49b91d1`) — agent no longer hits `GraphRecursionError`
  on long tool chains
- **Orphaned-run cancellation** (`6991993`) — deleting a session cancels its
  running subagents
- **Session history stability** (`80a7fc6`) — reliable history loading and
  auto-title refresh

### audit, fixes, cleanup, QC feature (15 commits, this session)

A full code review pass per the standing instructions: verify the code, fix
what's broken, and never trust the `.md` files.

#### Fixes

- **Agent URL resolution centralized** (`e7fe776`) — five duplicated
  `SC_AGENT_URL || AGENT_URL || LANGGRAPH_DEPLOYMENT_URL` fallback chains
  collapsed into `src/lib/agent-url.ts`, read at request time. `/resource/*` is
  now a request-time Next.js proxy instead of a build-time rewrite (the baked
  destination 404'd in Docker). Also fixed a broken import in
  `docker-route-override.ts` that failed the Docker build.
- **DeepSeek reasoning patch wired** (`ac55bb5`) — the `reasoning_content`
  round-trip monkey-patch was written but never imported; the live model is a
  DeepSeek thinking model, so the bug it fixes was active.
- **Resource serving hardened** (`909ecc3`) — `plot://` conversion guarded
  against non-plot returns; `/resource/` restricted to working-directory paths
  (403 otherwise); abandoned `resource_server.py` deleted; dead `SC_PORT`
  config removed.
- **Run-status display** (`b02f38a`) — completed async subagents now show
  "Done" instead of a raw internal status string.
- **Middleware & daemon hygiene** (`da8dcae`, `4411ced`) — dead constructor
  params and dead title-check functions removed; fixed an R-daemon startup race
  where the first call could fail while the daemon was still cold-starting;
  tests now skip cleanly when R is absent.
- **TypeScript checking re-enabled** (`2e814b4`) — `typescript.ignoreBuildErrors`
  removed; the one real error (recharts v3 `ActiveShape` type) fixed with a
  contextual-type annotation. `next build` is green with full type checking.

#### Cleanup

- **Dependencies aligned** (`b456c2d`) — `pandas`/`h5py` moved to base agent
  deps (they were MCP-extra only, breaking base installs), `httpx` +
  `langgraph-sdk` declared, dead `liquidpy` removed, Python 3.13 pinned.
- **Frontend template dead code removed** (`7c0aa63`) — A2UI showcase files,
  mode-toggle, radix checkbox/label/separator, react-rnd, react18-json-view,
  meeting-time-picker (uninvocable), excalidraw mcpApps block.
- **Agent template dead code removed** (`d55c447`) — query.py, db.csv, a2ui
  schemas, demo subagent, stray Rplots.pdf.
- **Catalogs & docs synced** (`5547e56`, `1dc3a18`) — 17 orphaned plotthis
  doc files deleted (catalog has 31, not ~59); docstring examples fixed
  (DimPlot → CellDimPlot); the refresh scripts that caused the orphans now
  prune stale docs.

#### New feature: automated QC reporting

- **`run_qc_report`** (`9fc5dc8`) — one tool call to get a per-sample QC
  summary table (cell counts, pass rate, nCount_RNA / nFeature_RNA /
  percent.mt medians/means vs. thresholds) **and** QC violin plots for the
  loaded Seurat object. New `qc_report.R` computes `percent.mt` on demand,
  groups by any metadata column (default `Sample`), and degrades gracefully —
  plot failures return a note, not an error. The R daemon gained a guard so a
  missing `r:seurat_obj` writes a clean "call `load_seurat` first" error
  instead of crashing the daemon.
- **Popup-able HTML QC report** — `run_qc_report` now also writes a
  self-contained HTML report (summary table + violin plots) next to the plots,
  served through the same `/resource/` pipeline, and returns its URL. The chat
  message keeps just the summary table plus a `[View detailed QC report]`
  link — clicking it opens a modal popup (new `ReportViewer` in the chat
  layout, triggered by any `/resource/*.html` link) instead of navigating away.
  The tool deliberately does not return the plot images inline, so the chat
  stays compact and deterministic.
- **Async Seurat subagent delegation** — Seurat object loading, QC, and
  report generation now run in a dedicated `seurat_qc_agent` async subagent
  (launched via `start_async_task(subagent_type="seurat_qc_agent")`). The
  loading/QC/report tools moved to their own `seurat_qc` MCP server, so the
  main agent **cannot** call them directly — delegation is enforced by tool
  availability, not prompt instructions. The main agent returns control
  immediately after launching (never auto-polls), and presents the QC summary
  + report link when the user asks (`check_async_task`). The subagent shares
  the session's `seurat_analysis` R daemon (deepagents_async session_id
  patch), so `seurat_obj` persists for the main agent's downstream analysis —
  while the sample-table visualizer keeps its own `viz_sampletable` daemon,
  so sample-table plots run concurrently with the load.

#### New feature: Seurat object persistence (qs2) + unsupervised clustering

- **Seurat object persistence** (`seurat_persist.R`) — after `load_seurat`
  succeeds, the object is saved to the session's `seurat_object.qs2`
  (biopipen.utils `save_obj`/`load_obj`, the qs2 format — like `samples.tsv`,
  it lives in the session working directory and is shared by every agent in
  the session). `get_seurat_object_status` lets the main agent distinguish
  "load from `samples.tsv`" (no qs2 yet) from "reuse the persisted object"
  (qs2 exists).
- **Forced reload guard** — every `seurat_analysis`-tagged call
  (`call_seurat_function`, `call_scplotter_function`, `run_qc_report`,
  `run_seurat_prep`) sources the guard in its setup with `force_setup=True`:
  if the qs2 file is newer than the in-memory object (or nothing is in
  memory, e.g. after a daemon restart), the daemon reloads the object from
  the qs2 file before the call. A reload is appended to the daemon log
  (`[persist] reloading seurat_obj from …`). Persisted results therefore
  reach every R session in the session, not just the one that produced them.
- **`seurat_prep_agent`** (async subagent, `seurat_prep` MCP server) —
  unsupervised clustering: NormalizeData → FindVariableFeatures → ScaleData →
  RunPCA → FindNeighbors → FindClusters (multi-resolution, default 0.5).
  Its tools live only on its own server, so the main agent must delegate
  (enforced by tool availability). When the subagent finishes, it overwrites
  the common `seurat_object.qs2` with the clustered object — the forced
  reload guard then makes every other agent's R session pick up the
  clustered object automatically.
- **Seurat v5 multi-layer fix** — `LoadSeuratAndPerformQC` produces a v5
  assay with per-sample split layers (25 layers), which breaks
  `GetAssayData`-based access (`scplotter::FeatureStatPlot` — "GetAssayData
  doesn't work for multiple layers in v5 assay"). The save step now joins
  layers (`SeuratObject::JoinLayers`) before persisting, so the qs2 file —
  and therefore every reloaded object — has plain `counts/data/scale.data`.
  The violin plots in the QC report render again on real data.

#### Docs

- **CLAUDE.md + .env.example synced to code** (`ed6fbe1`) — 13 main-server
  tools (was 2), `read_sampletable`, resource-proxy flow, `force_setup` +
  `seurat_obj` persistence, env table minus dead `SC_PORT`, LangSmith vars,
  7 pytest tests, `/api/subagent-result`.
- **README rewritten** (`e39f1ab`) — the stock CopilotKit template (A2UI
  showcase, todo example) replaced with the real project.

## Verification

| Check | Result |
|-------|--------|
| pytest suite (R daemon IPC, now 8 tests) | ✅ 8/8 |
| `npx tsc --noEmit` | ✅ clean |
| `next build` with `ignoreBuildErrors: false` | ✅ green |
| **End-to-end via API on real data** (live deepseek LLM, `workdir/prepared-data`, 12 samples / 343MB) | ✅ discover → load_seurat → run_qc_report in one conversation |
| — load_seurat on real data | ✅ 43,194 cells × 18,931 features, first try |
| — run_qc_report on real data | ✅ per-sample summary (12 groups, pass rates, medians/means) + 3 violin plots |
| — plot PNGs | ✅ on disk, served via `/resource/` (200, image/png, 1080×720) |
| — plots in chat | ✅ embedded as markdown images (`![QC violin plots](/resource/…)`), served via the frontend proxy (200, image/png) |
| — QC report in chat | ✅ summary table + `[View detailed QC report](/resource/…/qc_report.html)` link, no inline images (0 `![` occurrences); verified in a third end-to-end run |
| — report popup | ✅ HTML report serves 200 text/html via the frontend proxy; its 3 violin PNGs serve 200 image/png; chat layout opens `/resource/*.html` links in a modal |
| **Async subagent delegation e2e** (live deepseek LLM, real data) | ✅ main agent called `start_async_task(subagent_type="seurat_qc_agent")` and returned control immediately — the load/QC/report tools are no longer on the main agent (10 tools, was 13) |
| — concurrent sample-table work | ✅ the main agent launched `visualize_sampletable_agent` in the same batch — sample-table plotting ran concurrently with Seurat loading (both tasks "success") |
| — subagent flow | ✅ `get_load_seurat_args` → `load_seurat` (43,194 × 18,931, first try) → `run_qc_report` (12-group summary + 3 violin PNGs + HTML report) on the shared `seurat_analysis` daemon |
| — report presentation | ✅ follow-up message triggered `check_async_task`; final message = summary table + `[View detailed QC report]` link, 0 inline images; report serves 200 text/html via the frontend proxy |
| `run_qc_report` before `load_seurat` | ✅ friendly error, daemon survives |
| `qc_report.R` standalone (real R 4.4.3 + Seurat) | ✅ group split, percent.mt auto-compute |
| Agent import smoke (`SC_TESTING=true`) | ✅ |
| **qs2 persistence + clustering e2e** (live deepseek LLM, real data, one conversation, thread `d3591e00`) | ✅ |
| — load → qs2 save | ✅ `load_seurat` → `seurat_object.qs2` (155.3 MB) saved automatically |
| — QC report | ✅ 3 violin plots on the joined-layer object |
| — main agent distinguishes samples.tsv vs qs2 | ✅ `get_seurat_object_status` → "found" → "analysis can start directly" (skips re-load) |
| — forced reload #1 (daemon killed between turns) | ✅ fresh daemon reloaded from qs2 (`[persist] reloading` in daemon log, 2×), report regenerated with **no raw reload** (exactly 1 `LoadSeuratAndPerformQC` in the whole session log = the initial load; qs2 mtime unchanged) |
| — `seurat_prep_agent` clustering | ✅ delegated via `start_async_task(subagent_type="seurat_prep_agent")`; summary presented: **22 clusters across 43,857 cells** (res 0.5, seed 42) |
| — qs2 overwritten by prep | ✅ file grew 155.3 → 412.3 MB (PCA loadings, neighbor graphs, cluster labels) |
| — forced reload #2 (daemon killed again) | ✅ fresh daemon reloaded the **clustered** qs2 (3rd `[persist] reloading` line, 412 MB load), QC report regenerated, no raw reload |
| — post-prep analysis | ✅ UMAP colored by cluster rendered and embedded in chat (`![UMAP colored by cluster](/resource/…)`) — the main agent's R session picked up the clustered object automatically |

**Known limitation (langgraph dev):** threads created by a previous server
process aren't addressable via the API after an agent-server restart — the
SQLite checkpoints persist, but `/threads/{id}` 404s (new threads work but
live only for the current process). This forced the e2e to run start-to-finish
in one server process; it may also make pre-restart sessions unopenable in
the UI until the server is long-lived. Worth checking against a
platform-deployed agent, which may not share the limitation.

The end-to-end runs found four real bugs (all fixed; the daemon bugs
regression-tested):

1. **Daemon split-brain** — heartbeat freezes during long calls, so Python
   falsely declared the daemon dead mid-`load_seurat`, relaunched a second
   daemon on the same DB, and the two processes split the queue (session state
   landed in one, later calls ran in the other). Liveness is now PID-based.
2. **Masked errors** — a failed `r:` argument evaluation was overwritten by a
   misleading "Unknown function" from the function lookup. Lookup is skipped
   when the `r:` eval fails, so errors name the real cause.
3. **Broken scplotter calls** — the LLM's bare function names (`CellStatPlot`)
   were passed to the daemon unqualified; scplotter functions only resolve in
   the package namespace. The tool now prefixes `scplotter::`.
4. **Plots invisible in chat** — `run_qc_report` returned working plot URLs,
   but the system prompt only said they "render as images" without giving the
   markdown syntax, so the LLM pasted them as bare text. `main_sys.md` and the
   plot-tool docstrings now instruct embedding each `/resource/` URL as a
   markdown image (`![title](/resource/…)`); verified in a second end-to-end run.
5. **API-created sessions invisible in the sidebar** — threads created via the
   LangGraph SDK (e.g. API-driven e2e runs) never hit the sessions API, so the
   auto-title middleware inserted their session row lazily with
   `created_at == updated_at` — and the frontend hides exactly those as
   "empty, never-used threads". All API-created runs vanished from the UI.
   `upsert_session` now backfills `created_at` from the thread's earliest
   checkpoint timestamp (existing rows backfilled once); verified via the
   frontend proxy — the new thread tops the session list with the report link
   and no inline images.

**Not re-verified:** the Docker image build (static verification only — the
previously failing import is fixed; no Docker daemon in this environment).
Needs a networked/CI environment.

## Next steps

1. **Docker build on CI** — confirm the standalone image builds with the fixed
   import and request-time resource proxy.
2. **`seurat_prep_agent` extensions** — the clustering skeleton is in place;
   next: **cell type annotation** (marker-based and/or reference-based) and
   **mapping to a reference** dataset, following the same
   get-args → run → overwrite-qs2 → forced-reload pattern.
3. **Thread lookup after agent-server restart** — investigate the langgraph
   dev limitation (see Verification): pre-restart threads 404 via the API
   even though checkpoints persist; confirm behavior on LangGraph Platform.
4. **QC report extensions** — per-group threshold overrides, doublet scores,
   and a combined multipanel figure (single PNG instead of three) would round
   it out.
5. **Frontend tests** — none exist yet; the session/render logic is the
   highest-risk untested surface.
